"""API surface behind the Glass Lab command center UI.

Covers threads, settings, role config updates, telemetry, model catalog,
MCP info, task controls, ACE pruning, chat fallback/override, and auto-launch.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.ladder import CapabilityRouter, TransportResponse, load_roles

REPO_ROOT = Path(__file__).resolve().parents[1]
PYTEST_CMD = "true"


class FakeRouterTransport:
    """Deterministic transport for router override and catalog tests."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    async def send(self, entry, request):  # noqa: ANN001
        self.requests.append({"entry": entry, "request": request})
        return TransportResponse(
            status_code=200,
            headers={},
            body={"choices": [{"message": {"content": f"live reply from {entry.model}"}}]},
        )

    async def discover_models(self, *, refresh: bool = False) -> list[str]:
        return ["auto:coding-tested", "claude-sonnet-4-5", "custom-test-model"]

    async def health(self) -> dict:
        return {"live": True, "models_count": 3, "base_url": "http://fake", "sample": ["auto:coding-tested"]}


@pytest.fixture()
def app_env(tmp_path: Path):
    roles_copy = tmp_path / "roles.yaml"
    shutil.copy(REPO_ROOT / "config" / "roles.yaml", roles_copy)
    registry = load_roles(roles_copy)
    db = Database(tmp_path / "ui.db")
    transport = FakeRouterTransport()
    router = CapabilityRouter(db, registry, transport=transport)
    app = create_app(
        db=db,
        db_path=tmp_path / "ui.db",
        roles=registry,
        roles_path=roles_copy,
        router=router,
        telegram=TelegramBot(dry_run=True),
        notifier=NtfyNotifier(dry_run=True),
        voice_overrides={},
    )
    return {
        "app": app,
        "client": TestClient(app),
        "db": db,
        "router": router,
        "transport": transport,
        "roles_copy": roles_copy,
    }


def test_threads_crud_and_validation(app_env) -> None:
    client = app_env["client"]
    assert client.get("/api/threads").json()["threads"] == []

    created = client.post("/api/threads", json={"kind": "boardroom", "mode": "boardroom", "role": "cto"})
    assert created.status_code == 201
    thread = created.json()
    thread_id = thread["id"]
    assert thread_id.startswith("thr-")
    assert thread["kind"] == "boardroom" and thread["messages"] == []

    listed = client.get("/api/threads").json()["threads"]
    assert [item["id"] for item in listed] == [thread_id]

    patched = client.patch(
        f"/api/threads/{thread_id}",
        json={
            "title": "Launch review",
            "messages": [
                {"id": "m1", "role": "human", "text": "مرحبا CTO", "ts": "10:00:00"},
                {"id": "m2", "role": "assistant", "persona": "cto", "text": "جاهز", "ts": "10:00:01"},
            ],
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["title"] == "Launch review"
    assert len(body["messages"]) == 2 and body["messages"][0]["text"] == "مرحبا CTO"
    fetched = client.get(f"/api/threads/{thread_id}").json()
    assert fetched["message_count"] == 2

    assert client.patch(f"/api/threads/{thread_id}", json={"kind": "bad"}).status_code == 400
    assert client.patch(f"/api/threads/{thread_id}", json={"mode": "bad"}).status_code == 400
    assert client.patch(f"/api/threads/{thread_id}", json={"role": "nobody"}).status_code == 400
    assert client.patch(f"/api/threads/{thread_id}", json={"title": "  "}).status_code == 400
    assert client.get("/api/threads/thr-missing").status_code == 404
    assert client.patch("/api/threads/thr-missing", json={"title": "x"}).status_code == 404

    deleted = client.delete(f"/api/threads/{thread_id}")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.get(f"/api/threads/{thread_id}").status_code == 404
    assert client.delete(f"/api/threads/{thread_id}").status_code == 404


def test_settings_update_validation_and_persistence(app_env) -> None:
    client = app_env["client"]
    initial = client.get("/api/settings").json()
    assert initial["settings"]["auto_launch"] is False
    assert initial["settings"]["default_mode"] == "direct"
    assert initial["api_base"] == "/api"
    assert initial["workspace"]

    saved = client.put("/api/settings", json={
        "auto_launch": True,
        "workspace_label": "Glass Lab",
        "default_mode": "sprint",
        "default_role": "backend",
    })
    assert saved.status_code == 200
    assert saved.json()["settings"]["auto_launch"] is True
    assert saved.json()["settings"]["workspace_label"] == "Glass Lab"
    assert saved.json()["settings"]["default_role"] == "backend"

    # Persisted in SQLite, not just process memory.
    assert app_env["db"].get_settings()["auto_launch"] == "true"

    assert client.put("/api/settings", json={"auto_launch": "yes"}).status_code == 422
    assert client.put("/api/settings", json={"default_mode": "invalid"}).status_code == 400
    assert client.put("/api/settings", json={"default_role": "nobody"}).status_code == 400
    assert client.put("/api/settings", json={"workspace_label": "   "}).status_code == 400
    assert client.put("/api/settings", json={}).status_code == 400

    # Reset to 1-tap approval for later tests in this fixture.
    assert client.put("/api/settings", json={"auto_launch": False}).status_code == 200


def test_roles_config_endpoint_updates_yaml_safely(app_env) -> None:
    client = app_env["client"]
    before = client.get("/api/roles/config").json()
    assert before["options"]["harnesses"] == ["opencode", "codex", "agy", "claude", "pi"]
    assert "1-expert" in before["options"]["tiers"]
    roles_copy = app_env["roles_copy"]

    updated = client.put("/api/roles/config", json={"roles": {
        "backend": {"preferred_harness": "codex", "preferred_tier": "standard", "model": "gpt-5-codex"},
    }})
    assert updated.status_code == 200
    backend = next(role for role in updated.json()["roles"] if role["name"] == "backend")
    assert backend["preferred_harness"] == "codex" and backend["preferred_tier"] == "standard"
    assert backend["ladder"][0] == {
        "tier": "standard", "harness": "codex", "model": "gpt-5-codex", "provider": "codex",
    }
    on_disk = yaml.safe_load(roles_copy.read_text(encoding="utf-8"))
    assert on_disk["roles"]["backend"]["preferred_harness"] == "codex"
    assert on_disk["roles"]["backend"]["ladder"][0]["model"] == "gpt-5-codex"
    # Runtime registry was reloaded for both the API and router.
    assert app_env["router"].registry.roles["backend"].preferred_harness == "codex"
    assert client.get("/api/roles").json()["roles"][1]["preferred_harness"] in {"opencode", "codex"}

    # Freellmapi model ids get the provider prefix normalized.
    updated2 = client.put("/api/roles/config", json={"roles": {
        "backend": {"preferred_harness": "opencode", "model": "claude-sonnet-4-5"},
    }})
    assert updated2.status_code == 200
    backend2 = next(role for role in updated2.json()["roles"] if role["name"] == "backend")
    assert backend2["ladder"][0]["model"] == "freellmapi/claude-sonnet-4-5"
    assert backend2["ladder"][0]["provider"] == "freellmapi"

    assert client.put("/api/roles/config", json={"roles": {}}).status_code == 400
    assert client.put("/api/roles/config", json={"roles": {"ghost": {"preferred_harness": "opencode"}}}).status_code == 400
    assert client.put("/api/roles/config", json={"roles": {"backend": {"preferred_harness": "nope"}}}).status_code == 400
    assert client.put("/api/roles/config", json={"roles": {"backend": {"preferred_tier": "nope"}}}).status_code == 400
    assert client.put("/api/roles/config", json={"roles": {"backend": {"model": "two words"}}}).status_code == 400


def test_telemetry_models_and_mcp_info(app_env) -> None:
    client = app_env["client"]
    telemetry = client.get("/api/system/telemetry")
    assert telemetry.status_code == 200
    data = telemetry.json()
    for key in ("active_tasks", "tasks_total", "tokens_per_second", "activity", "uptime_seconds",
                "worktrees", "models_count", "services_online", "services_total", "services",
                "default_channel", "ram", "rss_mb", "profile"):
        assert key in data, key
    assert data["services_total"] >= 1 and data["services_online"] >= 1  # fake FreeLLMAPI is live
    assert isinstance(data["activity"], list) and data["activity"]
    assert data["tokens_source"] == "none" and data["tokens_per_second"] == 0.0

    models = client.get("/api/models").json()
    assert models["source"] == "freellmapi"
    assert len(models["channels"]) >= 3
    opencode = [item for item in models["channels"] if item["harness"] == "opencode"]
    assert any(item["model"] == "freellmapi/auto:coding-tested" for item in opencode)
    assert {item["name"] for item in models["harnesses"]} >= {"opencode", "codex", "agy", "pi"}
    assert models["default_channel"]["model"]

    mcp = client.get("/api/mcp").json()
    assert mcp["server"]["name"] == "forgecorp-internal"
    assert mcp["endpoints"]["streamable_http"] == "/mcp"
    assert {"agent_mail", "file_lease", "session_read", "memory"} <= {tool["name"] for tool in mcp["tools"]}
    assert all(tool["fields"] for tool in mcp["tools"])
    assert len(mcp["skills"]) >= 4


def test_task_pause_retry_cancel_controls(app_env) -> None:
    client = app_env["client"]
    created = client.post("/api/tasks", json={
        "id": "T-CTRL", "title": "Control me", "goal": "Test controls", "role": "backend",
    })
    assert created.status_code == 201 and created.json()["status"] == "ready"

    paused = client.post("/api/tasks/T-CTRL/pause", json={})
    assert paused.status_code == 200 and paused.json()["status"] == "paused"
    # Paused task is not claimable by the orchestrator.
    assert all(task.id != "T-CTRL" for task in app_env["db"].ready_tasks())

    resumed = client.post("/api/tasks/T-CTRL/retry", json={})
    assert resumed.status_code == 200 and resumed.json()["status"] == "ready"

    cancelled = client.post("/api/tasks/T-CTRL/cancel", json={})
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post("/api/tasks/T-CTRL/pause", json={}).status_code == 409
    assert client.post("/api/tasks/T-CTRL/cancel", json={}).status_code == 409

    retried = client.post("/api/tasks/T-CTRL/retry", json={})
    assert retried.status_code == 200 and retried.json()["status"] == "ready"
    assert client.post("/api/tasks/missing/pause", json={}).status_code == 404
    assert client.post("/api/tasks/T-CTRL/explode", json={}).status_code == 404
    assert app_env["db"].verify_audit_chain() is True


def test_legacy_database_migrates_task_status_constraint(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, goal TEXT NOT NULL,
            goal_ancestry TEXT NOT NULL DEFAULT '[]', parent_id TEXT,
            role TEXT NOT NULL DEFAULT 'backend',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','ready','in_progress','blocked','done','failed','needs_human')),
            priority INTEGER NOT NULL DEFAULT 0, acceptance_criteria TEXT NOT NULL DEFAULT '[]',
            branch TEXT, base_commit TEXT, owner_agent TEXT, attempt INTEGER NOT NULL DEFAULT 0,
            lease_expires_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO tasks (id, title, goal, status, created_at, updated_at)
        VALUES ('OLD-1', 'Legacy task', 'Migrate me', 'ready', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    assert db.get_task("OLD-1").status == "ready"
    paused = db.control_task("OLD-1", "pause")
    assert paused.status == "paused"
    assert db.control_task("OLD-1", "cancel").status == "cancelled"


def test_playbook_rules_can_be_inspected_and_pruned(app_env) -> None:
    client = app_env["client"]
    ace = ACEMemory(app_env["db"])
    first_id = ace.add_rule("backend", "Always run pytest before marking a task done.", tag="helpful")
    second_id = ace.add_rule("backend", "Never skip acceptance checks.", tag="helpful")

    payload = client.get("/api/playbooks").json()
    backend = next(role for role in payload["roles"] if role["name"] == "backend")
    assert backend["helpful"] == 2
    assert {rule["id"] for rule in backend["rules"]} >= {first_id, second_id}

    pruned = client.delete(f"/api/playbooks/roles/backend/rules/{first_id}")
    assert pruned.status_code == 200 and pruned.json()["pruned"] is True
    after = client.get("/api/playbooks").json()
    backend_after = next(role for role in after["roles"] if role["name"] == "backend")
    assert backend_after["helpful"] == 1
    rule = next(item for item in backend_after["rules"] if item["id"] == first_id)
    assert rule["active"] is False
    assert client.delete(f"/api/playbooks/roles/backend/rules/{first_id}").status_code == 200  # idempotent deactivate
    assert client.delete("/api/playbooks/roles/backend/rules/999999").status_code == 404
    assert client.delete("/api/playbooks/roles/ghost/rules/1").status_code == 404


def test_chat_uses_explicit_model_and_falls_back_without_router(app_env, tmp_path: Path, monkeypatch) -> None:
    client = app_env["client"]
    response = client.post("/api/chat", json={
        "text": "Plan the export endpoint",
        "role": "backend",
        "model": "freellmapi/auto:coding-tested",
        "harness": "opencode",
        "history": [{"role": "assistant", "text": "Ready."}],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "router"
    assert body["reply"]["persona"] == "backend"
    assert "auto:coding-tested" in body["reply"]["text"]
    assert body["channel"] == "freellmapi:opencode:freellmapi/auto:coding-tested"
    assert body["model"] == "freellmapi/auto:coding-tested"
    assert body["error"] is None
    sent = app_env["transport"].requests[-1]
    assert sent["entry"].harness == "opencode" and sent["entry"].model == "freellmapi/auto:coding-tested"
    assert sent["request"]["messages"][0]["role"] == "system"
    assert any(item["content"] == "Ready." for item in sent["request"]["messages"])
    assert client.post("/api/chat", json={"text": "   "}).status_code == 400

    # No router configured: deterministic fallback with an explicit error note.
    # Other tests may have loaded .env, so clear the key to force the unconfigured path.
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    db = Database(tmp_path / "norouter.db")
    registry = load_roles()
    app = create_app(
        db=db, db_path=tmp_path / "norouter.db", roles=registry, router=None,
        telegram=TelegramBot(dry_run=True), notifier=NtfyNotifier(dry_run=True),
    )
    fallback_client = TestClient(app)
    fallback = fallback_client.post("/api/chat", json={"text": "hello", "role": "qa"})
    assert fallback.status_code == 200
    payload = fallback.json()
    assert payload["source"] == "fallback"
    assert payload["error"] and "not configured" in payload["error"]
    assert "@QA" in payload["reply"]["text"] and "fallback" in payload["reply"]["text"]


def test_compile_auto_launch_creates_tasks_without_approval_tap(app_env) -> None:
    client = app_env["client"]
    compiled = client.post("/api/meeting/compile", json={
        "transcript": "Human: Backend build the export endpoint. QA test the export.",
        "title": "Auto launch sprint",
        "acceptance_commands": {"build": [PYTEST_CMD], "test": [PYTEST_CMD]},
        "auto_launch": True,
    })
    assert compiled.status_code == 200, compiled.text
    body = compiled.json()
    assert body["auto_launched"] is True and body["launched"] is False
    assert body["card"]["status"] == "approved"
    assert len(body["tasks"]) == 2
    tasks = client.get("/api/tasks").json()["tasks"]
    assert {task["id"] for task in tasks} == set(body["tasks"])
    assert all(task["status"] in {"ready", "blocked"} for task in tasks)

    # Saved setting drives auto-launch when the request omits it.
    assert client.put("/api/settings", json={"auto_launch": True}).status_code == 200
    second = client.post("/api/meeting/compile", json={
        "transcript": "Human: Frontend build the settings panel.",
        "title": "Saved setting sprint",
    })
    assert second.status_code == 200
    assert second.json()["auto_launched"] is True
    assert second.json()["card"]["status"] == "approved"
