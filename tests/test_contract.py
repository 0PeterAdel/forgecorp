"""Tests for the Fixed Task Contract and 4-layer recovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forgecorp.core.contract import (
    LAYER1_MAX_CHARS,
    LAYER2_MAX_CHARS,
    LAYER3_PAGE_CHARS,
    AcceptanceCriterion,
    DeltaState,
    build_handoff_prompt,
    build_recovery_package,
    enforce_layer1_budget,
    freeze_contract,
    layer1_json,
    load_contract_file,
    resume_context,
    session_read,
    write_contract_file,
)
from forgecorp.core.db import Database


def test_freeze_contract_shape_and_error_tail_cap() -> None:
    contract = freeze_contract(
        task_id="T-1",
        goal="Add rate limiting to the API",
        goal_ancestry=["EPIC-1", "EPIC-0"],
        acceptance_criteria=["pytest -q", {"command": "ruff check .", "timeout_seconds": 60}],
        branch="feat/rate-limit",
        commit="abc123",
        file_leases=["src/api/**"],
        done=["wrote tests"],
        in_progress=["wire middleware"],
        last_error_tail="E" * 1000,
        preferred_role_tier="strong",
        role="backend",
    )
    data = json.loads(layer1_json(contract))
    assert data["task_id"] == "T-1"
    assert data["goal_ancestry"] == ["EPIC-1", "EPIC-0"]
    assert data["git"] == {"branch": "feat/rate-limit", "commit": "abc123", "file_leases": ["src/api/**"]}
    assert data["delta_state"]["done"] == ["wrote tests"]
    assert data["delta_state"]["in_progress"] == ["wire middleware"]
    assert len(data["delta_state"]["last_error_tail"]) <= 400
    assert [c["command"] for c in data["acceptance_criteria"]] == ["pytest -q", "ruff check ."]
    assert data["preferred_role_tier"] == "strong"
    assert len(layer1_json(contract)) < 3000


def test_layer1_stays_under_3000_chars_with_large_inputs() -> None:
    contract = freeze_contract(
        task_id="T-BIG",
        goal="Build an enormous system. " * 400,
        goal_ancestry=[f"EPIC-{i}" for i in range(300)],
        acceptance_criteria=[f"pytest tests/test_file_{i}.py -q" for i in range(40)],
        branch="feat/huge",
        commit="deadbeef" * 5,
        file_leases=[f"src/module_{i}/**" for i in range(100)],
        done=[f"completed item {i}" for i in range(50)],
        in_progress=[f"step {i}" for i in range(50)],
        last_error_tail="ValueError: " + "x" * 5000,
    )
    payload = layer1_json(contract)
    assert len(payload) < LAYER1_MAX_CHARS
    parsed = json.loads(payload)
    # Mandatory identity fields survive trimming.
    assert parsed["task_id"] == "T-BIG"
    assert parsed["role"] == "backend"
    assert parsed["preferred_role_tier"] == "strong"
    assert parsed["git"]["branch"] == "feat/huge"
    assert len(parsed["delta_state"]["last_error_tail"]) <= 400


def test_acceptance_criteria_validation() -> None:
    assert AcceptanceCriterion(command="  pytest  ").command == "pytest"
    with pytest.raises(ValueError):
        AcceptanceCriterion(command="   ")
    with pytest.raises(ValueError):
        freeze_contract(task_id="t", goal="g", acceptance_criteria=[{"not_command": "x"}])
    # Delta tail is also redacted and capped.
    state = DeltaState(last_error_tail="error sk-proj-abcdefghijklmnopqrstuvwxyz " + "z" * 600)
    assert "sk-proj" not in state.last_error_tail
    assert len(state.last_error_tail) <= 400


def test_freeze_and_resume_file_roundtrip(tmp_path: Path) -> None:
    contract = freeze_contract(task_id="T-2", goal="Fix bug", acceptance_criteria=["pytest -q"],
                               branch="fix/bug")
    path = write_contract_file(contract, tmp_path / "task_contract.json")
    loaded = load_contract_file(path)
    assert loaded.task_id == "T-2"
    assert loaded.git.branch == "fix/bug"
    assert layer1_json(loaded) == layer1_json(contract)
    assert len(path.read_text(encoding="utf-8")) < 3000


def test_layer2_recovery_is_redacted_and_bounded() -> None:
    contract = freeze_contract(task_id="T-3", goal="Rotate key sk-proj-abcdefghijklmnopqrstuvwxyz",
                               branch="feat/rotate", acceptance_criteria=["pytest -q"])
    secret = "sk-proj-abcdefghijklmnopqrstuvwxyz"
    git_status = "M src/auth.py\n?? .env"
    git_diff = "diff --git a/src/auth.py b/src/auth.py\n+OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz\n" * 20
    events = [
        {"kind": "tool", "name": "bash", "output": f"curl -H 'Authorization: Bearer supersecrettoken12345' {i}"}
        for i in range(200)
    ]
    package = build_recovery_package(
        contract, git_status=git_status, git_diff=git_diff, tool_events=events,
        session_hint="session_read('sess-1', page=1)",
    )
    assert len(package) <= LAYER2_MAX_CHARS
    assert secret not in package
    assert "supersecrettoken12345" not in package
    assert "sk-proj" not in package
    assert "# ForgeCorp recovery package" in package
    assert '"task_id":"T-3"' in package
    assert "session_read('sess-1', page=1)" in package
    assert "git status" in package and "next step" in package

    # Deterministic: identical input yields identical output.
    package_again = build_recovery_package(
        contract, git_status=git_status, git_diff=git_diff, tool_events=events,
        session_hint="session_read('sess-1', page=1)",
    )
    assert package_again == package


def test_layer2_small_input_not_truncated() -> None:
    contract = freeze_contract(task_id="T-4", goal="Small", acceptance_criteria=["true"])
    package = build_recovery_package(
        contract, git_status="clean", git_diff="", tool_events=["pytest exited 0"], session_hint="none"
    )
    assert len(package) < LAYER2_MAX_CHARS
    assert "pytest exited 0" in package
    assert "(no diff)" in package


def test_layer3_session_read_paging_and_redaction(tmp_path: Path) -> None:
    db = Database(tmp_path / "sessions.db")
    db.create_session("sess-1", task_id="T-3")
    for i in range(120):
        db.append_session_event("sess-1", "tool", {"i": i, "output": f"line {i} " + "x" * 100})
    db.append_session_event("sess-1", "leak", "Bearer topsecretvalue123456789")

    first = session_read(db, "sess-1", page=1)
    assert first["session_id"] == "sess-1"
    assert first["page"] == 1
    assert first["total_pages"] >= 2
    assert len(first["content"]) <= LAYER3_PAGE_CHARS
    second = session_read(db, "sess-1", page=2)
    assert second["content"] and second["content"] != first["content"]
    assert len(second["content"]) <= LAYER3_PAGE_CHARS

    # Reassemble all pages: content is complete and secrets are redacted.
    full = "".join(session_read(db, "sess-1", page=p)["content"] for p in range(1, first["total_pages"] + 1))
    assert "line 119" in full
    assert "topsecretvalue123456789" not in full
    assert session_read(db, "sess-1", page=999)["content"] == ""
    with pytest.raises(ValueError):
        session_read(db, "sess-1", page=0)


def test_layer4_handoff_prompt_is_short_and_actionable() -> None:
    contract = freeze_contract(task_id="T-5", goal="Add health endpoint",
                               acceptance_criteria=["pytest -q"], branch="feat/health")
    prompt = build_handoff_prompt(contract)
    assert 300 <= len(prompt) <= 480
    assert "T-5" in prompt
    assert "feat/health" in prompt
    assert "pytest -q" in prompt
    assert "No LLM summary is trusted" in prompt
    assert "git status" in prompt


def test_resume_context_combines_layers(tmp_path: Path) -> None:
    db = Database(tmp_path / "ctx.db")
    db.create_session("sess-ctx", task_id="T-6")
    db.append_session_event("sess-ctx", "stdout", "partial output")
    contract = freeze_contract(task_id="T-6", goal="Do work", acceptance_criteria=["pytest -q"],
                               branch="feat/work")
    context = resume_context(
        db, contract, git_status="M app.py", git_diff="+print('x')", tool_events=["ran pytest"],
        session_id="sess-ctx",
    )
    assert len(context["layer1_contract_json"]) < 3000
    assert len(context["layer2_recovery"]) <= 12000
    assert len(context["layer4_handoff_prompt"]) <= 480
    assert "sess-ctx" in context["layer3_session_hint"]
    assert "1 page(s) available" in context["layer3_session_hint"]
    assert "print('x')" in context["layer2_recovery"]
    assert "ran pytest" in context["layer2_recovery"]


def test_enforce_budget_is_idempotent() -> None:
    contract = freeze_contract(task_id="T-7", goal="G" * 4000, acceptance_criteria=["true"] * 50)
    once = enforce_layer1_budget(contract)
    twice = enforce_layer1_budget(once)
    assert layer1_json(once) == layer1_json(twice)
    assert len(layer1_json(once)) <= LAYER1_MAX_CHARS + 1  # strict check below
    assert len(layer1_json(once)) <= 3000
