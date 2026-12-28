"""Tests for Track 2: ORX AI Employees Hub (schema v6, role packs, permissions, checkout, spend guardrails)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forgecorp.core.db import Database, SCHEMA_VERSION
from forgecorp.employees import (
    BudgetExceededError,
    ROLE_PACKS,
    compute_alert_level,
    record_llm_spend,
    seed_default_employees,
)
from forgecorp.interfaces.api import create_app
from forgecorp.routing.ladder import CapabilityRouter, TransportResponse, load_roles


def _make_app(tmp_path: Path) -> tuple[TestClient, Database]:
    db_file = tmp_path / "employees_test.db"
    db = Database(db_file)
    app = create_app(db=db, repo_path=tmp_path)
    return TestClient(app), db


def test_schema_v6_migration_and_seeding(tmp_path: Path) -> None:
    client, db = _make_app(tmp_path)
    assert SCHEMA_VERSION == 6
    with db.connect() as conn:
        user_ver = conn.execute("PRAGMA user_version").fetchone()[0]
    assert user_ver == 6

    res = client.get("/api/employees")
    assert res.status_code == 200
    body = res.json()
    slugs = [e["slug"] for e in body["employees"]]
    assert {"cto", "backend", "frontend", "analyst", "qa"}.issubset(set(slugs))
    assert len(body["edges"]) == len(body["employees"])
    assert body["company_budget"]["hard_stop_enabled"] is True

    packs_res = client.get("/api/employees/role-packs")
    assert packs_res.status_code == 200
    packs = packs_res.json()["packs"]
    assert len(packs) >= 15
    assert len(ROLE_PACKS) >= 15
    for pack in packs:
        assert pack["soul_md"].strip()
        assert pack["heartbeat_md"].strip()


def test_employee_crud_soul_permissions_and_boardroom_sync(tmp_path: Path) -> None:
    client, _db = _make_app(tmp_path)

    # Hire from role pack.
    hire_res = client.post(
        "/api/employees",
        json={"pack_id": "appsec", "provider_slug": "groq", "model_id": "llama-3.3-70b-versatile"},
    )
    assert hire_res.status_code == 201
    emp = hire_res.json()["employee"]
    emp_id = emp["id"]
    assert emp["slug"] == "appsec"
    assert emp["provider_slug"] == "groq"

    # Newly hired active employee appears in Boardroom participants.
    parts = client.get("/api/boardroom/participants").json()["participants"]
    assert any(p["handle"] == "@appsec" for p in parts)

    # Duplicate slug rejected.
    dup = client.post("/api/employees", json={"slug": "appsec", "name": "Dup"})
    assert dup.status_code == 409

    # Invalid permission rejected.
    bad_perm = client.patch(
        f"/api/employees/{emp_id}",
        json={"tool_permissions": {"builtin:shell": "godmode"}},
    )
    assert bad_perm.status_code == 400

    # Update SOUL.md, HEARTBEAT.md, cadence, and 3-level tool permissions.
    patch_res = client.patch(
        f"/api/employees/{emp_id}",
        json={
            "soul_md": "# SOUL\nZero unreviewed shell calls.",
            "heartbeat_md": "- [ ] Audit auth boundaries",
            "heartbeat_cadence": "hourly",
            "tool_permissions": {
                "builtin:filesystem": "allow",
                "builtin:shell": "ask",
                "github": "prohibit",
            },
        },
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()["employee"]
    assert "Zero unreviewed shell calls." in updated["soul_md"]
    assert updated["heartbeat_cadence"] == "hourly"
    assert updated["tool_permissions"]["builtin:filesystem"] == "allow"
    assert updated["tool_permissions"]["builtin:shell"] == "ask"
    assert updated["tool_permissions"]["github"] == "prohibit"

    # Pause removes employee from active Boardroom participants.
    pause_res = client.patch(f"/api/employees/{emp_id}", json={"status": "paused"})
    assert pause_res.status_code == 200
    parts_after_pause = client.get("/api/boardroom/participants").json()["participants"]
    assert not any(p["handle"] == "@appsec" for p in parts_after_pause)

    # Manual heartbeat updates last_heartbeat_at and returns checklist.
    hb = client.post(f"/api/employees/{emp_id}/heartbeat")
    assert hb.status_code == 200
    assert hb.json()["ok"] is True
    assert hb.json()["employee"]["last_heartbeat_at"] is not None
    assert "Audit auth boundaries" in hb.json()["checklist_items"]

    # Steering writes agent_mail.
    steer = client.post(f"/api/employees/{emp_id}/steer", json={"instruction": "Focus on /mcp auth checks first."})
    assert steer.status_code == 200
    assert steer.json()["ok"] is True
    assert steer.json()["mail_id"] >= 1

    # Delete removes employee cleanly.
    deleted = client.delete(f"/api/employees/{emp_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/employees/{emp_id}").status_code == 404


def test_atomic_task_checkout_prevents_double_claim(tmp_path: Path) -> None:
    client, db = _make_app(tmp_path)
    db.add_task("task-race-1", "Race check", "Verify atomic checkout", role="backend", status="ready")

    win = client.post("/api/employees/emp-backend/checkout-task", json={"task_id": "task-race-1"})
    assert win.status_code == 200
    assert win.json()["checked_out"] is True
    assert win.json()["employee"]["status"] == "working"
    assert win.json()["employee"]["active_task_id"] == "task-race-1"

    # Second employee MUST receive 409 Conflict.
    lose = client.post("/api/employees/emp-frontend/checkout-task", json={"task_id": "task-race-1"})
    assert lose.status_code == 409


@pytest.mark.asyncio
async def test_three_layer_spend_guardrails_and_hard_stop(tmp_path: Path) -> None:
    db = Database(tmp_path / "budget.db")
    seed_default_employees(db)

    assert compute_alert_level(10.0) == "ok"
    assert compute_alert_level(50.0) == "50"
    assert compute_alert_level(75.0) == "75"
    assert compute_alert_level(90.0) == "90"
    assert compute_alert_level(100.0) == "100"

    # Set tight $10 employee cap for @cto.
    db.update_employee("emp-cto", monthly_budget_usd=10.0, monthly_token_cap=0, status="active")

    # 50%
    r50 = record_llm_spend(db, "cto", provider_slug="openai", model_id="gpt-4o", prompt_tokens=1000, completion_tokens=500, estimated_usd=5.0)
    assert r50["employee"]["budget_alert_level"] == "50"
    assert r50["employee"]["status"] == "active"

    # 75%
    r75 = record_llm_spend(db, "cto", provider_slug="openai", model_id="gpt-4o", prompt_tokens=1000, completion_tokens=500, estimated_usd=2.5)
    assert r75["employee"]["budget_alert_level"] == "75"
    assert r75["employee"]["status"] == "active"

    # 90%
    r90 = record_llm_spend(db, "cto", provider_slug="openai", model_id="gpt-4o", prompt_tokens=1000, completion_tokens=500, estimated_usd=1.5)
    assert r90["employee"]["budget_alert_level"] == "90"
    assert r90["employee"]["status"] == "active"

    # 100% hard-stop transitions status -> budget_capped.
    r100 = record_llm_spend(db, "cto", provider_slug="openai", model_id="gpt-4o", prompt_tokens=1000, completion_tokens=500, estimated_usd=1.0)
    assert r100["employee"]["budget_alert_level"] == "100"
    assert r100["employee"]["status"] == "budget_capped"

    # CapabilityRouter MUST block further calls before hitting transport.
    calls = 0

    async def fake_transport(_entry, _req):
        nonlocal calls
        calls += 1
        return TransportResponse(status_code=200, body={"choices": [{"message": {"content": "ok"}}]})

    router = CapabilityRouter(db, registry=load_roles(), transport=fake_transport)
    with pytest.raises(BudgetExceededError):
        await router.complete("cto", [{"role": "user", "content": "hi"}])
    assert calls == 0

    # Raising cap via REST API clears hard-stop and resumes employee.
    client = TestClient(create_app(db=db, repo_path=tmp_path, router=router))
    res = client.patch("/api/employees/emp-cto", json={"monthly_budget_usd": 50.0})
    assert res.status_code == 200
    assert res.json()["employee"]["status"] == "active"
    assert res.json()["employee"]["budget_alert_level"] == "ok"

    # Company-level 100% hard-stop blocks even under-cap employees.
    client.patch("/api/employees/company-budget", json={"monthly_cap_usd": 5.0, "hard_stop_enabled": True})
    with pytest.raises(BudgetExceededError) as exc_info:
        await router.complete("backend", [{"role": "user", "content": "hi"}])
    assert exc_info.value.scope == "company"


def test_chat_blocks_budget_capped_hired_employee_even_when_router_offline(tmp_path: Path) -> None:
    """POST /api/chat must enforce 402 upfront even for newly hired slugs when router=None."""
    client, db = _make_app(tmp_path)  # router is None (offline)
    hire_res = client.post(
        "/api/employees",
        json={"slug": "sec-offline-bot", "name": "Sec Offline", "title": "Auditor", "monthly_budget_usd": 5.0},
    )
    assert hire_res.status_code == 201
    emp_id = hire_res.json()["employee"]["id"]

    res = record_llm_spend(
        db, emp_id, provider_slug="openai", model_id="gpt-4o",
        prompt_tokens=100, completion_tokens=50, estimated_usd=5.0,
    )
    assert res["employee"]["status"] == "budget_capped"

    blocked = client.post("/api/chat", json={"role": "sec-offline-bot", "text": "run audit"})
    assert blocked.status_code == 402, blocked.text
