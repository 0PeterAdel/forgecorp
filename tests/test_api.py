"""M4 exit gate: meeting -> approval card -> 1-tap approve -> execution, via API/PWA."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.core.orchestrator import Orchestrator
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.routing.ladder import load_roles

FIXTURE = Path(__file__).parent / "fixtures" / "fake_acp_harness.py"
PYTHON = sys.executable
PYTEST_CMD = f"{PYTHON} -m pytest -q"

TRANSCRIPT = (
    "Human: CTO design the payment plan. Backend and Frontend build the payment service. "
    "All four review the final diff. QA test the checkout."
)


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
    (path / "test_hello.py").write_text("from hello import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
                                        encoding="utf-8")
    git(path, "add", "test_hello.py")
    git(path, "commit", "-q", "-m", "chore: seed test")
    return path


@pytest.fixture()
def env(tmp_path: Path, repo: Path):
    db = Database(tmp_path / "api.db")
    harness = {"fake-a": [PYTHON, str(FIXTURE), "--name", "fake-a", "--behavior", "complete"]}
    base_env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "OPENAI_API_KEY": "sk-real-openai-key-1234567890"}
    orchestrator = Orchestrator(db, repo, harness_commands=harness, base_env=base_env)
    telegram = TelegramBot(dry_run=True)
    notifier = NtfyNotifier(dry_run=True)
    app = create_app(
        db=db, repo_path=repo, orchestrator=orchestrator,
        telegram=telegram, notifier=notifier, roles=load_roles(),
    )
    return {"app": app, "db": db, "repo": repo, "orchestrator": orchestrator,
            "telegram": telegram, "notifier": notifier}


def test_health_status_tasks_and_diffs(env) -> None:
    client = TestClient(env["app"])
    assert client.get("/api/health").json()["status"] == "ok"

    status = client.get("/api/status").json()
    assert status["tasks_total"] == 0
    assert status["profile"] in {"minimal-vps", "full-local", "hybrid-worker"}
    assert status["orchestrator"] is True

    created = client.post("/api/tasks", json={
        "id": "T-API", "title": "Build API", "goal": "Expose an endpoint",
        "role": "backend", "acceptance_criteria": [PYTEST_CMD], "branch": "feat/api",
    })
    assert created.status_code == 201
    assert created.json()["status"] == "ready"
    assert client.post("/api/tasks", json={"id": "T-API", "title": "dup", "goal": "dup"}).status_code == 409

    detail = client.get("/api/tasks/T-API").json()
    assert detail["runs"] == [] and detail["depends_on"] == []
    assert client.get("/api/tasks/nope").status_code == 404

    # Dependency rejection for unknown dependency.
    bad = client.post("/api/tasks", json={
        "id": "T-BAD", "title": "Bad", "goal": "Bad dep", "depends_on": ["missing"],
    })
    assert bad.status_code == 400

    diffs = client.get("/api/diffs").json()
    assert diffs["repo"] == str(env["repo"])
    assert "status" in diffs and "diff" in diffs

    roles = client.get("/api/roles").json()["roles"]
    assert {"cto", "backend", "frontend", "qa"} <= {role["name"] for role in roles}


def test_pwa_static_assets_and_websocket_hello(env) -> None:
    import re

    client = TestClient(env["app"])
    root = client.get("/")
    assert root.status_code == 200
    assert "ForgeCorp" in root.text and "manifest.json" in root.text
    # The React/Vite bundle is served from web/dist; every referenced asset loads.
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', root.text)
    assert assets, "built index.html must reference hashed Vite assets"
    for asset in assets:
        assert client.get(asset).status_code == 200, asset
    manifest = client.get("/manifest.json").json()
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/icon.svg").status_code == 200
    assert manifest["display"] == "standalone"
    assert client.get("/sw.js").status_code == 200
    # SPA fallback serves the app shell for client-side routes, API stays 404.
    deep = client.get("/board/sprint-42")
    assert deep.status_code == 200 and "ForgeCorp" in deep.text
    assert client.get("/api/does-not-exist").status_code == 404

    with client.websocket_connect("/ws/events") as websocket:
        hello = websocket.receive_json()
        assert hello["type"] == "hello"
        assert hello["board"]["tasks_total"] >= 0


def test_meeting_compile_dispatch_approve_and_launch_executes(env) -> None:
    client = TestClient(env["app"])
    acceptance = {action: [PYTEST_CMD] for action in ("design", "build", "test", "review", "analyze")}
    response = client.post("/api/meeting/compile", json={
        "transcript": TRANSCRIPT, "title": "Payment sprint", "chat_id": "owner",
        "acceptance_commands": acceptance,
    })
    assert response.status_code == 200
    payload = response.json()
    card = payload["card"]
    card_id = card["card_id"]
    assert card["status"] == "pending"
    tasks = card["plan"]["tasks"]
    assert len(tasks) == 5  # design, 2 builds, qa test, all-four review
    assert {task["role"] for task in tasks} == {"cto", "backend", "frontend", "qa"}
    review = next(task for task in tasks if task["action"] == "review")
    assert len(review["depends_on"]) == 4

    # Approval card was dispatched to Telegram and ntfy (dry-run), and is on the PWA.
    telegram_message = env["telegram"].outbox[-1]
    assert "Approve & Launch" in telegram_message["text"]
    assert telegram_message["buttons"][0][0]["callback_data"] == f"approve:{card_id}"
    assert env["notifier"].outbox[-1]["title"] == "New ForgeCorp Sprint Contract"
    approvals = client.get("/api/approvals").json()["cards"]
    assert [item["card_id"] for item in approvals] == [card_id]
    assert client.get(f"/api/approvals/{card_id}").json()["status"] == "pending"

    # 1-tap approve creates tasks, launches execution synchronously in the
    # background task, and verifies every task to done until pytest exits 0.
    approved = client.post(f"/api/approvals/{card_id}/approve", json={"approver": "human"})
    assert approved.status_code == 200
    data = approved.json()
    assert data["approved"] is True
    assert data["launched"] is True
    assert len(data["tasks"]) == 5
    assert client.get(f"/api/approvals/{card_id}").json()["status"] == "approved"

    board = client.get("/api/tasks").json()["tasks"]
    assert len(board) == 5
    assert all(task["status"] == "done" for task in board), [(t["id"], t["status"]) for t in board]
    runs = env["db"].list_runs()
    assert len(runs) == 5 and all(run["status"] == "completed" for run in runs)
    assert env["notifier"].outbox[-1]["title"] == "Sprint approved"
    assert env["db"].verify_audit_chain() is True
    actions = [entry["action"] for entry in env["db"].list_audit()]
    assert "meeting.compiled" in actions and "meeting.approved" in actions and "task.done" in actions

    # Second approve is idempotent and does not relaunch.
    again = client.post(f"/api/approvals/{card_id}/approve", json={"approver": "human"}).json()
    assert again["already_decided"] is True and again["launched"] is False


def test_bilingual_meeting_to_tasks_end_to_end(env) -> None:
    client = TestClient(env["app"])
    transcript = (
        "Human: CTO design the payment plan. Backend and Frontend build the payment service. "
        "All four review the final diff.\n"
        "Human: يا CTO صمم خطة الأمان. الباك اند يبني نظام المصادقة، والفرونت يبني شاشة الدخول. "
        "الـ QA يختبر كل شيء."
    )
    acceptance = {action: [PYTEST_CMD] for action in ("design", "build", "test", "review", "analyze")}
    compiled = client.post("/api/meeting/compile", json={
        "transcript": transcript, "title": "Bilingual sprint", "chat_id": "owner",
        "acceptance_commands": acceptance,
    })
    assert compiled.status_code == 200
    payload = compiled.json()
    card = payload["card"]
    tasks = card["plan"]["tasks"]
    assert len(tasks) == 8
    assert any(task["language"] in {"ar", "mixed"} for task in tasks)
    assert any(task["language"] == "en" for task in tasks)
    review = next(task for task in tasks if task["action"] == "review")
    assert len(review["depends_on"]) == 7
    assert any("المصادقة" in task["goal"] for task in tasks)

    # Approval card dispatched to Telegram (inline approve button) and PWA.
    assert payload["telegram"]["sent"] is True
    assert payload["telegram"]["buttons"][0][0]["callback_data"] == f"approve:{card['card_id']}"
    assert client.get(f"/api/approvals/{card['card_id']}").json()["status"] == "pending"

    approved = client.post(f"/api/approvals/{card['card_id']}/approve", json={"approver": "human"})
    assert approved.status_code == 200
    data = approved.json()
    assert data["approved"] is True and data["launched"] is True
    board = client.get("/api/tasks").json()["tasks"]
    assert len(board) == 8
    assert all(task["status"] == "done" for task in board)


def test_reject_flow_via_api(env) -> None:
    client = TestClient(env["app"])
    response = client.post("/api/meeting/compile", json={
        "transcript": "Human: Backend build the export endpoint.",
        "title": "Export",
    })
    card_id = response.json()["card"]["card_id"]
    rejected = client.post(f"/api/approvals/{card_id}/reject", json={"approver": "human"})
    assert rejected.status_code == 200 and rejected.json()["rejected"] is True
    assert client.get(f"/api/approvals/{card_id}").json()["status"] == "rejected"
    assert client.get("/api/tasks").json()["tasks"] == []
    assert client.post("/api/approvals/missing/approve", json={}).status_code == 404
    empty = client.post("/api/meeting/compile", json={"transcript": "Human: hello there"})
    assert empty.status_code == 400
