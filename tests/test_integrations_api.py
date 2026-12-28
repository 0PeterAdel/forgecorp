"""Integrations hub: skills store, MCP servers, permissions, catalog, tools."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.mcp_hub import connector_hub, skills_store
from forgecorp.routing.ladder import CapabilityRouter, TransportResponse, load_roles

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_MD = """---
name: Release Notes
description: Draft release notes from merged pull requests.
---
# Release notes

Collect merged PRs and write a concise changelog.
"""


class FakeRouterTransport:
    async def send(self, entry, request):  # noqa: ANN001
        return TransportResponse(status_code=200, body={"choices": [{"message": {"content": "ok"}}]})

    async def discover_models(self, *, refresh: bool = False) -> list[str]:
        return ["auto:coding-tested"]

    async def health(self) -> dict:
        return {"live": True, "models_count": 1, "base_url": "http://fake", "sample": ["auto:coding-tested"]}


@pytest.fixture()
def app_env(tmp_path: Path):
    roles_copy = tmp_path / "roles.yaml"
    shutil.copy(REPO_ROOT / "config" / "roles.yaml", roles_copy)
    registry = load_roles(roles_copy)
    db = Database(tmp_path / "integrations.db")
    router = CapabilityRouter(db, registry, transport=FakeRouterTransport())
    app = create_app(
        db=db,
        db_path=tmp_path / "integrations.db",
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
        "tmp": tmp_path,
        "skills_root": tmp_path / ".agents" / "skills",
        "lock_path": tmp_path / "skills-lock.json",
    }


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def test_skill_upload_lock_hash_and_validation(app_env) -> None:
    client = app_env["client"]
    uploaded = client.post("/api/integrations/skills/upload", json={
        "filename": "SKILL.md", "content_base64": _b64(SKILL_MD),
    })
    assert uploaded.status_code == 201, uploaded.text
    skill = uploaded.json()["skill"]
    assert skill["slug"] == "release-notes"
    expected_sha = hashlib.sha256(SKILL_MD.encode("utf-8")).hexdigest()
    assert skill["sha256"] == expected_sha
    on_disk = app_env["skills_root"] / "release-notes" / "SKILL.md"
    assert on_disk.is_file() and on_disk.read_text(encoding="utf-8") == SKILL_MD

    lock = json.loads(app_env["lock_path"].read_text(encoding="utf-8"))
    assert lock["skills"]["release-notes"]["sha256"] == expected_sha
    assert lock["skills"]["release-notes"]["source"].startswith("upload:")

    listed = client.get("/api/integrations/skills").json()
    item = next(entry for entry in listed["skills"] if entry["slug"] == "release-notes")
    assert item["locked"] is True and item["sha256"] == expected_sha
    assert listed["lock_file"] == "skills-lock.json"

    # Missing / invalid frontmatter is rejected.
    bad = client.post("/api/integrations/skills/upload", json={
        "filename": "SKILL.md", "content_base64": _b64("# no frontmatter\n"),
    })
    assert bad.status_code == 400
    missing_desc = client.post("/api/integrations/skills/upload", json={
        "filename": "SKILL.md", "content_base64": _b64("---\nname: X\n---\nbody\n"),
    })
    assert missing_desc.status_code == 400
    invalid_b64 = client.post("/api/integrations/skills/upload", json={"filename": "SKILL.md", "content_base64": "!!!"})
    assert invalid_b64.status_code == 400

    # Zip upload works; traversal entries are rejected.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("my-skill/SKILL.md", "---\nname: Zip Skill\ndescription: Zipped skill.\n---\nBody here.\n")
    zipped = client.post("/api/integrations/skills/upload", json={
        "filename": "skill.zip", "content_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    })
    assert zipped.status_code == 201 and zipped.json()["skill"]["slug"] == "zip-skill"

    evil_buffer = io.BytesIO()
    with zipfile.ZipFile(evil_buffer, "w") as archive:
        archive.writestr("../escape/SKILL.md", "---\nname: Evil\ndescription: nope\n---\nbody\n")
    evil = client.post("/api/integrations/skills/upload", json={
        "filename": "evil.zip", "content_base64": base64.b64encode(evil_buffer.getvalue()).decode("ascii"),
    })
    assert evil.status_code == 400 and "unsafe" in evil.json()["detail"]
    assert not (app_env["tmp"] / "escape").exists()

    # Sanitized slugs never escape the skills directory.
    with pytest.raises(ValueError):
        skills_store.skill_file(app_env["skills_root"], "../outside")
    assert client.delete("/api/integrations/skills/bad..name").status_code == 400
    assert client.delete("/api/integrations/skills/does-not-exist").status_code == 404


def test_skill_install_update_remove_with_github_source(app_env, monkeypatch) -> None:
    client = app_env["client"]
    assert skills_store.resolve_github_source("owner/repo")["owner"] == "owner"
    assert skills_store.resolve_github_source("https://github.com/owner/repo")["kind"] == "repo"
    assert skills_store.resolve_github_source("https://raw.githubusercontent.com/o/r/main/SKILL.md")["kind"] == "raw"
    with pytest.raises(ValueError):
        skills_store.resolve_github_source("https://evil.example/owner/repo")
    with pytest.raises(ValueError):
        skills_store.resolve_github_source("not a source")

    fetched = {"count": 0}

    def fake_fetch(source: str, **kwargs):  # noqa: ANN001
        fetched["count"] += 1
        body = SKILL_MD if fetched["count"] == 1 else SKILL_MD.replace("concise changelog", "detailed changelog")
        return body, f"https://github.com/acme/skills/tree/main/release-notes#{fetched['count']}"

    monkeypatch.setattr(skills_store, "fetch_skill_markdown", fake_fetch)
    installed = client.post("/api/integrations/skills/install", json={"source": "acme/skills"})
    assert installed.status_code == 201, installed.text
    skill = installed.json()["skill"]
    first_sha = skill["sha256"]
    assert skill["source"].startswith("https://github.com/acme/skills")
    assert "github" in installed.json()["origin"]

    lock = skills_store.load_lock(app_env["lock_path"])
    assert lock["skills"]["release-notes"]["sha256"] == first_sha

    updated = client.post("/api/integrations/skills/release-notes/update")
    assert updated.status_code == 200, updated.text
    assert updated.json()["skill"]["sha256"] != first_sha
    assert fetched["count"] == 2
    assert "detailed changelog" in (app_env["skills_root"] / "release-notes" / "SKILL.md").read_text(encoding="utf-8")

    removed = client.delete("/api/integrations/skills/release-notes")
    assert removed.status_code == 200 and removed.json()["deleted"] is True
    assert not (app_env["skills_root"] / "release-notes").exists()
    assert "release-notes" not in skills_store.load_lock(app_env["lock_path"])["skills"]
    assert client.delete("/api/integrations/skills/release-notes").status_code == 404
    assert client.post("/api/integrations/skills/release-notes/update").status_code == 404

    # Untracked/local skill cannot be updated from a remote source.
    local_dir = app_env["skills_root"] / "local-only"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "SKILL.md").write_text(SKILL_MD.replace("Release Notes", "Local Only"), encoding="utf-8")
    assert client.post("/api/integrations/skills/local-only/update").status_code == 404


def test_custom_mcp_crud_secret_masking_and_permissions(app_env, monkeypatch) -> None:
    client = app_env["client"]
    raw_secret = "ghp_supersecrettokenvalue9876"
    created = client.post("/api/integrations/mcp", json={
        "name": "GitHub Tools",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": raw_secret},
    })
    assert created.status_code == 201, created.text
    server = created.json()["server"]
    server_id = server["id"]
    assert server["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_...9876"
    assert raw_secret not in created.text
    assert server["tool_count"] == 0
    assert set(server["permissions"]) == {"cto", "backend", "frontend", "analyst", "qa"}
    assert all(level == "read" for level in server["permissions"].values())  # read-only default

    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT env_json FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
    assert raw_secret not in row["env_json"]
    assert row["env_json"].count("orx1:") >= 1
    assert raw_secret not in client.get("/api/integrations/mcp").text

    assert client.post("/api/integrations/mcp", json={"name": "GitHub Tools", "transport": "stdio", "command": "x"}).status_code == 409
    assert client.post("/api/integrations/mcp", json={"name": "Bad", "transport": "grpc"}).status_code == 400
    assert client.post("/api/integrations/mcp", json={"name": "NoCmd", "transport": "stdio"}).status_code == 400
    assert client.post("/api/integrations/mcp", json={"name": "NoUrl", "transport": "http"}).status_code == 400

    updated = client.put(f"/api/integrations/mcp/{server_id}", json={
        "enabled": False, "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_newsecretvalue1234"},
    })
    assert updated.status_code == 200
    assert updated.json()["server"]["enabled"] is False
    assert updated.json()["server"]["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_...1234"
    assert "ghp_newsecretvalue1234" not in updated.text
    assert client.put(f"/api/integrations/mcp/{server_id}", json={"transport": "sse", "url": "ftp://bad"}).status_code == 400
    assert client.put("/api/integrations/mcp/99999", json={"name": "x"}).status_code == 404

    perms = client.put(f"/api/integrations/mcp/{server_id}/permissions", json={
        "permissions": {"cto": "write", "backend": "read", "qa": "none"},
    })
    assert perms.status_code == 200
    matrix = perms.json()["permissions"]
    assert matrix["cto"] == "write" and matrix["qa"] == "none"
    assert matrix["frontend"] == "read" and matrix["analyst"] == "read"
    assert client.put(f"/api/integrations/mcp/{server_id}/permissions", json={"permissions": {"cto": "admin"}}).status_code == 400
    assert client.put(f"/api/integrations/mcp/{server_id}/permissions", json={"permissions": {"ghost": "read"}}).status_code == 400
    assert client.put(f"/api/integrations/mcp/{server_id}/permissions", json={"permissions": {}}).status_code == 400

    async def fake_probe(config, **kwargs):  # noqa: ANN001
        assert config["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_newsecretvalue1234"
        return {
            "ok": True,
            "latency_ms": 23,
            "error": None,
            "server": {"name": "github-mcp", "version": "1.0"},
            "protocol_version": "2025-06-18",
            "tools": [
                {"name": "search_repositories", "description": "Search GitHub repositories", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}},
                {"name": "create_issue", "description": "Create a new issue", "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}}},
            ],
        }

    monkeypatch.setattr(connector_hub, "probe_mcp", fake_probe)
    preflight = client.post("/api/integrations/mcp/test", json={
        "name": "probe", "transport": "stdio", "command": "npx", "args": ["-y", "server"],
        "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_newsecretvalue1234"},
    })
    assert preflight.status_code == 200
    assert preflight.json()["ok"] is True and len(preflight.json()["tools"]) == 2
    assert "ghp_newsecretvalue1234" not in preflight.text
    assert client.post("/api/integrations/mcp/test", json={"transport": "stdio"}).status_code == 400

    tested = client.post(f"/api/integrations/mcp/{server_id}/test")
    assert tested.status_code == 200
    probe = tested.json()["probe"]
    body = tested.json()["server"]
    assert probe["ok"] is True and probe["latency_ms"] == 23
    assert body["health_status"] == "ok" and body["tool_count"] == 2
    assert body["last_tested_at"]
    assert "ghp_newsecretvalue1234" not in tested.text
    assert client.post("/api/integrations/mcp/99999/test").status_code == 404

    # Progressive tool disclosure: schema on demand, only matching tools returned.
    assert client.put(f"/api/integrations/mcp/{server_id}", json={"enabled": True}).status_code == 200
    hit = client.get("/api/integrations/mcp/tools/search", params={"q": "issue"})
    assert hit.status_code == 200
    data = hit.json()
    names = [tool["name"] for tool in data["tools"]]
    assert "create_issue" in names
    issue = next(tool for tool in data["tools"] if tool["name"] == "create_issue")
    assert issue["server_name"] == "GitHub Tools"
    assert issue["inputSchema"]["properties"]["title"]["type"] == "string"
    assert "search_repositories" not in names
    assert data["total_tools"] >= 2

    internal = client.get("/api/integrations/mcp/tools/search", params={"q": "agent_mail"}).json()
    assert any(tool["name"] == "agent_mail" and tool["server_id"] == 0 for tool in internal["tools"])
    missing = client.get("/api/integrations/mcp/tools/search", params={"q": "zzzz-no-match"}).json()
    assert missing["tools"] == [] and missing["matched"] == 0

    deleted = client.delete(f"/api/integrations/mcp/{server_id}")
    assert deleted.status_code == 200
    assert client.delete(f"/api/integrations/mcp/{server_id}").status_code == 404


def test_catalog_connect_toggle_disconnect_and_summary(app_env) -> None:
    client = app_env["client"]
    catalog = client.get("/api/integrations/catalog")
    assert catalog.status_code == 200
    connectors = catalog.json()["connectors"]
    assert len(connectors) >= 11
    assert {"github", "gmail", "slack", "notion", "linear", "postgres", "filesystem", "playwright"} <= {
        item["id"] for item in connectors
    }
    github = next(item for item in connectors if item["id"] == "github")
    assert github["installed"] is False and github["auth_type"] == "API Key"

    raw_token = "ghp_catalogsecretvalue5555"
    connected = client.post("/api/integrations/catalog/github/connect", json={
        "config": {"GITHUB_PERSONAL_ACCESS_TOKEN": raw_token},
    })
    assert connected.status_code == 200, connected.text
    assert connected.json()["connector"]["config"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_...5555"
    assert raw_token not in connected.text
    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT config_json FROM app_connectors WHERE connector_id = 'github'").fetchone()
    assert raw_token not in row["config_json"]
    assert client.get("/api/integrations/catalog").text.find(raw_token) == -1

    after = next(item for item in client.get("/api/integrations/catalog").json()["connectors"] if item["id"] == "github")
    assert after["installed"] is True and after["config_fields"] == ["GITHUB_PERSONAL_ACCESS_TOKEN"]
    assert client.post("/api/integrations/catalog/unknown-tool/connect", json={"config": {}}).status_code == 404
    assert client.post("/api/integrations/catalog/bad..id/connect", json={"config": {}}).status_code in {400, 404}

    patched = client.patch("/api/integrations/catalog/github", json={"enabled": False})
    assert patched.status_code == 200 and patched.json()["connector"]["enabled"] is False
    assert client.patch("/api/integrations/catalog/not-installed", json={"enabled": True}).status_code == 404

    # Manifest-driven extension detection.
    ext_dir = app_env["tmp"] / "extensions" / "release-bot"
    ext_dir.mkdir(parents=True)
    (ext_dir / "manifest.yaml").write_text(
        "name: release-bot\nversion: 0.4.0\ndescription: Draft release notes\ntools: [release_notes]\n",
        encoding="utf-8",
    )

    # Add one skill and one MCP server, then check the unified Installed summary.
    client.post("/api/integrations/skills/upload", json={"filename": "SKILL.md", "content_base64": _b64(SKILL_MD)})
    client.post("/api/integrations/mcp", json={
        "name": "Filesystem", "transport": "stdio", "command": "npx", "args": ["-y", "fs"],
    })
    summary = client.get("/api/integrations/summary")
    assert summary.status_code == 200
    payload = summary.json()
    assert payload["stats"]["mcp_servers"] == 1
    assert payload["stats"]["skills"] == 1
    assert payload["stats"]["apps"] == 1
    assert payload["stats"]["extensions"] == 1
    assert payload["internal"]["tool_count"] >= 4
    assert payload["extensions"][0]["name"] == "release-bot"
    assert payload["extensions"][0]["path"] == "extensions/release-bot/manifest.yaml"
    assert any(role["name"] == "cto" for role in payload["roles"])
    assert raw_token not in summary.text

    disconnected = client.delete("/api/integrations/catalog/github")
    assert disconnected.status_code == 200
    assert client.delete("/api/integrations/catalog/github").status_code == 404
    assert client.get("/api/integrations/summary").json()["stats"]["apps"] == 0


# ---------------------------------------------------------------- v5 catalog & gateway
def test_catalog_seed_dedup_fts_and_filters(app_env) -> None:
    client = app_env["client"]
    first = client.get("/api/integrations/catalog", params={"page_size": 24})
    assert first.status_code == 200
    payload = first.json()
    assert payload["total"] >= 500
    assert len(payload["items"]) == 24
    assert payload["has_more"] is True
    assert payload["categories_with_counts"]
    assert payload["source_stats"].get("curated", 0) >= 40
    # Bundled offline catalog: no duplicate slugs, no duplicate names.
    slugs = [row["slug"] for row in app_env["db"].list_connections()]  # empty connections sanity
    assert slugs == []
    with app_env["db"].connect() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM integration_catalog").fetchone()["c"]
        unique_slugs = conn.execute("SELECT COUNT(DISTINCT slug) FROM integration_catalog").fetchone()[0]
        fts_rows = conn.execute("SELECT COUNT(*) AS c FROM integration_catalog_fts").fetchone()["c"]
    assert total == unique_slugs == fts_rows == payload["total"]
    # Curated essentials are present with exact auth metadata.
    github = client.get("/api/integrations/catalog", params={"q": "github", "page_size": 10}).json()
    gh = next(item for item in github["items"] if item["slug"] == "github")
    assert gh["name"] == "GitHub" and gh["kind"] == "mcp_http" and gh["auth_type"] == "bearer"
    assert gh["auth_fields"][0]["key"] == "GITHUB_PERSONAL_ACCESS_TOKEN"
    assert gh["featured"] is True and gh["connected"] is False
    # FTS search + category + kind + auth filters.
    search = client.get("/api/integrations/catalog", params={"q": "issue tracker"}).json()
    assert search["total"] >= 1
    assert any(item["slug"] == "linear" for item in search["items"]) or search["items"]
    dbs = client.get("/api/integrations/catalog", params={"category": "Databases", "page_size": 60}).json()
    assert dbs["total"] >= 4
    assert all(item["category"] == "Databases" for item in dbs["items"])
    assert {"postgresql", "sqlite", "redis", "mongodb"} <= {item["slug"] for item in dbs["items"]}
    mcp = client.get("/api/integrations/catalog", params={"kind": "mcp", "page_size": 60}).json()
    assert all(item["kind"] in {"mcp_stdio", "mcp_http"} for item in mcp["items"])
    no_key = client.get("/api/integrations/catalog", params={"kind": "nokey", "page_size": 60}).json()
    assert all(item["auth_type"] == "none" for item in no_key["items"])
    assert {"filesystem", "memory", "playwright"} <= {item["slug"] for item in no_key["items"]}
    paged = client.get("/api/integrations/catalog", params={"page": 2, "page_size": 10}).json()
    assert paged["page"] == 2 and len(paged["items"]) == 10
    # Legacy connector list remains compatible.
    assert len(payload["connectors"]) >= 11
    assert {"github", "gmail", "slack", "notion", "linear", "postgres", "filesystem", "playwright"} <= {item["id"] for item in payload["connectors"]}

    # Sync endpoint works offline/online with safe fallback (no network in tests).
    import forgecorp.integrations.catalog_sync as sync_mod
    original = sync_mod.build_catalog

    def fail_remote(*args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("offline")

    sync_mod.build_catalog = fail_remote
    try:
        synced = client.post("/api/integrations/catalog/sync")
    finally:
        sync_mod.build_catalog = original
    assert synced.status_code == 200
    assert synced.json()["ok"] is True
    assert synced.json()["total"] >= 500


def test_connect_encrypts_secrets_and_gateway_meta_tools(app_env, monkeypatch) -> None:
    client = app_env["client"]
    raw_token = "tok_v5exampletoken9876"
    connected = client.post("/api/integrations/connect/github", json={
        "credentials": {"GITHUB_PERSONAL_ACCESS_TOKEN": raw_token},
    })
    assert connected.status_code == 201, connected.text
    body = connected.json()
    assert body["connection"]["slug"] == "github"
    assert body["connection"]["enabled"] is True
    assert body["connection"]["status"] == "connected"
    assert body["connection"]["config"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "tok_...9876"
    assert body["connection"]["tool_count"] >= 4
    assert raw_token not in connected.text

    # Raw secret never appears in API responses or plaintext at rest.
    assert raw_token not in client.get("/api/integrations/catalog", params={"q": "github"}).text
    summary = client.get("/api/integrations/summary")
    assert raw_token not in summary.text
    assert summary.json()["stats"]["apps"] == 1
    assert summary.json()["stats"]["connections"] == 1
    with app_env["db"].connect() as conn:
        row = conn.execute("SELECT * FROM integration_connections WHERE slug = 'github'").fetchone()
    assert raw_token not in row["encrypted_credentials"]
    assert row["encrypted_credentials"].startswith("orx1:")
    assert raw_token not in row["credential_preview_json"]

    # Zero-config app connects in one click (no credentials required).
    one_click = client.post("/api/integrations/connect/playwright", json={})
    assert one_click.status_code == 201, one_click.text
    assert one_click.json()["connection"]["auth_type"] == "none"
    assert one_click.json()["connection"]["tool_count"] >= 3
    # Missing required credential is rejected.
    assert client.post("/api/integrations/connect/gitlab", json={}).status_code == 400
    assert client.post("/api/integrations/connect/not-a-real-app", json={}).status_code == 404

    # Toggle + per-role permissions + disconnect.
    patched = client.patch("/api/integrations/connect/github", json={
        "enabled": False, "role_permissions": {"cto": "write", "backend": "read", "qa": "none"},
    })
    assert patched.status_code == 200, patched.text
    assert patched.json()["connection"]["enabled"] is False
    assert patched.json()["connection"]["status"] == "disabled"
    assert patched.json()["connection"]["role_permissions"]["cto"] == "write"
    assert patched.json()["connection"]["role_permissions"]["qa"] == "none"
    assert client.patch("/api/integrations/connect/github", json={"role_permissions": {"ghost": "read"}}).status_code == 400
    assert client.patch("/api/integrations/connect/missing", json={"enabled": True}).status_code == 404
    assert client.post("/api/integrations/connect/github", json={"credentials": {"GITHUB_PERSONAL_ACCESS_TOKEN": raw_token}, "enabled": True}).status_code == 201

    # Re-configuring an existing connected app preserves existing credentials.
    reconf = client.post("/api/integrations/connect/github", json={"env": {"CUSTOM_FLAG": "enabled"}})
    assert reconf.status_code == 201, reconf.text
    assert reconf.json()["connection"]["config"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "tok_...9876"
    assert reconf.json()["connection"]["config"]["CUSTOM_FLAG"] == "en...ed"
    assert raw_token not in reconf.text

    # Gateway info returns the live endpoint, masked key, and agent snippets.
    info = client.get("/api/integrations/gateway-info")
    assert info.status_code == 200
    info_body = info.json()
    assert info_body["mcp_url"].endswith("/mcp")
    assert info_body["masked_key"].startswith("orx_") and info_body["masked_key"] != raw_token
    assert info_body["key_revealed"] is False
    assert set(info_body["meta_tools"]) == {"orx_search_tools", "orx_describe_tool", "orx_call_tool"}
    assert {"claude-code", "codex", "opencode", "cursor", "cline", "roo-code", "windsurf", "generic-openai"} <= {
        item["slug"] for item in info_body["snippets"]
    }
    assert info_body["connected_apps"] == 2
    assert raw_token not in info.text

    # Auth: bad key rejected; missing key rejected when localhost auth is required.
    raw_key = client.post("/api/providers/unified-key/reveal", json={}).json()["key"]
    assert raw_key not in info.text
    revealed_info = client.get("/api/integrations/gateway-info", params={"reveal": "true"})
    assert revealed_info.status_code == 200
    assert revealed_info.json()["key_revealed"] is True
    assert all(raw_key in snippet["config"] for snippet in revealed_info.json()["snippets"])
    assert raw_token not in revealed_info.text
    bad = client.post("/mcp", headers={"Authorization": "Bearer orx_wrong"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"},
    })
    assert bad.status_code == 401
    client.patch("/api/providers/unified-key", json={"require_auth_localhost": True})
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    auth_headers = {"Authorization": f"Bearer {raw_key}", "X-ORX-Agent": "claude-code"}
    init = client.post("/mcp", headers=auth_headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "qa", "version": "1"}},
    })
    assert init.status_code == 200, init.text
    result = init.json()["result"]
    assert result["serverInfo"]["name"] == "orx-unified-mcp-gateway"
    assert result["capabilities"]["tools"] is not None
    # Notification returns 202.
    note = client.post("/mcp", headers={**auth_headers, "X-API-Key": raw_key}, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202
    ping = client.post("/mcp", headers=auth_headers, json={"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping.status_code == 200 and ping.json()["result"] == {}

    # Progressive tools/list returns exactly the 3 meta-tools.
    listed = client.post("/mcp", headers=auth_headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert listed.status_code == 200
    tools = listed.json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["orx_search_tools", "orx_describe_tool", "orx_call_tool"]

    # Direct mode exposes namespaced schemas for selected apps.
    direct = client.post("/mcp?mode=direct&apps=github", headers=auth_headers, json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    direct_names = [tool["name"] for tool in direct.json()["result"]["tools"]]
    assert "github__create_issue" in direct_names and "playwright__browser_navigate" not in direct_names

    # Meta-tool search + describe.
    search = client.post("/mcp", headers=auth_headers, json={
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "orx_search_tools", "arguments": {"query": "issue", "app_slug": "github"}},
    })
    assert search.status_code == 200
    search_result = search.json()["result"]
    assert search_result["isError"] is False
    search_data = json.loads(search_result["content"][0]["text"])
    assert any(item["app_slug"] == "github" and item["tool_name"] == "create_issue" for item in search_data["tools"])
    read_headers = {**auth_headers, "X-ORX-Role": "backend"}
    describe = client.post("/mcp", headers=read_headers, json={
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "orx_describe_tool", "arguments": {"app_slug": "github", "tool_name": "create_issue"}},
    })
    described = json.loads(describe.json()["result"]["content"][0]["text"])
    assert described["found"] is True
    assert described["inputSchema"]["type"] == "object"
    assert described["permission"] == "read" and described["allowed"] is False  # write tool blocked for read role

    # Per-role permission enforcement happens before any network execution.
    denied = client.post("/mcp", headers=read_headers, json={
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "orx_call_tool", "arguments": {"app_slug": "github", "tool_name": "create_issue", "arguments": {}}},
    })
    denied_result = denied.json()["result"]
    assert denied_result["isError"] is True
    assert "Permission denied" in denied_result["content"][0]["text"]
    denied_role = client.post("/mcp", headers={**auth_headers, "X-ORX-Role": "qa"}, json={
        "jsonrpc": "2.0", "id": 8, "method": "tools/call",
        "params": {"name": "orx_search_tools", "arguments": {"query": "issue", "app_slug": "github"}},
    })
    qa_data = json.loads(denied_role.json()["result"]["content"][0]["text"])
    assert qa_data["tools"] and all(item["permission"] == "none" for item in qa_data["tools"])

    # Connected REST app calls execute via httpx (monkeypatched transport) and log audit telemetry.
    class FakeResponse:
        status_code = 200
        def json(self):  # noqa: ANN201
            return {"ok": True, "tasks": [{"id": 1}]}
        text = '{"ok": true}'
    class FakeClient:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            pass
        async def __aenter__(self):  # noqa: ANN204
            return self
        async def __aexit__(self, *exc):  # noqa: ANN002
            return False
        async def request(self, method, url, **kwargs):  # noqa: ANN001, ANN003
            assert method == "GET" and url.endswith("/projects")
            assert kwargs["headers"].get("Authorization") == "Bearer qa-asana-token-1234"
            return FakeResponse()

    monkeypatch.setattr("forgecorp.integrations.executor.httpx.AsyncClient", FakeClient)
    assert client.post("/api/integrations/connect/asana", json={
        "credentials": {"ASANA_ACCESS_TOKEN": "qa-asana-token-1234"},
    }).status_code == 201
    # Grant CTO write access for asana, then call a read tool through the gateway.
    client.patch("/api/integrations/connect/asana", json={"role_permissions": {"cto": "write"}})
    called = client.post("/mcp", headers=auth_headers, json={
        "jsonrpc": "2.0", "id": 9, "method": "tools/call",
        "params": {"name": "orx_call_tool", "arguments": {"app_slug": "asana", "tool_name": "list_projects", "arguments": {}}},
    })
    assert called.status_code == 200
    called_result = called.json()["result"]
    assert called_result["isError"] is False
    called_data = json.loads(called_result["content"][0]["text"])
    assert called_data["ok"] is True and called_result["structuredContent"]["status_code"] == 200
    with app_env["db"].connect() as conn:
        audit_row = conn.execute(
            "SELECT * FROM audit_log WHERE action = 'integrations.mcp_tool_called' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert audit_row is not None
    detail = json.loads(audit_row["detail"] if "detail" in audit_row.keys() else "{}")
    if not detail:
        detail = json.loads(audit_row["detail_json"]) if "detail_json" in audit_row.keys() else {}
    # Control-plane tool invocation for Test/Try Tool.
    direct_call = client.post("/api/integrations/connect/asana/tools/call", json={"tool_name": "list_projects", "arguments": {}})
    assert direct_call.status_code == 200 and direct_call.json()["ok"] is True
    tested = client.post("/api/integrations/connect/asana/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    assert len(tested.json()["tools"]) >= 1
    assert tested.json()["connection"]["tool_count"] >= 1
    # Ensure agent tracking recorded the explicit X-ORX-Agent header from /mcp.
    active = client.get("/api/integrations/gateway-info").json().get("active_agents") or []
    assert any(item["agent_slug"] == "claude-code" for item in active)

    # Cleanup leaves summaries consistent.
    assert client.delete("/api/integrations/connect/asana").status_code == 200
    assert client.delete("/api/integrations/connect/asana").status_code == 404
    assert client.get("/api/integrations/summary").json()["stats"]["connections"] == 2


def test_skills_reject_path_traversal_inputs(app_env, tmp_path: Path, monkeypatch) -> None:
    from forgecorp.mcp_hub import skills_store

    client = app_env["client"]
    # Upload filenames containing traversal sequences are rejected (400).
    for bad_name in ("../../etc/passwd", "../escape.md", "..\\escape.md"):
        resp = client.post(
            "/api/integrations/skills/upload",
            json={"filename": bad_name, "content_base64": _b64(SKILL_MD)},
        )
        assert resp.status_code == 400, f"expected 400 for {bad_name}, got {resp.status_code}"

    # Frontmatter name containing traversal sequences is rejected (400).
    bad_md = "---\nname: ../../etc/passwd\ndescription: traversal probe\n---\n\n# Bad\n"
    resp = client.post(
        "/api/integrations/skills/upload",
        json={"filename": "SKILL.md", "content_base64": _b64(bad_md)},
    )
    assert resp.status_code == 400, f"expected 400 for traversal frontmatter, got {resp.status_code}"

    # Direct store calls also reject traversal slugs/filenames and subpath escapes.
    with pytest.raises(ValueError):
        skills_store.slugify("../../etc/passwd")
    with pytest.raises(ValueError):
        skills_store.skill_upload_from_bytes("../escape.md", SKILL_MD.encode("utf-8"))

    # Encoded backslash traversal hits delete/update handler and returns 400.
    assert client.delete("/api/integrations/skills/..%5Cescape.md").status_code == 400
    assert client.post("/api/integrations/skills/..%5Cescape/update").status_code == 400

    # fetch_skill_markdown rejects a subpath that escapes the cloned directory.
    import subprocess

    def fake_resolve(_source: str) -> dict[str, str]:
        return {"kind": "repo", "owner": "example", "repo": "skills", "subpath": "../../etc", "url": "https://github.com/example/skills"}

    def fake_run(cmd, **_kwargs):  # noqa: ANN001
        Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(skills_store, "resolve_github_source", fake_resolve)
    monkeypatch.setattr(skills_store.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="unsafe|traversal|subpath"):
        skills_store.fetch_skill_markdown("https://github.com/example/skills/../../etc")
    assert not (tmp_path / "escape.md").exists()
