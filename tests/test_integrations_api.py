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
