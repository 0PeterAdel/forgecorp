"""Autonomous orchestration loop.

Invariants:
- Fresh ACP session per atomic subtask (Ralph Wiggum pattern).
- An LLM claiming "done" never closes a task: deterministic acceptance
  commands must exit 0 (verification gate).
- On harness quota exhaustion, freeze the Fixed Task Contract and hand off to
  the next ACP harness on the same Git branch with zero LLM summarization.
- Hard caps: max_retries (default 5) per subtask, max_switches (default 8).
  Exceeding a cap escalates the task to NEEDS_HUMAN.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from forgecorp.core.contract import (
    TaskContract,
    build_handoff_prompt,
    build_recovery_package,
    freeze_contract,
    write_contract_file,
)
from forgecorp.core.db import Database, Task, iso, utcnow
from forgecorp.harnesses.acp_client import (
    ACPError,
    HarnessQuotaExhausted,
    HarnessSoftDenied,
    HarnessSpec,
    default_harness_specs,
    open_harness_session,
)
from forgecorp.routing.ladder import LadderEntry, RoleConfig, RoleRegistry, load_roles
from forgecorp.routing.secret_proxy import build_agent_env, redact_secrets


@dataclass(slots=True)
class VerificationResult:
    command: str
    exit_code: int
    output_tail: str

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "exit_code": self.exit_code, "output_tail": self.output_tail}


@dataclass(slots=True)
class TaskOutcome:
    task_id: str
    status: str  # done | needs_human | not_claimed | failed
    harness: str | None = None
    switches: int = 0
    retries: int = 0
    verification: list[VerificationResult] = field(default_factory=list)
    contract: TaskContract | None = None
    error: str | None = None


class Orchestrator:
    """Runs ready tasks to verified completion with failover and caps."""

    def __init__(
        self,
        db: Database,
        repo_path: str | Path,
        *,
        roles: RoleRegistry | None = None,
        harness_commands: Mapping[str, list[str]] | None = None,
        max_retries: int = 5,
        max_switches: int = 8,
        lease_seconds: int = 1800,
        verification_timeout: float = 120.0,
        prompt_timeout: float = 900.0,
        base_env: Mapping[str, str] | None = None,
        extra_env: Mapping[str, str] | None = None,
        on_needs_human: Callable[[Task, str], None] | None = None,
    ) -> None:
        self.db = db
        self.repo_path = Path(repo_path).resolve()
        self.roles = roles or load_roles()
        if harness_commands is None:
            harness_commands = {
                name: list(spec.command) for name, spec in default_harness_specs().items()
            }
        self.harness_commands = {name: list(cmd) for name, cmd in harness_commands.items()}
        self.max_retries = max_retries
        self.max_switches = max_switches
        self.lease_seconds = lease_seconds
        self.verification_timeout = verification_timeout
        self.prompt_timeout = prompt_timeout
        self.base_env = dict(os.environ if base_env is None else base_env)
        self.extra_env = dict(extra_env or {})
        self.on_needs_human = on_needs_human
        self.state_dir = self.repo_path / ".forgecorp"

    # ---------------------------------------------------------------- helpers
    def _git(self, *args: str) -> tuple[int, str, str]:
        proc = subprocess.run(
            ["git", *args],
            cwd=self.repo_path,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _head_commit(self) -> str | None:
        code, out, _ = self._git("rev-parse", "HEAD")
        return out if code == 0 and out else None

    def _ensure_branch_name(self, task: Task) -> str:
        safe = "".join(ch if ch.isalnum() or ch in "-_/" else "-" for ch in task.id.lower())
        return f"feat/{safe}"

    def _prepare_branch(self, branch: str) -> None:
        code, current, _ = self._git("branch", "--show-current")
        if code == 0 and current == branch:
            return
        exists, _, _ = self._git("rev-parse", "--verify", f"refs/heads/{branch}")
        if exists == 0:
            code, _, err = self._git("switch", branch)
        else:
            code, _, err = self._git("switch", "-c", branch)
        if code != 0:
            raise RuntimeError(f"Could not switch to branch {branch}: {err}")

    def _ensure_state_excluded(self) -> None:
        code, git_dir, _ = self._git("rev-parse", "--git-dir")
        if code != 0:
            return
        exclude = self.repo_path / git_dir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if ".forgecorp/" not in text.splitlines():
            exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n") + ".forgecorp/\n", encoding="utf-8")

    def _changed_files(self) -> list[str]:
        _, out, _ = self._git("status", "--porcelain")
        files: list[str] = []
        for line in out.splitlines():
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            path = path.strip('"')
            if path and not path.startswith(".forgecorp/"):
                files.append(path)
        return files

    def _entry_for(self, role: RoleConfig, harness: str) -> LadderEntry:
        for entry in role.ladder:
            if entry.harness == harness:
                return entry
        return LadderEntry(
            tier=role.preferred_tier or "strong",
            harness=harness,
            model=f"{harness}/default",
            provider=harness,
        )

    def _harness_order(self, role: RoleConfig) -> list[str]:
        order: list[str] = []
        for entry in role.ladder:
            if entry.harness in self.harness_commands and entry.harness not in order:
                order.append(entry.harness)
        for name in self.harness_commands:
            if name not in order:
                order.append(name)
        return order

    def _spec_for(self, harness: str) -> HarnessSpec:
        defaults = default_harness_specs()
        permissions: list[str] = []
        if harness == "agy":
            permissions = list(defaults["agy"].permissions_allow)
        command = list(self.harness_commands[harness])
        protocol = "acp"
        if harness == "codex" and command[1:2] == ["exec"]:
            protocol = "codex-exec"
        elif harness in defaults and defaults[harness].command == command:
            protocol = defaults[harness].protocol
        return HarnessSpec(
            name=harness,
            command=command,
            permissions_allow=permissions,
            prompt_timeout=self.prompt_timeout,
            protocol=protocol,
        )

    def _agent_env(self, session_id: str) -> dict[str, str]:
        env = build_agent_env(session_id, self.base_env)
        env.update(self.extra_env)
        return env

    def _initial_prompt(self, contract: TaskContract) -> str:
        criteria = "\n".join(f"- {criterion.command}" for criterion in contract.acceptance_criteria)
        return (
            f"Task {contract.task_id}: {contract.goal}\n"
            f"Role: {contract.role}\n"
            f"Branch: {contract.git.branch}\n"
            f"Task contract file: .forgecorp/task_contract.json\n"
            f"Acceptance criteria:\n{criteria}\n"
            "Work directly in the repository and run the acceptance commands before finishing."
        )

    # --------------------------------------------------------------- commands
    async def _run_command(self, command: str, cwd: Path, timeout: float) -> tuple[int, str]:
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            return 2, f"invalid command: {exc}"
        if not argv:
            return 2, "empty command"
        env = build_agent_env("verify", self.base_env)
        # Keep bytecode caches out of the repo and out of stale-cache reuse:
        # agents can rewrite a file with the same size within the same second.
        cache_dir = tempfile.mkdtemp(prefix="forgecorp-pycache-")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = cache_dir
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            shutil.rmtree(cache_dir, ignore_errors=True)
            return 127, f"command not found: {exc}"
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=max(1.0, timeout))
            exit_code = process.returncode if process.returncode is not None else 1
            return exit_code, redact_secrets(stdout.decode("utf-8", errors="replace"))
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return 124, f"command timed out after {timeout}s"
        finally:
            shutil.rmtree(cache_dir, ignore_errors=True)

    async def _verify(self, task: Task) -> list[VerificationResult]:
        criteria = task.acceptance_criteria
        if not criteria:
            return [VerificationResult("(no acceptance criteria)", 1, "task has no acceptance criteria commands")]
        results: list[VerificationResult] = []
        for criterion in criteria:
            command = str(criterion.get("command", "")).strip()
            if not command:
                results.append(VerificationResult(command, 2, "empty acceptance command"))
                continue
            cwd = self.repo_path / (criterion.get("cwd") or ".")
            timeout = float(criterion.get("timeout_seconds") or self.verification_timeout)
            exit_code, output = await self._run_command(command, cwd, timeout)
            tail = output[-500:] if len(output) > 500 else output
            results.append(VerificationResult(command, exit_code, redact_secrets(tail)))
        return results

    # -------------------------------------------------------------- execution
    def _escalate(
        self,
        task: Task,
        reason: str,
        *,
        harness: str | None = None,
        retries: int = 0,
        switches: int = 0,
        verification: list[VerificationResult] | None = None,
        contract: TaskContract | None = None,
    ) -> TaskOutcome:
        error = redact_secrets(reason)
        self.db.finish_task(task.id, "needs_human")
        self.db.audit(
            "task.needs_human",
            actor="orchestrator",
            target=task.id,
            detail={"reason": error[:300], "harness": harness, "retries": retries, "switches": switches},
        )
        if self.on_needs_human is not None:
            try:
                self.on_needs_human(task, error)
            except Exception:  # notification must never hide the escalation
                pass
        return TaskOutcome(
            task_id=task.id,
            status="needs_human",
            harness=harness,
            switches=switches,
            retries=retries,
            verification=verification or [],
            contract=contract,
            error=error,
        )

    async def run_task(self, task_id: str, *, agent: str = "orchestrator") -> TaskOutcome:
        db = self.db
        task = db.get_task(task_id)
        if not db.claim_task(task_id, agent, lease_seconds=self.lease_seconds):
            return TaskOutcome(task_id=task_id, status="not_claimed", error="task could not be claimed")

        role = self.roles.roles.get(task.role) or self.roles.roles["backend"]
        harness_order = self._harness_order(role)
        if not harness_order:
            return self._escalate(task, "no harness configured")

        branch = task.branch or self._ensure_branch_name(task)
        self._prepare_branch(branch)
        self._ensure_state_excluded()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        db.audit("task.claimed", actor=agent, target=task.id, detail={"branch": branch, "role": task.role})

        retries = 0
        switches = 0
        harness_idx = 0
        done_files: list[str] = []
        in_progress: list[str] = []
        last_error = ""
        verification: list[VerificationResult] = []
        tool_log: list[str] = []
        prev_session_id: str | None = None
        last_contract: TaskContract | None = None

        while harness_idx < len(harness_order):
            harness = harness_order[harness_idx]
            entry = self._entry_for(role, harness)

            while True:
                leases = db.active_leases(task_id=task.id)
                contract = freeze_contract(
                    task_id=task.id,
                    goal=task.goal,
                    goal_ancestry=task.goal_ancestry,
                    acceptance_criteria=task.acceptance_criteria,
                    branch=branch,
                    commit=self._head_commit(),
                    file_leases=[lease["path_glob"] for lease in leases],
                    done=done_files,
                    in_progress=in_progress,
                    last_error_tail=last_error,
                    preferred_role_tier=role.preferred_tier,
                    role=task.role,
                )
                last_contract = contract
                write_contract_file(contract, self.state_dir / "task_contract.json")

                git_status = self._git("status", "--porcelain")[1]
                git_diff = self._git("diff")[1]
                resume = prev_session_id is not None or retries > 0 or switches > 0
                if resume:
                    recovery = build_recovery_package(
                        contract,
                        git_status=git_status,
                        git_diff=git_diff,
                        tool_events=tool_log[-20:],
                        session_hint=(
                            f"session_read('{prev_session_id}', page=1)" if prev_session_id else None
                        ),
                    )
                    (self.state_dir / "recovery.md").write_text(recovery, encoding="utf-8")
                    prompt = build_handoff_prompt(contract) + "\n\n---\n" + recovery
                else:
                    prompt = self._initial_prompt(contract)

                session_id = f"{task.id}-{harness}-{retries}-{switches}-{uuid.uuid4().hex[:6]}"
                db.create_session(session_id, task_id=task.id, role=task.role, harness=harness)
                db.append_session_event(session_id, "prompt", prompt[:4000])
                run_id = db.record_run(
                    task.id,
                    agent=role.display_name,
                    harness=harness,
                    model=entry.model,
                    provider=entry.provider,
                    contract=contract.model_dump(mode="json"),
                )

                session = open_harness_session(
                    self._spec_for(harness),
                    self.repo_path,
                    env=self._agent_env(session_id),
                )
                outcome = None
                try:
                    await session.start()
                    await session.new_session()
                    rate_info = await session.read_rate_limits()
                    if session.rate_limit_exhausted(rate_info):
                        raise HarnessQuotaExhausted(
                            harness,
                            f"preflight rate limits reported exhaustion: {json.dumps(rate_info, ensure_ascii=False)}",
                        )
                    outcome = await session.prompt(prompt)
                    for update in outcome.tool_events:
                        db.append_session_event(session_id, "tool", update)
                    if outcome.text:
                        db.append_session_event(session_id, "agent", outcome.text[:4000])
                    db.finish_run(run_id, status="completed", exit_code=0)
                    tool_log.append(f"{harness} ({entry.model}): {outcome.text[:200]}")
                except HarnessQuotaExhausted as exc:
                    message = redact_secrets(str(exc))
                    db.append_session_event(session_id, "error", message)
                    db.finish_run(run_id, status="quota_exhausted", error=message)
                    last_error = message
                    prev_session_id = session_id
                    done_files = self._changed_files()
                    in_progress = [str(c.get("command", "")) for c in task.acceptance_criteria][:5]
                    tool_log.append(f"{harness}: quota exhausted")
                    switches += 1
                    db.audit(
                        "harness.quota_handoff",
                        actor=role.display_name,
                        target=task.id,
                        detail={"harness": harness, "switches": switches, "error": message[:200]},
                    )
                    if switches > self.max_switches:
                        return self._escalate(
                            task, f"max switches ({self.max_switches}) exceeded: {message}",
                            harness=harness, retries=retries, switches=switches,
                            verification=verification, contract=contract,
                        )
                    harness_idx += 1
                    if harness_idx >= len(harness_order):
                        return self._escalate(
                            task, f"all harnesses exhausted: {message}",
                            harness=harness, retries=retries, switches=switches,
                            verification=verification, contract=contract,
                        )
                    break  # hand off to the next harness on the same branch
                except (HarnessSoftDenied, ACPError, Exception) as exc:  # noqa: BLE001 - keep loop alive
                    message = redact_secrets(str(exc))
                    db.append_session_event(session_id, "error", message)
                    db.finish_run(run_id, status="failed", error=message)
                    last_error = message
                    prev_session_id = session_id
                    done_files = self._changed_files()
                    in_progress = [str(c.get("command", "")) for c in task.acceptance_criteria][:5]
                    tool_log.append(f"{harness}: {type(exc).__name__}: {message[:180]}")
                    retries += 1
                    db.audit(
                        "task.attempt_failed",
                        actor=role.display_name,
                        target=task.id,
                        detail={"harness": harness, "retries": retries, "error": message[:200]},
                    )
                    if retries >= self.max_retries:
                        return self._escalate(
                            task, f"max retries ({self.max_retries}) exceeded: {message}",
                            harness=harness, retries=retries, switches=switches,
                            verification=verification, contract=contract,
                        )
                    continue  # fresh session on the same harness
                finally:
                    await session.close()

                # ---- Deterministic verification gate (LLM claims never close tasks)
                verification = await self._verify(task)
                failing = [result for result in verification if result.exit_code != 0]
                if not failing:
                    db.finish_task(task.id, "done")
                    db.audit(
                        "task.done",
                        actor=role.display_name,
                        target=task.id,
                        detail={
                            "harness": harness,
                            "attempts": retries + 1,
                            "switches": switches,
                            "verified_commands": [result.command for result in verification],
                        },
                    )
                    return TaskOutcome(
                        task_id=task.id,
                        status="done",
                        harness=harness,
                        switches=switches,
                        retries=retries,
                        verification=verification,
                        contract=contract,
                    )

                last_error = " | ".join(
                    f"{result.command} -> exit {result.exit_code}: {result.output_tail[-250:]}"
                    for result in failing
                )[:400]
                done_files = self._changed_files()
                in_progress = [result.command for result in failing][:5]
                prev_session_id = session_id
                tool_log.append(f"verification failed: {last_error[:200]}")
                retries += 1
                db.audit(
                    "verification.failed",
                    actor="@QA",
                    target=task.id,
                    detail={"retries": retries, "commands": [result.command for result in failing]},
                )
                if retries >= self.max_retries:
                    return self._escalate(
                        task,
                        f"max retries ({self.max_retries}) exceeded after verification failure: {last_error}",
                        harness=harness,
                        retries=retries,
                        switches=switches,
                        verification=verification,
                        contract=contract,
                    )
                # Fresh session per subtask, with Layer 4 handoff + Layer 2 recovery.
                continue

        return self._escalate(
            task, "all harnesses exhausted",
            retries=retries, switches=switches, verification=verification, contract=last_contract,
        )

    # ----------------------------------------------------------- lifecycle loop
    async def run_ready_tasks(self, limit: int | None = None) -> list[TaskOutcome]:
        outcomes: list[TaskOutcome] = []
        handled: set[str] = set()
        while limit is None or len(outcomes) < limit:
            ready = [task for task in self.db.ready_tasks() if task.id not in handled]
            if not ready:
                break
            task = ready[0]
            handled.add(task.id)
            outcomes.append(await self.run_task(task.id))
            # Newly unblocked dependents become ready after a task is done.
            self.db.refresh_blocked_tasks()
        return outcomes

    async def lifecycle_tick(self) -> dict[str, Any]:
        """30-second lifecycle poller body: leases, dependency promotion, execution."""
        expired = self.db.expire_leases()
        promoted = self.db.refresh_blocked_tasks()
        outcomes = await self.run_ready_tasks()
        return {
            "expired_leases": expired,
            "promoted": promoted,
            "outcomes": [
                {"task_id": o.task_id, "status": o.status, "harness": o.harness} for o in outcomes
            ],
        }

    async def run_forever(self, interval: float = 30.0) -> None:
        while True:
            await self.lifecycle_tick()
            await asyncio.sleep(interval)
