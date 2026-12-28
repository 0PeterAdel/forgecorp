"""Providers control plane: schema v4, catalog, vault, gateway, agents."""

from __future__ import annotations

import base64
import json
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from forgecorp.core.db import SCHEMA_VERSION, Database, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.routing import provider_catalog, provider_hub, unified_gateway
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


# ------------------------------------------------------------ schema migration
def test_schema_v2_to_v4_migration_preserves_data(tmp_path: Path) -> None:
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
    assert version == SCHEMA_VERSION
    assert {
        "provider_channels", "provider_keys", "mcp_servers", "mcp_role_permissions",
        "app_connectors", "orx_unified_keys", "agent_connections",
        "integration_catalog", "integration_connections",
    } <= tables


def test_schema_v3_to_v4_upgrades_provider_tables_in_place(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-v3.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE provider_channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            provider_type TEXT NOT NULL DEFAULT 'custom',
            base_url TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            priority INTEGER NOT NULL DEFAULT 100,
            weight INTEGER NOT NULL DEFAULT 1,
            rotation_strategy TEXT NOT NULL DEFAULT 'priority'
                CHECK (rotation_strategy IN ('round_robin', 'priority', 'random')),
            model_mapping_json TEXT NOT NULL DEFAULT '{}',
            cooldown_seconds INTEGER NOT NULL DEFAULT 60,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE provider_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL REFERENCES provider_channels(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            secret_ref TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            health_status TEXT NOT NULL DEFAULT 'unknown'
                CHECK (health_status IN ('unknown', 'ok', 'rate_limited', 'error')),
            last_latency_ms INTEGER, last_error TEXT, cooldown_until TEXT,
            requests_ok INTEGER NOT NULL DEFAULT 0, requests_429 INTEGER NOT NULL DEFAULT 0,
            requests_err INTEGER NOT NULL DEFAULT 0, last_used_at TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO provider_channels (name, provider_type, base_url, created_at, updated_at)
        VALUES ('FreeLLMAPI Gateway', 'freellmapi', 'http://127.0.0.1:3001/v1', '2026-01-01', '2026-01-01');
        INSERT INTO provider_keys (channel_id, label, secret_ref, health_status, created_at, updated_at)
        VALUES (1, 'Legacy key', 'orx1:legacy', 'ok', '2026-01-01', '2026-01-01');
        PRAGMA user_version=3;
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    channels = db.list_provider_channels()
    assert len(channels) == 1
    assert channels[0]["name"] == "Local Model Pool"
    assert channels[0]["provider_type"] == "freellmapi"
    keys = db.list_provider_keys(1)
    assert len(keys) == 1 and keys[0]["label"] == "Legacy key"
    assert keys[0]["provider_slug"] == "freellmapi"
    assert keys[0]["status"] == "healthy"
    assert keys[0]["priority"] == 100 and keys[0]["weight"] == 1
    # The CHECK constraint was expanded for the new rotation strategies.
    updated = db.update_provider_channel(1, rotation_strategy="weighted")
    assert updated is not None and updated["rotation_strategy"] == "weighted"
    with db.connect() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == SCHEMA_VERSION


# ---------------------------------------------------------------- legacy API
def test_list_providers_seeds_local_pool_without_raw_secrets(app_env) -> None:
    client = app_env["client"]
    response = client.get("/api/providers")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] >= 1
    local = next(item for item in payload["providers"] if item["provider_type"] == "freellmapi")
    assert local["name"] == "Local Model Pool"
    assert local["enabled"] is True
    assert payload["secret_storage"]["mode"] == "encrypted-local-keyfile"
    assert payload["secret_storage"]["plaintext_fallback"] is False
    assert payload["rotation_strategies"] == ["priority", "round_robin", "weighted", "least_latency"]
    assert "freellmapi" in payload["presets"]
    assert "sk-live" not in response.text


def test_legacy_provider_channel_crud_and_key_masking(app_env) -> None:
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
    assert channel["keys"][0]["masked"] == mask_secret(RAW_KEY)
    assert RAW_KEY not in created.text
    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT secret_ref FROM provider_keys WHERE channel_id = ?", (channel_id,)).fetchone()
    assert row["secret_ref"].startswith("orx1:")
    assert app_env["box"].decrypt(row["secret_ref"]) == RAW_KEY
    updated = client.put(f"/api/providers/{channel_id}", json={
        "name": "Groq Main", "rotation_strategy": "random", "priority": 2, "weight": 7, "enabled": False,
    })
    assert updated.status_code == 200
    assert updated.json()["provider"]["rotation_strategy"] == "random"
    assert client.post("/api/providers", json={"provider_type": "nope", "base_url": "https://x.test"}).status_code == 400
    assert client.post("/api/providers", json={"provider_type": "custom", "base_url": ""}).status_code == 400
    assert client.put(f"/api/providers/{channel_id}", json={"rotation_strategy": "bad"}).status_code == 400
    assert client.post(f"/api/providers/{channel_id}/keys", json={"secret": "  "}).status_code == 400
    added = client.post(f"/api/providers/{channel_id}/keys", json={"label": "Backup", "secret": RAW_KEY_2})
    assert added.status_code == 201 and RAW_KEY_2 not in added.text
    key = added.json()["key"]
    patched = client.patch(f"/api/providers/keys/{key['id']}", json={"label": "Backup 2", "enabled": False})
    assert patched.status_code == 200 and patched.json()["key"]["enabled"] is False
    assert client.delete(f"/api/providers/keys/{key['id']}").status_code == 200
    assert client.delete(f"/api/providers/{channel_id}").status_code == 200


# ------------------------------------------------------------- catalog overview
def test_catalog_overview_groups_models_and_search(app_env) -> None:
    client = app_env["client"]
    response = client.get("/api/providers/overview")
    assert response.status_code == 200
    payload = response.json()
    models_slugs = {item["slug"] for item in payload["models"]}
    search_slugs = {item["slug"] for item in payload["search"]}
    assert {"groq", "cerebras", "google-ai-studio", "openai", "anthropic", "deepseek", "xai",
            "kilo-gateway", "ovh-ai-endpoints", "opencode-zen", "ai-horde", "siliconflow",
            "custom-openai", "custom-anthropic"} <= models_slugs
    assert {"tavily", "exa", "firecrawl", "linkup", "parallel", "serpsearch", "keenable",
            "brave-search", "outcrawl", "tinyfish"} == search_slugs
    assert not (models_slugs & search_slugs)
    # No-key catalog entries still wait for a one-click enable.
    no_key = [item for item in payload["providers"] if item["auth_mode"] == "no_key"]
    assert {item["slug"] for item in no_key} >= {
        "kilo-gateway", "ovh-ai-endpoints", "ai-horde", "local-ollama",
        "parallel", "keenable",
    }
    assert payload["summary"]["unenabled_no_key_count"] == len(no_key)
    assert payload["summary"]["total_catalog_count"] == len(payload["providers"])
    assert payload["rotation_strategies"] == ["priority", "round_robin", "weighted", "least_latency"]
    assert payload["secret_storage"]["mode"] == "encrypted-local-keyfile"
    # Search providers are never routed for chat.
    assert all(item["category"] == "search" for item in payload["search"])
    assert all(item["category"] == "models" for item in payload["models"])
    assert "sk-live" not in response.text
    assert "orx_" not in response.text


def test_enable_no_key_providers(app_env) -> None:
    client = app_env["client"]
    enabled = client.post("/api/providers/enable-no-key")
    assert enabled.status_code == 200
    body = enabled.json()
    no_key_slugs = {
        entry["slug"] for entry in provider_catalog.PROVIDER_CATALOG if entry["auth_mode"] == "no_key"
    }
    assert no_key_slugs <= set(body["slugs"])
    overview = body["overview"]
    assert overview["summary"]["unenabled_no_key_count"] == 0
    entries = {item["slug"]: item for item in overview["providers"]}
    for slug in no_key_slugs:
        assert entries[slug]["enabled"] is True
        assert entries[slug]["configured"] is True


# --------------------------------------------------------- accounts / bulk keys
def test_add_single_and_bulk_keys_with_masking(app_env) -> None:
    client = app_env["client"]
    single = client.post("/api/providers/keys", json={
        "provider_slug": "groq", "secret": RAW_KEY, "label": "Primary",
    })
    assert single.status_code == 201, single.text
    assert RAW_KEY not in single.text
    assert single.json()["key"]["masked"] == mask_secret(RAW_KEY)
    assert single.json()["key"]["provider_slug"] == "groq"

    bulk = client.post("/api/providers/keys", json={
        "provider_slug": "groq",
        "keys": [RAW_KEY_2, "sk-live-thirdsecret-zzzz"],
        "label": "Team",
    })
    assert bulk.status_code == 201, bulk.text
    added = bulk.json()["added"]
    assert len(added) == 2
    assert added[0]["label"] == "Team 1" and added[1]["label"] == "Team 2"
    assert RAW_KEY_2 not in bulk.text

    overview = client.get("/api/providers/overview")
    groq = next(item for item in overview.json()["models"] if item["slug"] == "groq")
    assert groq["key_count"] == 3
    assert groq["configured"] is True and groq["enabled"] is True
    assert {account["label"] for account in groq["accounts"]} == {"Primary", "Team 1", "Team 2"}
    assert RAW_KEY not in overview.text and RAW_KEY_2 not in overview.text

    # Stored encrypted at rest.
    with app_env["db"].connect() as conn:
        refs = [row["secret_ref"] for row in conn.execute("SELECT secret_ref FROM provider_keys").fetchall()]
    assert all(ref.startswith("orx1:") for ref in refs)
    assert RAW_KEY not in json.dumps(refs)

    # Rotation strategy, provider toggle, and account fields update.
    patched = client.patch("/api/providers/groq", json={
        "rotation_strategy": "weighted", "enabled": False,
    })
    assert patched.status_code == 200
    assert patched.json()["provider"]["rotation_strategy"] == "weighted"
    assert patched.json()["provider"]["enabled"] is False
    assert client.patch("/api/providers/groq", json={"rotation_strategy": "bogus"}).status_code == 400
    assert client.patch("/api/providers/nope-provider", json={"enabled": True}).status_code == 404

    key_id = added[0]["id"]
    key_patch = client.patch(f"/api/providers/keys/{key_id}", json={
        "label": "Team Lead", "priority": 3, "weight": 5, "enabled": False,
    })
    assert key_patch.status_code == 200
    key_body = key_patch.json()["key"]
    assert key_body["label"] == "Team Lead" and key_body["priority"] == 3
    assert key_body["weight"] == 5 and key_body["enabled"] is False and key_body["status"] == "disabled"
    reenabled = client.patch(f"/api/providers/keys/{key_id}", json={"enabled": True})
    assert reenabled.json()["key"]["status"] == "untested"
    assert client.delete(f"/api/providers/keys/{key_id}").status_code == 200
    assert client.delete(f"/api/providers/keys/{key_id}").status_code == 404


# -------------------------------------------------------------------- imports
def test_import_bundle_dry_run_preview_and_commit(app_env) -> None:
    client = app_env["client"]
    bundle = "\n".join([
        "# ORX key bundle",
        f"GROQ_API_KEY={RAW_KEY}",
        f'export GEMINI_API_KEY="{RAW_KEY_2}"',
        "TAVILY_API_KEY=tvly-secret-987654",
        "UNKNOWN_THING=whatever",
    ])
    dry = client.post("/api/providers/keys/import", json={"content": bundle, "filename": "keys.env", "dry_run": True})
    assert dry.status_code == 200, dry.text
    preview = dry.json()
    assert preview["dry_run"] is True and preview["detected"] == 3
    assert preview["format"] == "env"
    slugs = {entry["provider_slug"] for entry in preview["entries"]}
    assert slugs == {"groq", "google-ai-studio", "tavily"}
    assert all(entry["masked"] for entry in preview["entries"])
    assert RAW_KEY not in dry.text and RAW_KEY_2 not in dry.text
    assert preview["skipped"][0]["name"] == "UNKNOWN_THING"

    commit = client.post("/api/providers/keys/import", json={"content": bundle, "filename": "keys.env", "dry_run": False})
    assert commit.status_code == 200, commit.text
    result = commit.json()
    assert result["imported"] == 3 and result["duplicates"] == 0
    assert RAW_KEY not in commit.text and RAW_KEY_2 not in commit.text

    # Importing again skips duplicates.
    again = client.post("/api/providers/keys/import", json={"content": bundle, "filename": "keys.env", "dry_run": False})
    assert again.json()["imported"] == 0 and again.json()["duplicates"] == 3

    overview = client.get("/api/providers/overview").json()
    by_slug = {item["slug"]: item for item in overview["providers"]}
    assert by_slug["groq"]["key_count"] == 1
    assert by_slug["google-ai-studio"]["key_count"] == 1
    assert by_slug["tavily"]["category"] == "search" and by_slug["tavily"]["key_count"] == 1

    # JSON bundle via base64.
    json_bundle = json.dumps({"providers": {"cerebras": [{"key": RAW_KEY, "label": "C1", "provider_slug": "cerebras"}]}})
    encoded = base64.b64encode(json_bundle.encode("utf-8")).decode("ascii")
    json_dry = client.post("/api/providers/keys/import", json={
        "content_base64": encoded, "filename": "bundle.json", "dry_run": True,
    })
    assert json_dry.status_code == 200
    assert json_dry.json()["detected"] == 1
    assert json_dry.json()["entries"][0]["provider_slug"] == "cerebras"
    assert RAW_KEY not in json_dry.text


# ------------------------------------------------------------ custom endpoints
def test_custom_byok_endpoint_crud_and_models(app_env) -> None:
    client = app_env["client"]
    created = client.post("/api/providers/custom", json={
        "name": "Local vLLM",
        "base_url": "http://127.0.0.1:8000/v1",
        "protocol": "openai",
        "api_key": RAW_KEY,
        "models": "qwen2.5-coder-32b, llama-3.3-70b",
        "label": "vLLM primary",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert RAW_KEY not in created.text
    provider = body["provider"]
    slug = provider["slug"]
    assert provider["is_custom"] is True
    assert provider["name"] == "Local vLLM"
    assert provider["configured"] is True
    assert provider["accounts"][0]["custom_models"] == ["qwen2.5-coder-32b", "llama-3.3-70b"]
    assert provider["accounts"][0]["masked"] == mask_secret(RAW_KEY)
    assert body["endpoint"]["protocol"] == "openai"

    # Local no-key endpoint (Ollama-style) is allowed without an API key.
    local = client.post("/api/providers/custom", json={
        "name": "Local LM Studio", "base_url": "http://127.0.0.1:1234/v1",
        "protocol": "openai", "models": ["local-model"],
    })
    assert local.status_code == 201, local.text
    assert local.json()["provider"]["accounts"][0]["masked"] == ""

    anthropic_ep = client.post("/api/providers/custom", json={
        "name": "Anthropic Proxy", "base_url": "https://proxy.test/v1",
        "protocol": "anthropic", "api_key": RAW_KEY_2, "models": "claude-proxy",
    })
    assert anthropic_ep.status_code == 201
    assert anthropic_ep.json()["endpoint"]["protocol"] == "anthropic"

    assert client.post("/api/providers/custom", json={
        "name": "Bad", "base_url": "ftp://nope", "protocol": "openai",
    }).status_code == 400
    assert client.post("/api/providers/custom", json={
        "name": "Bad", "base_url": "https://ok.test", "protocol": "search",
    }).status_code == 400

    models = client.get("/v1/models")
    assert models.status_code == 200
    ids = {item["id"] for item in models.json()["data"]}
    assert {"qwen2.5-coder-32b", "llama-3.3-70b", "local-model", "claude-proxy"} <= ids
    assert all(item["object"] == "model" for item in models.json()["data"])

    # Toggle + delete custom endpoint accounts through the shared provider routes.
    assert client.patch(f"/api/providers/{slug}", json={"rotation_strategy": "least_latency"}).status_code == 200
    account_id = provider["accounts"][0]["id"]
    assert client.delete(f"/api/providers/keys/{account_id}").status_code == 200


# ------------------------------------------------------------ probes & quotas
def test_check_all_probe_quota_signals_and_clear_cooldown(app_env, monkeypatch) -> None:
    client = app_env["client"]
    groq_key = client.post("/api/providers/keys", json={
        "provider_slug": "groq", "secret": RAW_KEY, "label": "Good",
    }).json()["key"]
    bad_key = client.post("/api/providers/keys", json={
        "provider_slug": "groq", "secret": RAW_KEY_2, "label": "Rate limited",
    }).json()["key"]

    async def fake_probe(channel, secret, **kwargs):  # noqa: ANN001
        if secret == RAW_KEY:
            return {
                "ok": True, "latency_ms": 37, "status_code": 200, "error": None,
                "models": ["llama-3.3-70b-versatile"],
            }
        return {
            "ok": False, "latency_ms": 12, "status_code": 429, "error": "http_429",
            "retry_after": 120, "models": [],
        }

    monkeypatch.setattr(provider_hub, "probe_key", fake_probe)

    single = client.post(f"/api/providers/keys/{groq_key['id']}/test")
    assert single.status_code == 200
    assert single.json()["ok"] is True and single.json()["key"]["status"] == "healthy"
    assert single.json()["key"]["last_latency_ms"] == 37
    assert single.json()["key"]["custom_models"] == ["llama-3.3-70b-versatile"]
    assert RAW_KEY not in single.text

    checked = client.post("/api/providers/check-all", json={"auto_disable_failed": False})
    assert checked.status_code == 200, checked.text
    result = checked.json()
    assert result["tested"] >= 2
    row = next(item for item in result["results"] if item["key_id"] == bad_key["id"])
    assert row["ok"] is False and row["status_code"] == 429
    assert RAW_KEY not in checked.text and RAW_KEY_2 not in checked.text

    signals = client.get("/api/providers/quota-signals")
    assert signals.status_code == 200
    signal = next(item for item in signals.json()["signals"] if item["key_id"] == bad_key["id"])
    assert signal["status"] == "cooling"
    assert signal["cooldown_active"] is True
    assert 100 <= signal["cooldown_seconds_remaining"] <= 125
    assert signal["requests_429"] >= 1
    good_signal = next(item for item in signals.json()["signals"] if item["key_id"] == groq_key["id"])
    assert good_signal["status"] == "healthy" and good_signal["requests_ok"] >= 2
    assert signals.json()["summary"]["active_cooldowns"] >= 1

    cleared = client.post(f"/api/providers/keys/{bad_key['id']}/clear-cooldown")
    assert cleared.status_code == 200
    assert cleared.json()["key"]["cooldown_active"] is False
    assert cleared.json()["key"]["status"] == "healthy"
    assert client.post("/api/providers/keys/999999/clear-cooldown").status_code == 404

    settings = client.patch("/api/providers/quotas/settings", json={"auto_disable_dead": True})
    assert settings.status_code == 200 and settings.json()["auto_disable_dead"] is True
    assert client.get("/api/providers/quota-signals").json()["auto_disable_dead"] is True


# ------------------------------------------------- unified key & anthropic cfg
def test_unified_key_reveal_regenerate_and_auth(app_env) -> None:
    client = app_env["client"]
    info = client.get("/api/providers/unified-key")
    assert info.status_code == 200
    body = info.json()
    assert body["masked"].startswith("orx_") and "..." in body["masked"]
    assert body["openai_base_url"].endswith("/v1")
    assert body["anthropic_base_url"].endswith("/anthropic")
    assert body["require_auth_localhost"] is False
    assert "anthropic_aliases" in body

    revealed = client.post("/api/providers/unified-key/reveal")
    assert revealed.status_code == 200
    raw_key = revealed.json()["key"]
    assert raw_key.startswith("orx_") and len(raw_key) > 20
    assert raw_key not in info.text
    # The raw key is encrypted at rest and never leaks in overview/export.
    assert raw_key not in client.get("/api/providers/overview").text
    export = client.get("/api/providers/export")
    assert export.status_code == 200
    assert raw_key not in export.text
    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT encrypted_key FROM orx_unified_keys WHERE id = 1").fetchone()
    assert row["encrypted_key"].startswith("orx1:")
    assert raw_key not in row["encrypted_key"]

    # Require auth even on localhost; missing/wrong key -> 401, correct -> 200.
    assert client.patch("/api/providers/unified-key", json={"require_auth_localhost": True}).status_code == 200
    assert client.get("/v1/models").status_code == 401
    assert client.get("/v1/models", headers={"Authorization": "Bearer orx_wrong"}).status_code == 401
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_key}"}).status_code == 200

    # Anthropic alias config persists and is returned.
    alias = client.patch("/api/providers/anthropic-config", json={
        "aliases": {"claude-opus": "groq/llama-3.3-70b", "claude-sonnet": "cerebras/qwen-3", "claude-haiku": "groq/llama-3.1-8b"},
    })
    assert alias.status_code == 200
    assert alias.json()["anthropic_aliases"]["claude-opus"] == "groq/llama-3.3-70b"
    assert client.patch("/api/providers/anthropic-config", json={"require_auth_localhost": False}).json()["require_auth_localhost"] is False

    # Regenerate rotates the key and invalidates the old one.
    regenerated = client.post("/api/providers/unified-key/regenerate")
    assert regenerated.status_code == 200
    new_key = regenerated.json()["key"]
    assert new_key.startswith("orx_") and new_key != raw_key
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {raw_key}"}).status_code == 401
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {new_key}"}).status_code == 200


# ------------------------------------------------------------ unified gateway
def test_unified_gateway_chat_failover_and_agent_tracking(app_env, monkeypatch) -> None:
    client = app_env["client"]
    revealed = client.post("/api/providers/unified-key/reveal").json()["key"]
    auth = {"Authorization": f"Bearer {revealed}"}

    created = client.post("/api/providers/custom", json={
        "name": "Mock OpenAI", "base_url": "https://mock.test/v1", "protocol": "openai",
        "api_key": RAW_KEY, "models": "mock-model", "label": "Primary",
    })
    assert created.status_code == 201
    slug = created.json()["provider"]["slug"]
    second = client.post("/api/providers/keys", json={
        "provider_slug": f"custom:{slug}", "secret": RAW_KEY_2, "label": "Backup",
    })
    assert second.status_code == 201, second.text

    calls: list[dict] = []

    async def fake_send(url, headers, payload, timeout=60.0):  # noqa: ANN001
        calls.append({"url": url, "headers": headers, "payload": payload})
        if headers.get("Authorization") == f"Bearer {RAW_KEY}":
            return 429, {"retry-after": "90", "x-ratelimit-remaining-requests": "0"}, {
                "error": {"message": "rate limit"}
            }
        return 200, {"x-ratelimit-remaining-requests": "42", "x-ratelimit-remaining-tokens": "9000"}, {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": payload["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        }

    monkeypatch.setattr(unified_gateway, "send_upstream", fake_send)

    response = client.post(
        "/v1/chat/completions",
        headers={**auth, "User-Agent": "claude-cli/1.2.3"},
        json={"model": f"{slug}/mock-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "pong"
    assert len(calls) == 2
    assert calls[0]["url"] == "https://mock.test/v1/chat/completions"
    assert calls[0]["payload"]["model"] == "mock-model"
    assert calls[0]["headers"]["Authorization"] == f"Bearer {RAW_KEY}"
    assert calls[1]["headers"]["Authorization"] == f"Bearer {RAW_KEY_2}"

    # First account is cooling with authoritative Retry-After and captured quota headers.
    accounts = {item["label"]: item for item in created.json()["provider"]["accounts"]}
    primary = app_env["db"].get_provider_key(accounts["Primary"]["id"])
    assert primary["status"] == "cooling"
    assert 80 <= (parse_iso(primary["cooldown_until"]) - utcnow()).total_seconds() <= 95
    backup = app_env["db"].get_provider_key(second.json()["key"]["id"])
    assert backup["quota_remaining_requests"] == 42
    assert backup["quota_remaining_tokens"] == 9000

    # Agent header detection drives live "Seen recently" badges.
    agents = client.get("/api/providers/agents").json()
    assert agents["count"] == 23
    names = [agent["name"] for agent in agents["agents"]]
    assert names[0] == "Claude Code" and names[-1] == "Generic OpenAI client"
    assert len(set(names)) == 23
    claude = next(agent for agent in agents["agents"] if agent["slug"] == "claude-code")
    assert claude["seen_recently"] is True
    assert claude["request_count"] >= 1
    assert claude["last_model"] == f"{slug}/mock-model"
    generic = next(agent for agent in agents["agents"] if agent["slug"] == "generic-openai")
    assert generic["seen_recently"] is False
    assert agents["key_revealed"] is False
    assert "api_key" in claude and claude["api_key"] == client.get("/api/providers/unified-key").json()["masked"]
    assert "setup_command" in claude and "BASE_URL" in claude["manual_config"]
    assert claude["manual_fields"]["BASE_URL"].endswith("/v1")

    revealed_agents = client.get("/api/providers/agents?reveal=true").json()
    claude_raw = next(agent for agent in revealed_agents["agents"] if agent["slug"] == "claude-code")
    assert claude_raw["api_key"] == revealed
    assert revealed in claude_raw["setup_command"]

    # Bad auth for /v1/chat/completions.
    assert client.post(
        "/v1/chat/completions", headers={"Authorization": "Bearer nope"},
        json={"model": "x", "messages": []},
    ).status_code == 401


def test_unified_gateway_anthropic_bridge_and_aliases(app_env, monkeypatch) -> None:
    client = app_env["client"]
    revealed = client.post("/api/providers/unified-key/reveal").json()["key"]

    openai_ep = client.post("/api/providers/custom", json={
        "name": "Mock AI", "base_url": "https://mockai.test/v1", "protocol": "openai",
        "api_key": RAW_KEY, "models": "mock-model",
    }).json()["provider"]
    anthro_ep = client.post("/api/providers/custom", json={
        "name": "Anthro", "base_url": "https://anthro.test/v1", "protocol": "anthropic",
        "api_key": RAW_KEY_2, "models": "claude-proxy",
    }).json()["provider"]
    openai_slug = openai_ep["slug"]
    anthro_slug = anthro_ep["slug"]
    client.patch("/api/providers/anthropic-config", json={
        "aliases": {
            "claude-sonnet": f"{openai_slug}/mock-model",
            "claude-haiku": f"{anthro_slug}/claude-proxy",
        },
    })

    calls: list[dict] = []

    async def fake_send(url, headers, payload, timeout=60.0):  # noqa: ANN001
        calls.append({"url": url, "headers": headers, "payload": payload})
        if url.endswith("/messages"):
            assert headers["x-api-key"] == RAW_KEY_2
            assert headers["anthropic-version"]
            return 200, {}, {
                "id": "msg_1", "type": "message", "role": "assistant", "model": payload["model"],
                "content": [{"type": "text", "text": "anthropic hello"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 5, "output_tokens": 2},
            }
        assert headers["Authorization"] == f"Bearer {RAW_KEY}"
        return 200, {"x-ratelimit-remaining-requests": "10"}, {
            "id": "chatcmpl-2", "object": "chat.completion", "model": payload["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "openai hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1},
        }

    monkeypatch.setattr(unified_gateway, "send_upstream", fake_send)

    # Anthropic-formatted request with claude-sonnet alias routed to OpenAI provider.
    msg = client.post(
        "/v1/messages",
        headers={"x-api-key": revealed, "anthropic-version": "2023-06-01", "User-Agent": "claude-cli/1.0"},
        json={
            "model": "claude-sonnet-4-5",
            "max_tokens": 64,
            "system": "Be brief",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert msg.status_code == 200, msg.text
    body = msg.json()
    assert body["type"] == "message" and body["role"] == "assistant"
    assert body["content"][0]["text"] == "openai hello"
    assert body["usage"] == {"input_tokens": 4, "output_tokens": 1}
    first = calls[-1]
    assert first["url"].endswith("/chat/completions")
    assert first["payload"]["model"] == "mock-model"
    assert first["payload"]["messages"][0] == {"role": "system", "content": "Be brief"}
    assert first["payload"]["messages"][1] == {"role": "user", "content": "hello"}

    # Anthropic bridge path works and targets the direct anthropic BYOK endpoint via claude-haiku alias.
    anthro = client.post(
        "/anthropic/v1/messages",
        headers={"x-api-key": revealed, "User-Agent": "claude-cli/1.0"},
        json={
            "model": "claude-haiku-4-5",
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert anthro.status_code == 200, anthro.text
    assert anthro.json()["content"][0]["text"] == "anthropic hello"
    assert calls[-1]["url"] == "https://anthro.test/v1/messages"
    assert calls[-1]["headers"]["x-api-key"] == RAW_KEY_2
    assert calls[-1]["payload"]["messages"] == [{"role": "user", "content": "hi"}]

    # OpenAI-formatted request routed to an Anthropic endpoint translates both ways.
    chat = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {revealed}", "User-Agent": "cursor/1.0"},
        json={
            "model": f"{anthro_slug}/claude-proxy",
            "messages": [
                {"role": "system", "content": "Sys"},
                {"role": "user", "content": "yo"},
            ],
        },
    )
    assert chat.status_code == 200, chat.text
    chat_body = chat.json()
    assert chat_body["object"] == "chat.completion"
    assert chat_body["choices"][0]["message"]["content"] == "anthropic hello"
    assert calls[-1]["url"] == "https://anthro.test/v1/messages"
    assert calls[-1]["payload"]["system"] == "Sys"

    # Bad anthropic key rejected.
    assert client.post(
        "/v1/messages", headers={"x-api-key": "bad"}, json={"model": "claude-haiku", "messages": []},
    ).status_code == 401

    # Cursor detected from its User-Agent.
    agents = client.get("/api/providers/agents").json()["agents"]
    cursor = next(agent for agent in agents if agent["slug"] == "cursor")
    assert cursor["seen_recently"] is True and cursor["request_count"] >= 1


# --------------------------------------------------------- export / sanitizing
def test_export_is_sanitized(app_env) -> None:
    client = app_env["client"]
    client.post("/api/providers/keys", json={"provider_slug": "groq", "secret": RAW_KEY, "label": "Main"})
    client.post("/api/providers/keys", json={"provider_slug": "tavily", "secret": RAW_KEY_2, "label": "Search"})
    client.post("/api/providers/custom", json={
        "name": "Private Endpoint", "base_url": "https://private.test/v1",
        "protocol": "openai", "api_key": "sk-custom-secret-123456789", "models": "priv-model",
    })
    revealed = client.post("/api/providers/unified-key/reveal").json()["key"]

    export = client.get("/api/providers/export")
    assert export.status_code == 200
    payload = export.json()
    assert payload["format"] == "orx-provider-export"
    slugs = {item["slug"] for item in payload["providers"]}
    assert {"groq", "tavily", "private-endpoint"} <= slugs
    groq = next(item for item in payload["providers"] if item["slug"] == "groq")
    assert groq["accounts"][0]["label"] == "Main"
    assert groq["accounts"][0]["masked"] == mask_secret(RAW_KEY)
    assert "secret_ref" not in json.dumps(groq)
    text = export.text
    for secret in (RAW_KEY, RAW_KEY_2, "sk-custom-secret-123456789", revealed):
        assert secret not in text
    # Overview likewise never leaks any raw secret.
    overview_text = client.get("/api/providers/overview").text
    for secret in (RAW_KEY, RAW_KEY_2, "sk-custom-secret-123456789", revealed):
        assert secret not in overview_text


# ------------------------------------------------------- ladder rotation logic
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
                headers={"Retry-After": "120", "x-ratelimit-remaining-requests": "0"},
                json={"error": {"message": "rate limit"}},
                request=request,
            )
        return httpx.Response(
            200,
            headers={"x-ratelimit-remaining-requests": "77", "x-ratelimit-remaining-tokens": "5000"},
            json={"choices": [{"message": {"content": "pong"}}]},
            request=request,
        )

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

    refreshed_first = db.get_provider_key(int(first["id"]))
    assert refreshed_first["quota_remaining_requests"] == 77
    assert refreshed_first["quota_remaining_tokens"] == 5000
    assert refreshed_first["status"] == "healthy"

    refreshed_second = db.get_provider_key(int(second["id"]))
    assert refreshed_second["status"] == "cooling"
    assert refreshed_second["requests_429"] == 1
    remaining = (parse_iso(refreshed_second["cooldown_until"]) - utcnow()).total_seconds()
    assert 100 <= remaining <= 125

    third_response = await transport.send(entry, request)
    assert third_response.status_code == 200
    assert chat_auths[-1] == "Bearer key-aaaa"
    assert db.get_provider_key(int(first["id"]))["requests_ok"] == 2

    result = await router.complete("cto", [{"role": "user", "content": "hello"}])
    assert result.content == "pong" and result.entry.provider == "freellmapi"
    assert db.get_provider_key(int(first["id"]))["requests_ok"] == 3

    db.record_key_outcome(
        int(first["id"]), ok=False, rate_limited=True,
        cooldown_until=utcnow() + timedelta(seconds=60),
    )
    before = len(calls)
    exhausted = await transport.send(entry, request)
    assert exhausted.status_code == 429 and len(calls) == before
    await client.aclose()


@pytest.mark.asyncio
async def test_rotation_strategies_priority_weighted_least_latency(tmp_path: Path) -> None:
    db = Database(tmp_path / "rotation.db")
    box = SecretBox(tmp_path / ".orx" / "secret.key")
    channel = db.create_provider_channel("Pool", "groq", base_url="https://groq.test/v1", rotation_strategy="priority")
    a = db.create_provider_key(int(channel["id"]), "A", box.encrypt("a"), priority=10, weight=1)
    b = db.create_provider_key(int(channel["id"]), "B", box.encrypt("b"), priority=1, weight=5)
    transport = FreeLLMAPITransport(db=db)

    ordered = unified_gateway.ordered_accounts(db, channel)
    assert [row["id"] for row in ordered] == [b["id"], a["id"]]

    weighted = unified_gateway.ordered_accounts(db, {**channel, "rotation_strategy": "weighted"})
    assert weighted[0]["weight"] == 5

    db.update_provider_key(int(a["id"]), last_latency_ms=12)
    db.update_provider_key(int(b["id"]), last_latency_ms=180)
    least = unified_gateway.ordered_accounts(db, {**channel, "rotation_strategy": "least_latency"})
    assert least[0]["id"] == a["id"]
    # ladder's own selector honors least_latency too.
    chosen, _, _ = transport._select_key({**channel, "rotation_strategy": "least_latency"})
    assert chosen is not None and chosen["id"] == a["id"]


# ------------------------------------------------------------ legacy router test
def test_sync_models_and_router_settings(app_env, monkeypatch) -> None:
    client = app_env["client"]
    channel = client.post("/api/providers", json={
        "name": "Local Pool 2", "provider_type": "freellmapi",
        "base_url": "http://127.0.0.1:3001/v1",
    }).json()["provider"]

    async def fake_sync(ch, *, secret="", client=None):  # noqa: ANN001
        return {"ok": True, "status_code": 200, "models": ["a", "b", "c"], "count": 3, "error": None, "url": "u"}

    monkeypatch.setattr(provider_hub, "sync_channel_models", fake_sync)
    synced = client.post(f"/api/providers/{channel['id']}/sync-models")
    assert synced.status_code == 200
    assert synced.json()["models"] == ["a", "b", "c"]
    assert client.post("/api/providers/99999/sync-models").status_code == 404

    updated = client.put("/api/providers/router", json={
        "base_url": "http://127.0.0.1:4000/v1",
        "default_rotation_strategy": "round_robin",
    })
    assert updated.status_code == 200
    assert updated.json()["router"]["freellmapi_base_url"] == "http://127.0.0.1:4000/v1"
    assert updated.json()["router"]["default_rotation_strategy"] == "round_robin"
    assert client.put("/api/providers/router", json={"base_url": "nope"}).status_code == 400
    assert client.put("/api/providers/router", json={"default_rotation_strategy": "nope"}).status_code == 400
    assert client.put("/api/providers/router", json={}).status_code == 400
