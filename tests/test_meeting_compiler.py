"""Tests for the bilingual meeting-to-tasks compiler and approval flow."""

from __future__ import annotations

from pathlib import Path

from forgecorp.core.db import Database
from forgecorp.interfaces.meeting_compiler import (
    MeetingCompiler,
    approve_meeting,
    reject_meeting,
    submit_meeting,
    validate_contracts,
)

TRANSCRIPT = (
    "Human: CTO design the payments plan. Backend and Frontend build the payment service. "
    "QA test the checkout. All four review the final diff.\n"
    "Human: يا CTO صمم خطة الأمان. الباك اند يبني نظام المصادقة، والفرونت يبني شاشة الدخول. الـ QA يختبر كل شيء."
)


def test_bilingual_transcript_compiles_to_dependency_linked_contracts(tmp_path: Path) -> None:
    db = Database(tmp_path / "meeting.db")
    compiler = MeetingCompiler()
    plan = compiler.compile(TRANSCRIPT, title="Payments sprint", plan_id="sprint-test")

    assert plan.plan_id == "sprint-test"
    assert plan.title == "Payments sprint"
    roles = {task.role for task in plan.tasks}
    assert roles == {"cto", "backend", "frontend", "qa"}
    actions = [task.action for task in plan.tasks]
    assert set(actions) == {"design", "build", "test", "review"}
    assert len(plan.tasks) == 9  # 2 design, 4 build, 2 test, 1 all-four review

    design_ids = {task.task_id for task in plan.tasks if task.action == "design"}
    build_ids = {task.task_id for task in plan.tasks if task.action == "build"}
    test_ids = {task.task_id for task in plan.tasks if task.action == "test"}
    review = [task for task in plan.tasks if task.action == "review"]
    assert len(design_ids) == 2 and len(build_ids) == 4 and len(test_ids) == 2 and len(review) == 1

    review_task = review[0]
    assert review_task.role == "qa"
    assert set(review_task.participants) == {"cto", "backend", "frontend", "analyst", "qa"}
    assert set(review_task.depends_on) == {
        task.task_id for task in plan.tasks if task.action != "review"
    }
    for task in plan.tasks:
        if task.action == "build":
            assert set(task.depends_on) == design_ids
        if task.action == "test":
            assert set(task.depends_on) == build_ids

    # Language labels cover English, Arabic, and mixed assignments.
    assert {task.language for task in plan.tasks} <= {"en", "ar", "mixed"}
    assert any(task.language == "en" for task in plan.tasks)
    assert any(task.language in {"ar", "mixed"} for task in plan.tasks)

    # Every task carries a valid Fixed Task Contract within the Layer 1 budget.
    for task in plan.tasks:
        assert task.contract["task_id"] == task.task_id
        assert task.contract["git"]["branch"] == task.branch
        assert task.contract["acceptance_criteria"]
        assert task.branch.startswith("feat/")
    assert validate_contracts(plan) == []
    ids = [task.task_id for task in plan.tasks]
    assert len(ids) == len(set(ids))
    assert all(dep in set(ids) for task in plan.tasks for dep in task.depends_on)

    # submit_meeting stores a pending approval card without creating tasks.
    card = submit_meeting(db, TRANSCRIPT, title="Payments sprint", plan_id="sprint-test")
    assert card["status"] == "pending"
    assert card["card_id"] == "card-sprint-test"
    assert len(card["plan"]["tasks"]) == 9
    assert db.list_tasks() == []

    # 1-tap approval materializes tasks with dependencies and correct readiness.
    approved = approve_meeting(db, card["card_id"], approver="human")
    assert approved["status"] == "approved"
    assert len(approved["created_tasks"]) == 9
    ready_ids = {task.id for task in db.ready_tasks()}
    assert ready_ids == design_ids
    for task_id in build_ids | test_ids | {review_task.task_id}:
        assert db.get_task(task_id).status == "blocked"
    assert db.verify_audit_chain()
    actions_log = [entry["action"] for entry in db.list_audit()]
    assert "meeting.compiled" in actions_log and "meeting.approved" in actions_log

    # Re-approving is idempotent and creates no duplicates.
    again = approve_meeting(db, card["card_id"])
    assert again["already_decided"] is True and again["created_tasks"] == []
    assert len(db.list_tasks()) == 9


def test_rejected_meeting_creates_no_tasks(tmp_path: Path) -> None:
    db = Database(tmp_path / "meeting.db")
    card = submit_meeting(
        db,
        "Human: Backend build the export endpoint. QA test the export.",
        plan_id="sprint-reject",
    )
    rejected = reject_meeting(db, card["card_id"], approver="human")
    assert rejected["status"] == "rejected"
    assert db.list_tasks() == []
    assert db.get_approval_card(card["card_id"])["status"] == "rejected"


def test_empty_transcript_is_rejected() -> None:
    import pytest

    compiler = MeetingCompiler()
    plan = compiler.compile("Human: hello everyone, good morning.", plan_id="empty")
    assert plan.tasks == []
    db = Database(Path("/tmp/forgecorp-meeting-empty.db"))
    try:
        with pytest.raises(ValueError, match="No actionable"):
            submit_meeting(db, "Human: hello everyone", plan_id="empty2")
    finally:
        Path("/tmp/forgecorp-meeting-empty.db").unlink(missing_ok=True)


def test_custom_planner_hook_is_supported(tmp_path: Path) -> None:
    def planner(text: str, segments: list[dict]) -> dict:
        return {
            "title": "Custom plan",
            "tasks": [
                {"role": "backend", "action": "build", "goal": "Implement search", "language": "en"},
                {"role": "backend", "action": "build", "goal": "Add search index", "language": "en"},
            ],
        }

    compiler = MeetingCompiler(planner=planner)
    plan = compiler.compile("anything", plan_id="sprint-custom")
    assert plan.title == "Custom plan"
    assert [task.action for task in plan.tasks] == ["build", "build"]
    assert validate_contracts(plan) == []
