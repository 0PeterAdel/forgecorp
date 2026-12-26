"""M3 exit gate: 4-role collaboration via worktrees + Agent Mail + ACE."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from forgecorp.core.db import Database
from forgecorp.core.policy import DirectedComms
from forgecorp.core.worktree import WorktreeManager
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.ladder import load_roles

REPO_ROOT = Path(__file__).resolve().parents[1]


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def write(base: Path, relative: str, content: str) -> None:
    target = base / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.name", "ForgeCorp Team Test")
    git(path, "config", "user.email", "team@example.invalid")
    (path / "README.md").write_text("# Auth Epic\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "chore: seed auth epic")
    return path


async def test_four_role_collaboration_with_zero_collisions_and_verified_merge(
    tmp_path: Path, repo: Path
) -> None:
    db = Database(tmp_path / "company.db")
    roles = load_roles(REPO_ROOT / "config" / "roles.yaml")
    comms = DirectedComms(roles)
    ace = ACEMemory(db)
    steward = WorktreeManager(db, repo, ace=ace)
    epic = "auth-epic"
    pytest_cmd = [f"{sys.executable} -m pytest tests -q"]

    # CTO decomposes the epic into an integration branch and role assignments.
    steward.ensure_integration_branch(epic)
    db.add_task(epic, "Auth epic", "Ship login API, client, and tests", role="cto", priority=1)
    for task_id, role, glob, title in (
        ("T-BE", "backend", "src/**", "Implement login API"),
        ("T-FE", "frontend", "web/**", "Implement login client"),
        ("T-QA", "qa", "tests/**", "Write login tests"),
    ):
        db.add_task(task_id, title, title, role=role, parent_id=epic, acceptance_criteria=pytest_cmd,
                    branch=steward.agent_branch(role, epic))
        comms.send(db, "@CTO", f"@{role.capitalize()}", f"Assignment: {title}",
                   f"Own {glob}. Deliver on your worktree branch.", thread_id=f"thread-{role}", task_id=task_id)

    # Each worker gets an isolated worktree and an advisory file lease.
    backend_path = steward.create_worktree("backend", epic)
    frontend_path = steward.create_worktree("frontend", epic)
    qa_path = steward.create_worktree("qa", epic)
    assert steward.acquire_lease("backend", "src/**", task_id="T-BE")
    assert steward.acquire_lease("frontend", "web/**", task_id="T-FE")
    assert steward.acquire_lease("qa", "tests/**", task_id="T-QA")
    # Overlapping leases are refused: zero file collisions.
    assert steward.acquire_lease("backend", "web/**") is None
    assert steward.acquire_lease("frontend", "src/api/login.py") is None
    assert steward.acquire_lease("qa", "src/**") is None
    steward.install_precommit_guard()

    # Backend work.
    write(backend_path, "src/__init__.py", "")
    write(backend_path, "src/api/__init__.py", "")
    write(backend_path, "src/api/login.py", "def login(user: str) -> dict:\n    return {\"ok\": True, \"user\": user}\n")
    steward.commit_agent_changes("backend", epic, "feat(api): add login endpoint")
    comms.send(db, "@Backend", "@CTO", "Re: Assignment: Implement login API", "API ready on work/backend/auth-epic",
               thread_id="thread-backend", task_id="T-BE")

    # Frontend work.
    write(frontend_path, "web/app.js", "export const login = async (user) => ({ ok: true, user });\n")
    steward.commit_agent_changes("frontend", epic, "feat(web): add login client")
    comms.send(db, "@Frontend", "@CTO", "Re: Assignment: Implement login client", "Client ready",
               thread_id="thread-frontend", task_id="T-FE")

    # QA work.
    write(qa_path, "tests/test_login.py",
          "from src.api.login import login\n\n\ndef test_login():\n    assert login(\"ada\") == {\"ok\": True, \"user\": \"ada\"}\n")
    steward.commit_agent_changes("qa", epic, "test(api): cover login endpoint")
    comms.send(db, "@QA", "@CTO", "Re: Assignment: Write login tests", "Tests ready",
               thread_id="thread-qa", task_id="T-QA")

    # Merge backend first and run CI. The integration branch has no tests yet,
    # so verification fails intentionally (pytest exit 5: no tests ran).
    merge_backend = steward.merge_agent("backend", epic)
    assert merge_backend.ok
    integration_path = steward.integration_path(epic)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q"], cwd=integration_path,
        capture_output=True, text=True, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc.returncode != 0  # intentional test failure before QA's tests land

    # CI reaction loop routes the failure to the owning branch and creates an ACE rule.
    routed = steward.handle_ci_failure(
        epic, "backend", (proc.stdout + proc.stderr)[-400:], commands=pytest_cmd
    )
    assert routed["branch"] == "work/backend/auth-epic"
    assert routed["ace"]["added_rule_id"] is not None
    rule_id = routed["ace"]["added_rule_id"]
    ci_task = db.get_task(routed["task_id"])
    assert ci_task.branch == "work/backend/auth-epic"
    assert ci_task.status == "ready"
    backend_inbox = db.fetch_inbox("backend")
    assert any("CI failure" in message["subject"] for message in backend_inbox)

    # Merge the remaining worker branches: clean merges, no conflicts.
    merge_frontend = steward.merge_agent("frontend", epic)
    merge_qa = steward.merge_agent("qa", epic)
    assert merge_frontend.ok and merge_qa.ok
    assert (integration_path / "src" / "api" / "login.py").exists()
    assert (integration_path / "web" / "app.js").exists()
    assert (integration_path / "tests" / "test_login.py").exists()
    assert git(integration_path, "branch", "--show-current") == f"integration/{epic}"
    assert git(integration_path, "status", "--porcelain") == ""

    # Deterministic verification on the integrated branch now exits 0.
    verify = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q"], cwd=integration_path,
        capture_output=True, text=True, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert verify.returncode == 0, verify.stdout + verify.stderr

    # ACE Reflector tags the rule helpful after the successful verification.
    tagged = ace.reflect("backend", outcome="success", rules_applied=[rule_id], source=f"verified:{epic}")
    assert tagged["tagged"][0]["tag"] == "helpful"
    active_rules = ace.list_rules("backend")
    assert any(rule.id == rule_id for rule in active_rules)
    assert rule_id in [rule.id for rule in active_rules if rule.tag == "helpful" or rule.score > 0]
    assert "## Helpful" in ace.playbook_text("backend")

    # Every role is present in the audit trail and mail boxes.
    for recipient in ("backend", "frontend", "qa"):
        assert db.fetch_inbox(recipient)
    assert db.fetch_inbox("cto")  # replies arrived
    actions = [entry["action"] for entry in db.list_audit()]
    for expected in ("worktree.created", "lease.acquired", "lease.denied", "merge.done",
                     "ci.failure_routed", "ace.reflect", "communication.sent"):
        assert expected in actions
    assert actions.count("merge.done") == 3
    assert db.verify_audit_chain() is True
