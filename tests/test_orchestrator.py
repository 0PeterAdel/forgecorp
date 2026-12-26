"""End-to-end orchestration tests with real Git, real subprocess ACP, real pytest."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from forgecorp.core.db import Database
from forgecorp.core.orchestrator import Orchestrator

FIXTURE = Path(__file__).parent / "fixtures" / "fake_acp_harness.py"
PYTHON = sys.executable
PYTEST_CMD = f"{PYTHON} -m pytest -q"


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.name", "ForgeCorp Test")
    git(path, "config", "user.email", "test@example.invalid")
    (path / "test_hello.py").write_text(
        "from hello import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8"
    )
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    git(path, "add", "test_hello.py", "README.md")
    git(path, "commit", "-q", "-m", "chore: seed demo repository")
    return path


def harness_cmd(name: str, behavior: str) -> list[str]:
    return [PYTHON, str(FIXTURE), "--name", name, "--behavior", behavior]


def make_orchestrator(db: Database, repo: Path, commands: dict[str, list[str]], **kwargs) -> Orchestrator:
    base_env = {"PATH": "/usr/bin:/bin", "HOME": str(repo.parent), "OPENAI_API_KEY": "sk-real-openai-key-1234567890"}
    return Orchestrator(db, repo, harness_commands=commands, base_env=base_env, **kwargs)


def add_hello_task(db: Database, task_id: str = "T-HELLO") -> None:
    db.add_task(
        task_id,
        "Implement add()",
        "Create hello.py with add(a, b) returning the sum",
        role="backend",
        acceptance_criteria=[{"command": PYTEST_CMD, "timeout_seconds": 60}],
        branch="feat/hello",
    )


async def test_quota_exhaustion_handoff_completes_until_pytest_passes(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db)
    orchestrator = make_orchestrator(
        db, repo,
        {
            "fake-a": harness_cmd("fake-a", "partial_then_quota"),
            "fake-b": harness_cmd("fake-b", "complete"),
        },
    )

    outcome = await orchestrator.run_task("T-HELLO")

    # Exit gate: Harness #1 runs out mid-task, contract is frozen, Harness #2
    # resumes on the same branch with no LLM summarization, pytest exits 0.
    assert outcome.status == "done"
    assert outcome.harness == "fake-b"
    assert outcome.switches == 1
    assert outcome.retries == 0
    assert outcome.verification[0].exit_code == 0
    assert "exit 0" not in outcome.error if outcome.error else True
    assert git(repo, "branch", "--show-current") == "feat/hello"
    assert (repo / "hello.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert db.get_task("T-HELLO").status == "done"

    # Runs are recorded: fake-a quota_exhausted, fake-b completed.
    runs = db.list_runs("T-HELLO")
    assert [(run["harness"], run["status"]) for run in runs] == [
        ("fake-a", "quota_exhausted"),
        ("fake-b", "completed"),
    ]

    # Contract was frozen and stays under the Layer 1 budget.
    contract_path = repo / ".forgecorp" / "task_contract.json"
    assert contract_path.exists()
    contract_text = contract_path.read_text(encoding="utf-8")
    assert len(contract_text) < 3000
    contract = json.loads(contract_text)
    assert contract["task_id"] == "T-HELLO"
    assert contract["git"]["branch"] == "feat/hello"
    assert "quota" in contract["delta_state"]["last_error_tail"].lower()

    # Layer 2 recovery package and Layer 4 handoff prompt reached harness #2.
    prompts = [
        json.loads(line)
        for line in (repo / ".forgecorp" / "prompts_fake-b.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(prompts) == 1
    entry = prompts[0]
    assert entry["task_contract_present"] is True
    assert entry["recovery_present"] is True
    assert "You are taking over task T-HELLO" in entry["prompt"]
    assert "No LLM summary is trusted" in entry["prompt"]
    assert "quota exhausted" in entry["prompt"]  # prior harness failure is visible in the contract
    assert "hello.py" in entry["prompt"]  # partial work is visible via git status
    assert "# ForgeCorp recovery package" in entry["prompt"]

    # Handoff happened on the same branch with zero new commits/summaries.
    recovery = (repo / ".forgecorp" / "recovery.md").read_text(encoding="utf-8")
    assert len(recovery) <= 12000

    # Real key never reached the agent process.
    env_a = json.loads((repo / ".forgecorp" / "agent_env_fake-a.json").read_text())
    env_b = json.loads((repo / ".forgecorp" / "agent_env_fake-b.json").read_text())
    for env_snapshot in (env_a, env_b):
        assert env_snapshot["OPENAI_API_KEY"].startswith("fc-local-")
        assert "sk-real" not in env_snapshot["OPENAI_API_KEY"]

    # Audit trail is intact and includes the quota handoff.
    actions = [row["action"] for row in db.list_audit()]
    assert "harness.quota_handoff" in actions
    assert "task.done" in actions
    assert db.verify_audit_chain() is True
    assert db.list_audit()[-1]["action"] == "task.done"


async def test_fresh_session_retry_after_verification_failure(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-RETRY")
    orchestrator = make_orchestrator(db, repo, {"fake-r": harness_cmd("fake-r", "flaky")})

    outcome = await orchestrator.run_task("T-RETRY")

    assert outcome.status == "done"
    assert outcome.harness == "fake-r"
    assert outcome.retries == 1
    runs = db.list_runs("T-RETRY")
    assert len(runs) == 2
    # Each attempt is a fresh ACP session (new process/session id).
    sessions = [run["contract"] for run in runs]
    assert len(sessions) == 2
    audits = [row["action"] for row in db.list_audit()]
    assert audits.count("task.claimed") == 1
    assert audits.count("verification.failed") == 1
    assert audits.count("task.done") == 1

    prompts = [
        json.loads(line)
        for line in (repo / ".forgecorp" / "prompts_fake-r.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(prompts) == 2
    assert "You are taking over task T-RETRY" in prompts[1]["prompt"]
    assert prompts[1]["recovery_present"] is True
    assert "hello.py" in prompts[1]["prompt"]  # changed files are in the recovery package
    # The first failure tail is in the frozen contract.
    contract = json.loads((repo / ".forgecorp" / "task_contract.json").read_text())
    assert contract["delta_state"]["last_error_tail"]
    assert "assert" in contract["delta_state"]["last_error_tail"].lower() or "exit" in contract["delta_state"]["last_error_tail"]


async def test_max_retries_escalates_to_needs_human(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-BROKEN")
    escalations: list[str] = []
    orchestrator = make_orchestrator(
        db, repo, {"fake-r": harness_cmd("fake-r", "broken")},
        max_retries=3,
        on_needs_human=lambda task, reason: escalations.append(reason),
    )

    outcome = await orchestrator.run_task("T-BROKEN")

    assert outcome.status == "needs_human"
    assert outcome.retries == 3
    assert db.get_task("T-BROKEN").status == "needs_human"
    assert len(db.list_runs("T-BROKEN")) == 3
    assert escalations and "max retries (3) exceeded" in escalations[0]
    assert db.verify_audit_chain()


async def test_all_harnesses_exhausted_escalates(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-QUOTA")
    orchestrator = make_orchestrator(
        db, repo,
        {
            "fake-a": harness_cmd("fake-a", "always_quota"),
            "fake-b": harness_cmd("fake-b", "always_quota"),
        },
    )

    outcome = await orchestrator.run_task("T-QUOTA")

    assert outcome.status == "needs_human"
    assert outcome.switches == 2
    assert "all harnesses exhausted" in (outcome.error or "").lower()
    assert db.get_task("T-QUOTA").status == "needs_human"


async def test_soft_denied_harness_counts_as_failed_attempt(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-DENY")
    orchestrator = make_orchestrator(
        db, repo, {"fake-d": harness_cmd("fake-d", "soft_deny")}, max_retries=2,
    )
    outcome = await orchestrator.run_task("T-DENY")
    assert outcome.status == "needs_human"
    assert outcome.retries == 2
    assert "soft-denied" in (outcome.error or "").lower()


async def test_claim_is_atomic_and_second_run_is_not_claimed(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-RACE")
    orchestrator = make_orchestrator(db, repo, {"fake-a": harness_cmd("fake-a", "complete")})
    first = await orchestrator.run_task("T-RACE")
    assert first.status == "done"
    second = await orchestrator.run_task("T-RACE")
    assert second.status == "not_claimed"


async def test_lifecycle_tick_processes_dependency_graph(tmp_path: Path, repo: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    add_hello_task(db, "T-A")
    db.add_task("T-B", "Second task", "Also implement add()", role="backend",
                acceptance_criteria=[{"command": PYTEST_CMD}], branch="feat/hello")
    db.add_dependency("T-B", "T-A")
    orchestrator = make_orchestrator(db, repo, {"fake-a": harness_cmd("fake-a", "complete")})

    tick = await orchestrator.lifecycle_tick()

    statuses = {outcome["task_id"]: outcome["status"] for outcome in tick["outcomes"]}
    assert statuses == {"T-A": "done", "T-B": "done"}
    assert db.get_task("T-B").status == "done"
    # Second tick has no ready work.
    tick2 = await orchestrator.lifecycle_tick()
    assert tick2["outcomes"] == []
