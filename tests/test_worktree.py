"""Tests for git worktrees, advisory leases, pre-commit guard, and merge steward."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from forgecorp.core.db import Database
from forgecorp.core.worktree import CommitBlockedError, WorktreeManager
from forgecorp.memory.ace_playbook import ACEMemory


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=check)
    return proc.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.name", "ForgeCorp Test")
    git(path, "config", "user.email", "test@example.invalid")
    (path / "README.md").write_text("# Team Repo\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "chore: seed repo")
    return path


def write(base: Path, relative: str, content: str) -> None:
    target = base / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def test_worktrees_leases_guard_and_clean_merge(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    manager = WorktreeManager(db, repo)
    manager.ensure_integration_branch("auth-epic")
    manager.ensure_integration_worktree("auth-epic")

    backend_path = manager.create_worktree("backend", "auth-epic")
    frontend_path = manager.create_worktree("frontend", "auth-epic")
    qa_path = manager.create_worktree("qa", "auth-epic")
    assert backend_path.is_dir() and frontend_path.is_dir() and qa_path.is_dir()
    assert git(backend_path, "branch", "--show-current") == "work/backend/auth-epic"
    assert git(qa_path, "branch", "--show-current") == "work/qa/auth-epic"
    branches = {item["branch"] for item in manager.list_worktrees()}
    assert {"integration/auth-epic", "work/backend/auth-epic", "work/frontend/auth-epic",
            "work/qa/auth-epic"} <= branches

    # Advisory TTL leases: overlapping globs from other agents are denied.
    backend_lease = manager.acquire_lease("backend", "src/**", task_id="T-BE")
    frontend_lease = manager.acquire_lease("frontend", "web/**", task_id="T-FE")
    qa_lease = manager.acquire_lease("qa", "tests/**", task_id="T-QA")
    assert backend_lease and frontend_lease and qa_lease
    assert manager.acquire_lease("frontend", "src/api/app.py") is None
    assert manager.acquire_lease("backend", "web/**") is None
    assert manager.acquire_lease("qa", "src/api/app.py") is None

    manager.install_precommit_guard()

    write(backend_path, "src/__init__.py", "")
    write(backend_path, "src/api/__init__.py", "")
    write(backend_path, "src/api/app.py", "def greet(name: str) -> str:\n    return f\"hello {name}\"\n")
    assert manager.commit_agent_changes("backend", "auth-epic", "feat(api): add greet endpoint")

    write(frontend_path, "web/app.js", "export const hello = (name) => `hello ${name}`;\n")
    assert manager.commit_agent_changes("frontend", "auth-epic", "feat(web): add hello client")

    write(qa_path, "tests/test_app.py",
          "from src.api.app import greet\n\n\ndef test_greet():\n    assert greet(\"forge\") == \"hello forge\"\n")
    assert manager.commit_agent_changes("qa", "auth-epic", "test(api): cover greet endpoint")

    # Pre-commit guard blocks another agent from committing a leased path.
    write(backend_path, "web/evil.js", "console.log('collision')\n")
    with pytest.raises(CommitBlockedError, match="lease conflict"):
        manager.commit_agent_changes("backend", "auth-epic", "feat(web): illegal edit")
    # Clean up the blocked staging area before continuing.
    git(backend_path, "reset", "-q")
    (backend_path / "web" / "evil.js").unlink()

    results = [
        manager.merge_agent("backend", "auth-epic"),
        manager.merge_agent("frontend", "auth-epic"),
        manager.merge_agent("qa", "auth-epic"),
    ]
    assert all(result.ok for result in results), results
    assert all(result.commit for result in results)

    integration_path = manager.integration_path("auth-epic")
    assert (integration_path / "src" / "api" / "app.py").exists()
    assert (integration_path / "web" / "app.js").exists()
    assert (integration_path / "tests" / "test_app.py").exists()
    assert not (integration_path / "web" / "evil.js").exists()
    assert git(integration_path, "branch", "--show-current") == "integration/auth-epic"

    # Verification passes in the merged integration checkout.
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q"], cwd=integration_path,
        capture_output=True, text=True, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    assert manager.release_leases("backend") == 1
    assert manager.remove_worktree("frontend", force=True) is True
    assert not frontend_path.exists()
    assert "work/frontend/auth-epic" not in {item["branch"] for item in manager.list_worktrees()}
    assert db.verify_audit_chain()


def test_merge_conflict_is_aborted_and_ci_failure_routed(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    ace = ACEMemory(db)
    manager = WorktreeManager(db, repo, ace=ace)
    manager.ensure_integration_branch("billing")
    backend_path = manager.create_worktree("backend", "billing")
    frontend_path = manager.create_worktree("frontend", "billing")
    manager.install_precommit_guard()

    write(backend_path, "README.md", "# Team Repo\n\nbackend notes\n")
    manager.commit_agent_changes("backend", "billing", "docs: add backend notes")
    write(frontend_path, "README.md", "# Team Repo\n\nfrontend notes\n")
    manager.commit_agent_changes("frontend", "billing", "docs: add frontend notes")

    first = manager.merge_agent("backend", "billing")
    assert first.ok
    second = manager.merge_agent("frontend", "billing")
    assert second.ok is False
    assert "README.md" in second.conflicts
    assert second.error

    integration_path = manager.integration_path("billing")
    integrated = (integration_path / "README.md").read_text()
    assert "backend notes" in integrated and "frontend notes" not in integrated
    assert git(integration_path, "status", "--porcelain") == ""  # merge was aborted cleanly
    assert git(integration_path, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False) == ""

    routed = manager.handle_ci_failure(
        "billing", "frontend", "pytest failed: AssertionError assert -1 == 5", commands=["pytest -q"]
    )
    assert routed["branch"] == "work/frontend/billing"
    assert routed["agent"] == "frontend"
    task = db.get_task(routed["task_id"])
    assert task.branch == "work/frontend/billing"
    assert task.goal_ancestry == ["billing"]
    assert task.status == "ready"
    inbox = db.fetch_inbox("frontend")
    assert inbox and "CI failure" in inbox[-1]["subject"]
    # ACE playbook rule was created from the intentional CI failure.
    assert routed["ace"]["added_rule_id"] is not None
    rules = ace.list_rules("frontend")
    assert any("assert" in rule.rule.lower() or "claiming done" in rule.rule.lower() for rule in rules)
    assert db.verify_audit_chain()
    actions = [row["action"] for row in db.list_audit()]
    assert "merge.conflict" in actions and "ci.failure_routed" in actions
