"""Git worktree isolation, advisory TTL file leases, and merge stewardship.

- Integration branch per epic: ``integration/<epic>``.
- Each agent works on its own branch in a dedicated ``git worktree``.
- Advisory file leases (globs + 30m TTL default) block overlapping work; a
  pre-commit guard rejects commits that touch another agent's leased files.
- The Merge Steward merges one worker at a time into the integration branch,
  aborts conflicts safely, and routes CI failures back to the owning worker
  branch as a new task + Agent Mail (and an ACE rule when memory is attached).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from forgecorp.core.db import Database, iso, utcnow
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.secret_proxy import redact_secrets

DEFAULT_LEASE_TTL_SECONDS = 1800  # 30 minutes


class WorktreeError(RuntimeError):
    pass


class CommitBlockedError(WorktreeError):
    """Pre-commit lease guard rejected a commit."""


@dataclass(slots=True)
class MergeResult:
    ok: bool
    epic: str
    agent: str
    source_branch: str
    target_branch: str
    commit: str | None = None
    conflicts: list[str] = field(default_factory=list)
    error: str | None = None


def _slug(value: str) -> str:
    cleaned = value.strip().lstrip("@").lower()
    result = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in cleaned).strip("-")
    return result or "agent"


class WorktreeManager:
    def __init__(
        self,
        db: Database,
        repo_path: str | Path,
        *,
        worktree_root: str | Path | None = None,
        integration_root: str | Path | None = None,
        lease_ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
        ace: ACEMemory | None = None,
    ) -> None:
        self.db = db
        self.repo_path = Path(repo_path).resolve()
        self.root = Path(worktree_root).resolve() if worktree_root else self.repo_path / ".forgecorp" / "worktrees"
        self.integration_root = (
            Path(integration_root).resolve() if integration_root else self.repo_path / ".forgecorp" / "integration"
        )
        self.lease_ttl_seconds = lease_ttl_seconds
        self.ace = ace
        self._exclude_state_dir()

    # ---------------------------------------------------------------- git plumbing
    def _git(self, *args: str, cwd: Path | None = None) -> tuple[int, str, str]:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd or self.repo_path),
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _exclude_state_dir(self) -> None:
        code, git_dir, _ = self._git("rev-parse", "--git-dir")
        if code != 0:
            return
        exclude = self.repo_path / git_dir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        lines = text.splitlines()
        additions = [entry for entry in (".forgecorp/",) if entry not in lines]
        if additions:
            exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n") + "\n".join(additions) + "\n",
                               encoding="utf-8")

    def integration_branch(self, epic: str) -> str:
        return f"integration/{_slug(epic)}"

    def agent_branch(self, agent: str, epic: str) -> str:
        return f"work/{_slug(agent)}/{_slug(epic)}"

    def worktree_path(self, agent: str, epic: str | None = None) -> Path:
        return self.root / _slug(agent)

    def integration_path(self, epic: str) -> Path:
        return self.integration_root / _slug(epic)

    def ensure_integration_branch(self, epic: str, base_ref: str | None = None) -> str:
        branch = self.integration_branch(epic)
        code, _, _ = self._git("rev-parse", "--verify", f"refs/heads/{branch}")
        if code == 0:
            return branch
        code, _, err = self._git("branch", branch, base_ref or "HEAD")
        if code != 0:
            raise WorktreeError(f"Could not create integration branch {branch}: {err}")
        self.db.audit("worktree.integration_branch", actor="merge-steward", target=branch)
        return branch

    def ensure_integration_worktree(self, epic: str, base_ref: str | None = None) -> Path:
        branch = self.ensure_integration_branch(epic, base_ref)
        path = self.integration_path(epic)
        if path.exists():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        code, _, err = self._git("worktree", "add", str(path), branch)
        if code != 0:
            raise WorktreeError(f"Could not create integration worktree {path}: {err}")
        return path

    def create_worktree(self, agent: str, epic: str, *, base_branch: str | None = None) -> Path:
        path = self.worktree_path(agent, epic)
        if path.exists():
            return path
        base = base_branch or self.integration_branch(epic)
        if base_branch is None:
            self.ensure_integration_branch(epic)
        branch = self.agent_branch(agent, epic)
        path.parent.mkdir(parents=True, exist_ok=True)
        exists, _, _ = self._git("rev-parse", "--verify", f"refs/heads/{branch}")
        if exists == 0:
            code, _, err = self._git("worktree", "add", str(path), branch)
        else:
            code, _, err = self._git("worktree", "add", "-b", branch, str(path), base)
        if code != 0:
            raise WorktreeError(f"Could not create worktree for {agent} on {epic}: {err}")
        self.db.audit("worktree.created", actor=agent, target=str(path), detail={"branch": branch, "epic": epic})
        return path

    def remove_worktree(self, agent: str, epic: str | None = None, *, force: bool = False) -> bool:
        path = self.worktree_path(agent, epic)
        if not path.exists():
            return False
        args = ["worktree", "remove", str(path)]
        if force:
            args.append("--force")
        code, _, err = self._git(*args)
        if code != 0:
            raise WorktreeError(f"Could not remove worktree {path}: {err}")
        self.db.audit("worktree.removed", actor="merge-steward", target=str(path))
        return True

    def list_worktrees(self) -> list[dict[str, str | None]]:
        code, out, err = self._git("worktree", "list", "--porcelain")
        if code != 0:
            raise WorktreeError(f"git worktree list failed: {err}")
        worktrees: list[dict[str, str | None]] = []
        current: dict[str, str | None] = {}
        for line in out.splitlines():
            if not line.strip():
                if current:
                    worktrees.append(current)
                    current = {}
                continue
            key, _, value = line.partition(" ")
            if key == "worktree":
                current["path"] = value
            elif key == "branch":
                current["branch"] = value.removeprefix("refs/heads/")
            elif key == "HEAD":
                current["head"] = value
        if current:
            worktrees.append(current)
        return worktrees

    # ---------------------------------------------------------------- leases
    def acquire_lease(
        self,
        agent: str,
        path_glob: str,
        *,
        task_id: str | None = None,
        epic: str | None = None,
        ttl_seconds: int | None = None,
    ) -> int | None:
        lease_id = self.db.acquire_lease(
            path_glob,
            agent,
            task_id=task_id,
            branch=self.agent_branch(agent, epic) if epic else None,
            ttl_seconds=ttl_seconds if ttl_seconds is not None else self.lease_ttl_seconds,
        )
        self.db.audit(
            "lease.acquired" if lease_id is not None else "lease.denied",
            actor=agent,
            target=path_glob,
            detail={"lease_id": lease_id, "task_id": task_id},
        )
        return lease_id

    def release_leases(self, agent: str, *, task_id: str | None = None) -> int:
        released = 0
        for lease in self.db.active_leases(owner_agent=agent, task_id=task_id):
            if self.db.release_lease(int(lease["id"])):
                released += 1
        self.db.audit("lease.released_all", actor=agent, detail={"released": released, "task_id": task_id})
        return released

    # ----------------------------------------------------- pre-commit guard
    def install_precommit_guard(self) -> Path:
        """Install the lease guard hook shared by all worktrees."""
        code, hooks_path, err = self._git("rev-parse", "--git-path", "hooks/pre-commit")
        if code != 0:
            raise WorktreeError(f"Could not resolve hooks path: {err}")
        hook = Path(hooks_path)
        if not hook.is_absolute():
            hook = self.repo_path / hook
        hook.parent.mkdir(parents=True, exist_ok=True)
        script = f"""#!/bin/sh
# ForgeCorp advisory lease pre-commit guard (installed by WorktreeManager).
AGENT="${{FORGECORP_AGENT:-$(basename "$(git rev-parse --show-toplevel)")}}"
exec "{sys.executable}" -m forgecorp.core.worktree guard --agent "$AGENT" --db "{self.db.path}"
"""
        hook.write_text(script, encoding="utf-8")
        hook.chmod(0o755)
        self.db.audit("worktree.guard_installed", actor="merge-steward", target=str(hook))
        return hook

    def staged_files(self, worktree: Path | None = None) -> list[str]:
        code, out, _ = self._git("diff", "--cached", "--name-only", cwd=worktree or self.repo_path)
        if code != 0:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    def lease_conflicts_for(self, agent: str, paths: Sequence[str]) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        for path in paths:
            for lease in self.db.check_lease_conflict(path, agent):
                conflicts.append({"path": path, "lease_id": lease["id"], "owner_agent": lease["owner_agent"],
                                  "path_glob": lease["path_glob"]})
        return conflicts

    def guard_staged(self, agent: str, worktree: Path | None = None) -> list[dict[str, Any]]:
        return self.lease_conflicts_for(agent, self.staged_files(worktree))

    def commit_agent_changes(self, agent: str, epic: str, message: str,
                             paths: Sequence[str] | None = None) -> str:
        path = self.worktree_path(agent, epic)
        if not path.exists():
            raise WorktreeError(f"No worktree for {agent} on {epic}")
        add_args = ["add", "--", *paths] if paths else ["add", "-A"]
        code, _, err = self._git(*add_args, cwd=path)
        if code != 0:
            raise WorktreeError(f"git add failed: {err}")
        env = {**os.environ, "FORGECORP_AGENT": agent}
        proc = subprocess.run(
            ["git", "commit", "-m", message],
            cwd=str(path), env=env, capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            output = (proc.stderr or proc.stdout).strip()
            if "lease conflict" in output.lower():
                raise CommitBlockedError(output)
            raise WorktreeError(output)
        code, head, _ = self._git("rev-parse", "HEAD", cwd=path)
        return head

    # ------------------------------------------------------- merge steward
    def merge_agent(self, agent: str, epic: str, *, message: str | None = None) -> MergeResult:
        target_branch = self.integration_branch(epic)
        source_branch = self.agent_branch(agent, epic)
        integration_path = self.ensure_integration_worktree(epic)
        code, _, _ = self._git("rev-parse", "--verify", f"refs/heads/{source_branch}")
        if code != 0:
            result = MergeResult(False, epic, agent, source_branch, target_branch,
                                 error=f"branch {source_branch} does not exist")
            self.db.audit("merge.failed", actor="merge-steward", target=source_branch,
                          detail={"error": result.error})
            return result
        # The Merge Steward merges with --no-verify: the lease guard applies to
        # agent commits, not to steward integration merges.
        code, _, err = self._git("merge", "--no-verify", "--no-edit", source_branch, cwd=integration_path)
        if code != 0:
            _, conflict_out, _ = self._git("diff", "--name-only", "--diff-filter=U", cwd=integration_path)
            conflicts = [line.strip() for line in conflict_out.splitlines() if line.strip()]
            self._git("merge", "--abort", cwd=integration_path)
            error = redact_secrets(err or "merge conflict")
            self.db.audit("merge.conflict", actor="merge-steward", target=source_branch,
                          detail={"conflicts": conflicts, "error": error[:200]})
            return MergeResult(False, epic, agent, source_branch, target_branch,
                               conflicts=conflicts, error=error)
        _, head, _ = self._git("rev-parse", "HEAD", cwd=integration_path)
        self.db.audit(
            "merge.done",
            actor="merge-steward",
            target=source_branch,
            detail={"branch": target_branch, "commit": head, "agent": agent, "message": message},
        )
        return MergeResult(True, epic, agent, source_branch, target_branch, commit=head)

    def handle_ci_failure(
        self,
        epic: str,
        agent: str,
        error_tail: str,
        *,
        commands: Sequence[str | dict[str, Any]] | None = None,
        role: str | None = None,
    ) -> dict[str, Any]:
        """Route a CI/verification failure back to the owning worker branch."""
        branch = self.agent_branch(agent, epic)
        task_id = f"ci-{_slug(epic)}-{_slug(agent)}-{uuid.uuid4().hex[:6]}"
        error = redact_secrets(error_tail or "CI failed")
        criteria = list(commands or [])
        if not criteria:
            criteria = [{"command": "pytest -q"}]
        existing = {task.id for task in self.db.list_tasks()}
        parent_id = next((task_id_ for task_id_ in existing if task_id_ == epic), None)
        self.db.add_task(
            task_id,
            f"Fix CI failure on {branch}",
            f"CI failed for epic '{epic}'. Fix the failure on branch {branch}. Error tail: {error[:300]}",
            role=role or _slug(agent),
            parent_id=parent_id,
            goal_ancestry=[epic],
            priority=10,
            acceptance_criteria=criteria,
            branch=branch,
        )
        mail_id = self.db.send_mail(
            "orchestrator",
            agent,
            f"CI failure on {branch}",
            f"CI failed for epic '{epic}'. Fix on branch {branch}.\n\n{error}",
            task_id=task_id,
        )
        rule_event = None
        if self.ace is not None:
            rule_event = self.ace.reflect(
                _slug(agent),
                outcome="failure",
                error_tail=error,
                source=f"ci:{task_id}",
            )
        self.db.audit(
            "ci.failure_routed",
            actor="@QA",
            target=task_id,
            detail={"agent": agent, "branch": branch, "mail_id": mail_id, "epic": epic},
        )
        return {
            "task_id": task_id,
            "agent": agent,
            "branch": branch,
            "mail_id": mail_id,
            "ace": rule_event,
        }


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecorp-worktree")
    sub = parser.add_subparsers(dest="command", required=True)
    guard = sub.add_parser("guard", help="Pre-commit lease conflict guard")
    guard.add_argument("--agent", required=True)
    guard.add_argument("--db", required=True)
    args = parser.parse_args(argv)
    if args.command == "guard":
        db = Database(args.db)
        manager = WorktreeManager(db, Path.cwd())
        conflicts = manager.guard_staged(args.agent)
        if conflicts:
            for conflict in conflicts:
                print(
                    f"ForgeCorp lease conflict: {conflict['path']} is leased by "
                    f"{conflict['owner_agent']} ({conflict['path_glob']})",
                    file=sys.stderr,
                )
            return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main())
