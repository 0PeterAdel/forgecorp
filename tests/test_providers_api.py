"""Providers control plane: schema v3, encrypted keys, rotation, probes."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.routing import provider_hub
from forgecorp.routing.ladder import (
    CapabilityRouter,
    FreeLLMAPITransport,
    LadderEntry,
    TransportResponse,
    load_roles,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_KEY = "sk-live-supersecret-1234567890"
RAW_KEY_2 = "sk-live-secondsecret-abcdefghij"


class FakeRouterTransport:
    async def send(self, entry, request):  # noqa: ANN001
        return TransportResponse(status_code=200, body={"choices": [{"message": {"content": "ok"}}]})

    async def discover_models(self, *, refresh: bool = False) -> list[str]:
        return ["auto:coding-tested", "claude-sonnet-4-5"]

    async def health(self) -> dict:
        return {"live": True, "models_count": 2, "base_url": "http://fake", "sample": ["auto:coding-tested"]}


@pytest.fixture()
def app_env(tmp_path: Path):
    roles_copy = tmp_path / "roles.yaml"
    shutil.copy(REPO_ROOT / "config" / "roles.yaml", roles_copy)
    registry = load_roles(roles_copy)
    db = Database(tmp_path / "providers.db")
    router = CapabilityRouter(db, registry, transport=FakeRouterTransport())
    app = create_app(
        db=db,
        db_path=tmp_path / "providers.db",
        repo_path=tmp_path,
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
        "box": SecretBox(tmp_path / ".orx" / "secret.key"),
        "tmp": tmp_path,
        "registry": registry,
    }


def test_schema_v2_to_v3_migration_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-v2.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, goal TEXT NOT NULL,
            goal_ancestry TEXT NOT NULL DEFAULT '[]', parent_id TEXT,
            role TEXT NOT NULL DEFAULT 'backend',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','ready','in_progress','blocked','done','failed','needs_human','paused','cancelled')),
            priority INTEGER NOT NULL DEFAULT 0, acceptance_criteria TEXT NOT NULL DEFAULT '[]',
            branch TEXT, base_commit TEXT, owner_agent TEXT, attempt INTEGER NOT NULL DEFAULT 0,
            lease_expires_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO tasks (id, title, goal, status, created_at, updated_at)
        VALUES ('V2-1', 'Old task', 'Keep me', 'ready', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        PRAGMA user_version=2;
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    assert db.get_task("V2-1").title == "Old task"
    with db.connect() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert version == 3
    assert {"provider_channels", "provider_keys", "mcp_servers", "mcp_role_permissions", "app_connectors"} <= tables


def test_list_providers_seeds_freellmapi_without_raw_secrets(app_env) -> None:
    client = app_env["client"]
    response = client.get("/api/providers")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] >= 1
    freellmapi = next(item for item in payload["providers"] if item["provider_type"] == "freellmapi")
    assert freellmapi["enabled"] is True
    assert payload["secret_storage"]["mode"] == "encrypted-local-keyfile"
    assert payload["secret_storage"]["plaintext_fallback"] is False
    assert payload["stats"]["total_channels"] == payload["count"]
    assert payload["rotation_strategies"] == ["priority", "round_robin", "random"]
    assert "freellmapi" in payload["presets"]
    # Keys are never included in the payload.
    assert "sk-live" not in response.text


def test_provider_channel_crud_and_key_masking(app_env) -> None:
    client = app_env["client"]
    created = client.post("/api/providers", json={
        "name": "Groq Pool",
        "provider_type": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": RAW_KEY,
        "key_label": "Primary",
        "rotation_strategy": "round_robin",
        "priority": 5,
        "weight": 3,
    })
    assert created.status_code == 201, created.text
    channel = created.json()["provider"]
    channel_id = channel["id"]
    assert channel["rotation_strategy"] == "round_robin"
    assert channel["weight"] == 3
    assert channel["keys"][0]["masked"] == mask_secret(RAW_KEY)
    assert RAW_KEY not in created.text
    assert channel["keys"][0]["masked"] == "sk-l...7890"

    # Stored encrypted at rest, never plaintext in SQLite.
    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT secret_ref FROM provider_keys WHERE channel_id = ?", (channel_id,)).fetchone()
    assert row["secret_ref"].startswith("orx1:")
    assert RAW_KEY not in row["secret_ref"]
    assert app_env["box"].decrypt(row["secret_ref"]) == RAW_KEY

    assert client.get("/api/providers").text.find(RAW_KEY) == -1

    updated = client.put(f"/api/providers/{channel_id}", json={
        "name": "Groq Main", "rotation_strategy": "random", "priority": 2, "weight": 7, "enabled": False,
    })
    assert updated.status_code == 200
    body = updated.json()["provider"]
    assert body["name"] == "Groq Main" and body["enabled"] is False
    assert body["rotation_strategy"] == "random" and body["weight"] == 7

    assert client.post("/api/providers", json={"provider_type": "nope", "base_url": "https://x.test"}).status_code == 400
    assert client.post("/api/providers", json={"provider_type": "custom", "base_url": ""}).status_code == 400
    assert client.put(f"/api/providers/{channel_id}", json={"rotation_strategy": "bad"}).status_code == 400
    assert client.put(f"/api/providers/{channel_id}", json={"base_url": "ftp://x"}).status_code == 400
    assert client.put("/api/providers/99999", json={"name": "x"}).status_code == 404

    assert client.post(f"/api/providers/{channel_id}/keys", json={"secret": "  "}).status_code == 400
    added = client.post(f"/api/providers/{channel_id}/keys", json={"label": "Backup", "secret": RAW_KEY_2})
    assert added.status_code == 201
    key = added.json()["key"]
    assert key["masked"] == "sk-l...ghij"
    assert RAW_KEY_2 not in added.text

    patched = client.patch(f"/api/providers/keys/{key['id']}", json={"label": "Backup 2", "enabled": False})
    assert patched.status_code == 200 and patched.json()["key"]["enabled"] is False
    assert client.patch("/api/providers/keys/99999", json={"label": "x"}).status_code == 404

    deleted_key = client.delete(f"/api/providers/keys/{key['id']}")
    assert deleted_key.status_code == 200 and deleted_key.json()["deleted"] is True
    assert client.delete(f"/api/providers/keys/{key['id']}").status_code == 404

    deleted = client.delete(f"/api/providers/{channel_id}")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.delete(f"/api/providers/{channel_id}").status_code == 404
    assert app_env["db"].list_provider_keys(channel_id) == []


def test_per_key_probe_and_test_all_auto_disable(app_env, monkeypatch) -> None:
    client = app_env["client"]
    channel = client.post("/api/providers", json={
        "name": "Cerebras", "provider_type": "cerebras",
        "base_url": "https://api.cerebras.ai/v1", "api_key": RAW_KEY,
    }).json()["provider"]
    channel_id = channel["id"]
    good_id = channel["keys"][0]["id"]
    bad = client.post(f"/api/providers/{channel_id}/keys", json={"label": "Dead", "secret": RAW_KEY_2}).json()["key"]

    async def fake_probe(ch, secret, **kwargs):  # noqa: ANN001
        if secret == RAW_KEY:
            return {"ok": True, "latency_ms": 42, "status_code": 200, "error": None, "models": ["m1"]}
        if secret == "rate-limited-secret":
            return {"ok": False, "latency_ms": 11, "status_code": 429, "error": "http_429", "models": []}
        return {"ok": False, "latency_ms": 15, "status_code": 401, "error": "http_401", "models": []}

    monkeypatch.setattr(provider_hub, "probe_key", fake_probe)

    single = client.post(f"/api/providers/keys/{good_id}/test")
    assert single.status_code == 200
    data = single.json()
    assert data["ok"] is True and data["latency_ms"] == 42 and data["status_code"] == 200
    assert data["key"]["health_status"] == "ok"
    assert data["key"]["last_latency_ms"] == 42
    assert data["key"]["requests_ok"] == 1
    assert RAW_KEY not in single.text
    assert client.post("/api/providers/keys/99999/test").status_code == 404

    tested = client.post(f"/api/providers/{channel_id}/test-all", json={"auto_disable_failed": True})
    assert tested.status_code == 200
    result = tested.json()
    assert result["tested"] == 2 and result["passed"] == 1 and result["failed"] == 1
    assert result["auto_disabled"] == 1
    keys = {item["id"]: item for item in result["provider"]["keys"]}
    assert keys[good_id]["enabled"] is True and keys[good_id]["health_status"] == "ok"
    assert keys[bad["id"]]["enabled"] is False and keys[bad["id"]]["health_status"] == "error"
    assert keys[bad["id"]]["last_error"] == "http_401"

    # Rate-limited outcomes set a cooldown window.
    rl_channel = client.post("/api/providers", json={
        "name": "OpenRouter", "provider_type": "openrouter",
        "base_url": "https://openrouter.ai/api/v1", "api_key": "rate-limited-secret",
        "cooldown_seconds": 90,
    }).json()["provider"]
    rl_key_id = rl_channel["keys"][0]["id"]
    rl = client.post(f"/api/providers/keys/{rl_key_id}/test").json()
    assert rl["ok"] is False and rl["key"]["health_status"] == "rate_limited"
    assert rl["key"]["cooldown_active"] is True and rl["key"]["requests_429"] == 1
    assert rl["key"]["cooldown_until"]

    # Audit log never carries the raw secret.
    audit_text = json.dumps(client.get("/api/audit").json())
    assert RAW_KEY not in audit_text and RAW_KEY_2 not in audit_text


def test_sync_models_and_router_settings(app_env, monkeypatch) -> None:
    client = app_env["client"]
    channel = client.post("/api/providers", json={
        "name": "FreeLLMAPI", "provider_type": "freellmapi",
        "base_url": "http://127.0.0.1:3001/v1",
    }).json()["provider"]

    async def fake_sync(ch, *, secret="", client=None):  # noqa: ANN001
        return {"ok": True, "status_code": 200, "models": ["a", "b", "c"], "count": 3, "error": None, "url": "u"}

    monkeypatch.setattr(provider_hub, "sync_channel_models", fake_sync)
    synced = client.post(f"/api/providers/{channel['id']}/sync-models")
    assert synced.status_code == 200
    assert synced.json()["models"] == ["a", "b", "c"] and synced.json()["count"] == 3
    assert client.post("/api/providers/99999/sync-models").status_code == 404

    updated = client.put("/api/providers/router", json={
        "base_url": "http://127.0.0.1:4000/v1",
        "default_rotation_strategy": "round_robin",
    })
    assert updated.status_code == 200
    router = updated.json()["router"]
    assert router["freellmapi_base_url"] == "http://127.0.0.1:4000/v1"
    assert router["default_rotation_strategy"] == "round_robin"
    stored = app_env["db"].get_settings()
    assert json.loads(stored["freellmapi_base_url"]) == "http://127.0.0.1:4000/v1"
    assert json.loads(stored["default_rotation_strategy"]) == "round_robin"
    reloaded = client.get("/api/providers").json()
    freellmapi = next(item for item in reloaded["providers"] if item["provider_type"] == "freellmapi")
    assert freellmapi["base_url"] == "http://127.0.0.1:4000/v1"
    assert freellmapi["rotation_strategy"] == "round_robin"
    assert client.put("/api/providers/router", json={"base_url": "nope"}).status_code == 400
    assert client.put("/api/providers/router", json={"default_rotation_strategy": "nope"}).status_code == 400
    assert client.put("/api/providers/router", json={}).status_code == 400


@pytest.mark.asyncio
async def test_ladder_key_rotation_retry_after_and_cooldown(tmp_path: Path) -> None:
    db = Database(tmp_path / "ladder.db")
    box = SecretBox(tmp_path / ".orx" / "secret.key")
    registry = load_roles(REPO_ROOT / "config" / "roles.yaml")
    channel = db.create_provider_channel(
        "Test LLM", "freellmapi", base_url="https://llm.test/v1",
        priority=1, rotation_strategy="round_robin", cooldown_seconds=30,
        model_mapping={"auto:coding-tested": "auto:coding-tested"},
    )
    first = db.create_provider_key(int(channel["id"]), "Key A", box.encrypt("key-aaaa"))
    second = db.create_provider_key(int(channel["id"]), "Key B", box.encrypt("key-bbbb"))
    calls: list[tuple[str, str]] = []
    chat_auths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "auto:coding-tested"}]}, request=request)
        calls.append((request.url.path, auth))
        chat_auths.append(auth)
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["model"] == "auto:coding-tested"
        if auth == "Bearer key-bbbb":
            return httpx.Response(
                429,
                headers={"Retry-After": "120"},
                json={"error": {"message": "rate limit"}},
                request=request,
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]}, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = FreeLLMAPITransport(db=db, client=client)
    router = CapabilityRouter(db, registry, transport=transport)
    entry = LadderEntry(tier="1-expert", harness="opencode", model="freellmapi/auto:coding-tested", provider="freellmapi")
    request = {"role": "cto", "messages": [{"role": "user", "content": "hi"}]}

    first_response = await transport.send(entry, request)
    assert first_response.status_code == 200
    second_response = await transport.send(entry, request)
    assert second_response.status_code == 429
    assert chat_auths == ["Bearer key-aaaa", "Bearer key-bbbb"]

    # Authoritative Retry-After from the 429 sets the key cooldown (not the 30s default).
    refreshed_second = db.get_provider_key(int(second["id"]))
    assert refreshed_second["health_status"] == "rate_limited"
    assert refreshed_second["requests_429"] == 1
    from forgecorp.core.db import parse_iso, utcnow

    remaining = (parse_iso(refreshed_second["cooldown_until"]) - utcnow()).total_seconds()
    assert 100 <= remaining <= 125

    # Round-robin skips the cooling key and reuses the healthy one.
    third_response = await transport.send(entry, request)
    assert third_response.status_code == 200
    assert chat_auths[-1] == "Bearer key-aaaa"
    assert db.get_provider_key(int(first["id"]))["requests_ok"] == 2

    # Router complete() routes through the same rotating pool.
    result = await router.complete("cto", [{"role": "user", "content": "hello"}])
    assert result.content == "pong"
    assert result.entry.provider == "freellmapi"
    assert db.get_provider_key(int(first["id"]))["requests_ok"] == 3

    # When every key is cooling, the transport returns 429 without a network call.
    db.record_key_outcome(int(first["id"]), ok=False, rate_limited=True, cooldown_until=utcnow() + __import__("datetime").timedelta(seconds=60))
    before = len(calls)
    exhausted = await transport.send(entry, request)
    assert exhausted.status_code == 429
    assert len(calls) == before
    await client.aclose()
