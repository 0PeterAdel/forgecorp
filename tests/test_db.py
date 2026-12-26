"""Tests for the SQLite WAL storage layer."""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from forgecorp.core.db import Database, globs_overlap, iso, parse_iso, utcnow


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "test.db")


def test_wal_mode_and_schema_tables(db: Database) -> None:
    with db.connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert mode.lower() == "wal"
    for name in ("tasks", "dependencies", "file_leases", "agent_mail", "runs",
                 "provider_cooldowns", "audit_log"):
        assert name in tables


def test_task_dependency_graph_and_ready_order(db: Database) -> None:
    db.add_task("epic", "Epic", "Ship feature", role="cto", priority=1)
    db.add_task("api", "Build API", "Create endpoints", role="backend", parent_id="epic", priority=5)
    db.add_task("ui", "Build UI", "Create screens", role="frontend", parent_id="epic", priority=4)
    db.add_task("qa", "Verify", "Run tests", role="qa", parent_id="epic", priority=2)
    db.add_dependency("qa", "api")
    db.add_dependency("qa", "ui")

    assert [task.id for task in db.ready_tasks()] == ["api", "ui", "epic"]
    assert db.get_task("qa").status == "blocked"

    # QA stays blocked until both dependencies are done.
    db.finish_task("api")
    assert db.get_task("qa").status == "blocked"
    db.finish_task("ui")
    assert db.get_task("qa").status == "ready"
    qa = db.get_task("qa")
    assert qa.goal_ancestry == ["epic"]


def test_dependency_cycle_is_rejected(db: Database) -> None:
    db.add_task("a", "A", "a")
    db.add_task("b", "B", "b")
    db.add_dependency("b", "a")
    with pytest.raises(ValueError, match="cycle"):
        db.add_dependency("a", "b")
    with pytest.raises(ValueError, match="itself"):
        db.add_dependency("a", "a")


def test_atomic_checkout_only_one_winner(db: Database) -> None:
    db.add_task("t1", "Race task", "Only one agent may win")
    barrier = threading.Barrier(8)
    results: list[bool] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        barrier.wait()
        won = db.claim_task("t1", f"agent-{index}")
        with lock:
            results.append(won)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 1
    task = db.get_task("t1")
    assert task.status == "in_progress"
    assert task.attempt == 1
    assert task.owner_agent is not None


def test_claim_respects_unfinished_dependencies(db: Database) -> None:
    db.add_task("dep", "Dependency", "first")
    db.add_task("child", "Child", "second")
    db.add_dependency("child", "dep")
    assert db.claim_task("child", "agent") is False
    assert db.claim_task("dep", "agent") is True
    db.finish_task("dep")
    assert db.claim_task("child", "agent") is True


def test_file_lease_conflicts_ttl_and_release(db: Database) -> None:
    now = utcnow()
    lease_id = db.acquire_lease("src/api/**", "backend", ttl_seconds=60, now=now)
    assert lease_id is not None
    # Overlapping glob from another agent is refused.
    assert db.acquire_lease("src/api/users.py", "frontend", now=now) is None
    # Same owner may re-acquire/overlap.
    assert db.acquire_lease("src/api/**", "backend", ttl_seconds=60, now=now) == lease_id
    # Non-overlapping glob is granted.
    other = db.acquire_lease("web/**", "frontend", now=now)
    assert other is not None

    # Pre-commit guard reports the conflicting lease for a concrete path.
    conflicts = db.check_lease_conflict("src/api/users.py", "frontend", now=now)
    assert [c["owner_agent"] for c in conflicts] == ["backend"]
    assert db.check_lease_conflict("web/app.js", "frontend", now=now) == []  # own lease
    assert db.check_lease_conflict("web/app.js", "backend", now=now)[0]["owner_agent"] == "frontend"
    assert db.check_lease_conflict("docs/README.md", "backend", now=now) == []

    # After TTL expiry, the lease no longer blocks anyone.
    later = now + timedelta(seconds=61)
    assert db.acquire_lease("src/api/users.py", "frontend", now=later) is not None
    expired = db.check_lease_conflict("src/other.py", "qa", now=later)
    assert all(row["owner_agent"] != "backend" for row in expired)
    assert db.release_lease(lease_id) is False  # already expired


def test_glob_overlap_cases() -> None:
    assert globs_overlap("src/api/**", "src/api/users.py")
    assert globs_overlap("*.py", "src/main.py") is False  # fnmatch '*' does not cross '/'
    assert globs_overlap("src/*.py", "src/main.py")
    assert not globs_overlap("src/api/**", "web/**")
    assert globs_overlap("**", "anything/at/all.txt")
    assert globs_overlap("src/app.py", "src/app.py")


def test_agent_mail_inbox_threads_and_fts(db: Database) -> None:
    first = db.send_mail("cto", "backend", "Contract: auth", "Implement token rotation endpoints",
                         thread_id="thread-1", task_id="t1")
    db.send_mail("cto", "frontend", "Contract: login", "Build the login screen", thread_id="thread-2")
    db.send_mail("backend", "cto", "Re: Contract: auth", "Rotation endpoint ready", thread_id="thread-1")

    inbox = db.fetch_inbox("backend")
    assert [m["id"] for m in inbox] == [first]
    assert db.fetch_inbox("backend", unread_only=True) == inbox

    db.mark_mail_read(first)
    assert db.fetch_inbox("backend", unread_only=True) == []

    hits = db.search_mail("rotation")
    assert {hit["recipient"] for hit in hits} == {"backend", "cto"}
    assert json.loads(json.dumps(hits[0]))  # rows are JSON serializable


def test_provider_cooldown_retry_after_is_authoritative(db: Database) -> None:
    now = utcnow()
    until_long = now + timedelta(seconds=120)
    stored = db.set_cooldown("freellmapi:key1", cooldown_until=until_long, retry_after_seconds=120,
                             reason="429")
    assert stored == parse_iso(iso(until_long))
    assert db.set_cooldown("freellmapi:key1", cooldown_until=until_long, retry_after_seconds=120) == stored
    assert db.is_cooled_down("freellmapi:key1", now=now)

    # A shorter heuristic must not overwrite the authoritative Retry-After.
    shorter = now + timedelta(seconds=5)
    result = db.set_cooldown("freellmapi:key1", cooldown_until=shorter, retry_after_seconds=5,
                             reason="heuristic")
    assert result == stored
    assert db.get_cooldown("freellmapi:key1")["retry_after_seconds"] == 120

    # A longer cooldown is allowed to extend it.
    longer = now + timedelta(seconds=600)
    assert db.set_cooldown("freellmapi:key1", cooldown_until=longer, retry_after_seconds=600) == parse_iso(iso(longer))
    assert not db.is_cooled_down("freellmapi:key1", now=longer + timedelta(seconds=1))


def test_runs_and_audit_chain(db: Database) -> None:
    run_id = db.record_run("t1", agent="@Backend", harness="opencode", model="m", provider="p",
                           contract={"task_id": "t1"})
    db.finish_run(run_id, status="completed", exit_code=0, tokens_in=10, tokens_out=20)
    runs = db.list_runs("t1")
    assert runs[0]["status"] == "completed"
    assert runs[0]["tokens_out"] == 20

    for index in range(5):
        db.audit("task.transition", actor="@CTO", target=f"t{index}", detail={"status": "ready"})
    entries = db.list_audit()
    assert len(entries) == 5
    assert entries[-1]["prev_hash"] == entries[-2]["hash"]
    assert db.verify_audit_chain() is True

    # Tampering with a row breaks the chain.
    with db.transaction() as conn:
        conn.execute("UPDATE audit_log SET detail = 'tampered' WHERE id = 2")
    assert db.verify_audit_chain() is False


def test_sessions_and_events(db: Database) -> None:
    db.create_session("s1", task_id="t1", role="backend", harness="opencode")
    db.append_session_event("s1", "tool", {"name": "pytest", "exit": 0})
    db.append_session_event("s1", "stdout", "ok")
    events = db.session_events("s1")
    assert [event["kind"] for event in events] == ["tool", "stdout"]
    assert json.loads(events[0]["payload"])["exit"] == 0
