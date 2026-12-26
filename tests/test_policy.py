"""Tests for Directed Comms, Policy-as-Code gates, budgets, and audit trail."""

from __future__ import annotations

from pathlib import Path

import pytest

from forgecorp.core.db import Database
from forgecorp.core.policy import (
    ApprovalRequired,
    CommunicationDenied,
    DirectedComms,
    PolicyEngine,
    budget_status,
)
from forgecorp.routing.ladder import load_roles

ROLES_YAML = """
version: 1
tiers:
  strong: { description: strong }
roles:
  cto:
    display_name: "@CTO"
    persona: cto
    preferred_harness: opencode
    preferred_tier: strong
    allowed_harnesses: [opencode]
    ladder: []
    can_message: [backend, human]
  backend:
    display_name: "@Backend"
    persona: backend
    preferred_harness: opencode
    preferred_tier: strong
    allowed_harnesses: [opencode]
    ladder: []
    can_message: [cto, human]
  qa:
    display_name: "@QA"
    persona: qa
    preferred_harness: opencode
    preferred_tier: strong
    allowed_harnesses: [opencode]
    ladder: []
    can_message: [human]
directed_comms:
  require_permission: true
"""


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "policy.db")


def test_directed_comms_allows_and_denies(tmp_path: Path, db: Database) -> None:
    roles_file = tmp_path / "roles.yaml"
    roles_file.write_text(ROLES_YAML, encoding="utf-8")
    roles = load_roles(roles_file)
    comms = DirectedComms(roles, max_messages_per_thread=2)

    assert comms.can_message("@CTO", "backend")[0] is True
    assert comms.can_message("cto", "@Backend")[0] is True
    assert comms.can_message("backend", "@CTO")[0] is True
    assert comms.can_message("backend", "qa")[0] is False
    assert comms.can_message("human", "qa")[0] is True
    assert comms.can_message("backend", "human")[0] is True
    assert comms.can_message("ghost", "backend")[0] is False

    mail_id = comms.send(db, "@CTO", "@Backend", "Contract", "Build the API", thread_id="thread-a")
    assert mail_id > 0
    inbox = db.fetch_inbox("backend")
    assert inbox[0]["subject"] == "Contract"

    with pytest.raises(CommunicationDenied):
        comms.send(db, "backend", "qa", "Chatter", "loop?")
    actions = [row["action"] for row in db.list_audit()]
    assert "communication.denied" in actions

    # Thread message cap prevents infinite chatter.
    comms.send(db, "backend", "@CTO", "Re: Contract", "On it", thread_id="thread-a")
    with pytest.raises(CommunicationDenied, match="reached 2 messages"):
        comms.send(db, "@CTO", "backend", "Re: Contract", "Again", thread_id="thread-a")
    assert db.verify_audit_chain()


def test_policy_gates_require_recorded_approval(db: Database) -> None:
    engine = PolicyEngine(db)

    auto = engine.evaluate("run_task")
    assert auto.allowed is True and auto.requires_approval is False

    blocked = engine.evaluate("merge_to_main")
    assert blocked.allowed is False
    assert blocked.requires_approval is True
    assert blocked.gate == "merge-to-main"
    assert blocked.reasons

    with pytest.raises(ApprovalRequired):
        engine.require("merge_to_main")

    engine.approve("merge_to_main", "merge-to-main", "human", approved=True, detail={"pr": 1})
    allowed = engine.evaluate("merge_to_main")
    assert allowed.allowed is True and allowed.requires_approval is True

    # A later rejection overrides an earlier approval.
    engine.approve("merge_to_main", "merge-to-main", "human", approved=False)
    assert engine.evaluate("merge_to_main").allowed is False

    deploy = engine.evaluate("deploy")
    assert deploy.allowed is False and deploy.gate == "deploy-production"

    trail = engine.audit_trail()
    assert any(entry["action"] == "policy.approval" for entry in trail)
    assert any(entry["action"] == "policy.decision" for entry in trail)
    assert db.verify_audit_chain()


def test_budget_caps_pause_at_80_and_stop_at_100(db: Database) -> None:
    assert budget_status(790_000, 1_000_000)[0] == "ok"
    assert budget_status(800_000, 1_000_000)[0] == "pause_80"
    assert budget_status(1_000_000, 1_000_000)[0] == "stop_100"
    assert budget_status(0, 1_000_000, 20.0, 25.0)[0] == "pause_80"
    assert budget_status(0, 1_000_000, 25.0, 25.0)[0] == "stop_100"

    engine = PolicyEngine(db)
    ok = engine.evaluate("run_task", spent_tokens=500_000)
    assert ok.allowed is True and ok.budget_status == "ok"

    paused = engine.evaluate("run_task", spent_tokens=800_000)
    assert paused.allowed is False
    assert paused.requires_approval is True
    assert paused.budget_status == "pause_80"

    stopped = engine.evaluate("run_task", spent_tokens=1_000_000)
    assert stopped.allowed is False
    assert stopped.budget_status == "stop_100"
    assert any("stop" in reason for reason in stopped.reasons)


def test_custom_policy_config() -> None:
    db = Database(":memory:" if False else Path("/tmp/forgecorp-policy-custom.db"))
    try:
        engine = PolicyEngine(db, config={
            "budget": {"max_tokens": 100, "pause_at_percent": 80, "stop_at_percent": 100},
            "gates": [{"name": "g", "action": "do_it", "requires_approval": True, "reason": "needs yes"}],
        })
        assert engine.evaluate("do_it").allowed is False
        engine.approve("do_it", "g", "human")
        assert engine.evaluate("do_it").allowed is True
        assert engine.evaluate("do_it", spent_tokens=100).budget_status == "stop_100"
    finally:
        Path("/tmp/forgecorp-policy-custom.db").unlink(missing_ok=True)
