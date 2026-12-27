"""Local connector catalog, MCP probing, tool search, and extension manifests."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

PROTOCOL_VERSION = "2025-06-18"

CONNECTOR_CATALOG: list[dict[str, Any]] = [
    {
        "id": "github", "name": "GitHub", "category": "Developer", "auth_type": "API Key",
        "description": "Repositories, issues, pull requests, and code search through the GitHub MCP server.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
        "env_fields": ["GITHUB_PERSONAL_ACCESS_TOKEN"], "url": "",
    },
    {
        "id": "gmail", "name": "Gmail", "category": "Communication", "auth_type": "OAuth",
        "description": "Read, search, and send mail from a connected Gmail account.",
        "transport": "http", "url": "https://gmailmcp.googleapis.com/mcp/v1",
        "env_fields": ["GOOGLE_OAUTH_ACCESS_TOKEN"],
    },
    {
        "id": "google-calendar", "name": "Google Calendar", "category": "Productivity", "auth_type": "OAuth",
        "description": "List events, find free slots, and create calendar entries.",
        "transport": "http", "url": "https://calendarmcp.googleapis.com/mcp/v1",
        "env_fields": ["GOOGLE_OAUTH_ACCESS_TOKEN"],
    },
    {
        "id": "slack", "name": "Slack", "category": "Communication", "auth_type": "API Key",
        "description": "Read channels, search messages, and post updates to a workspace.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-slack"],
        "env_fields": ["SLACK_BOT_TOKEN", "SLACK_TEAM_ID"],
    },
    {
        "id": "notion", "name": "Notion", "category": "Knowledge", "auth_type": "API Key",
        "description": "Search pages, read databases, and append structured notes.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@notionhq/notion-mcp-server"],
        "env_fields": ["NOTION_TOKEN"],
    },
    {
        "id": "linear", "name": "Linear", "category": "Developer", "auth_type": "API Key",
        "description": "Track issues, projects, and cycles from the Linear workspace.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@tacticlaunch/mcp-linear"],
        "env_fields": ["LINEAR_API_KEY"],
    },
    {
        "id": "postgres", "name": "Postgres", "category": "Database", "auth_type": "Local stdio",
        "description": "Inspect schemas and run read-only SQL queries on a local Postgres database.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-postgres"],
        "env_fields": ["POSTGRES_URL"],
    },
    {
        "id": "filesystem", "name": "Filesystem", "category": "Local", "auth_type": "Local stdio",
        "description": "Scoped file read/write access inside an explicit workspace directory.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "env_fields": [],
    },
    {
        "id": "playwright", "name": "Playwright", "category": "Automation", "auth_type": "Local stdio",
        "description": "Drive a headless browser for screenshots, navigation, and UI checks.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@playwright/mcp@latest"],
        "env_fields": [],
    },
    {
        "id": "context7", "name": "Context7", "category": "Knowledge", "auth_type": "API Key",
        "description": "Fetch up-to-date, version-specific library documentation.",
        "transport": "stdio", "command": "npx", "args": ["-y", "@upstash/context7-mcp"],
        "env_fields": ["CONTEXT7_API_KEY"],
    },
    {
        "id": "fetch", "name": "Fetch", "category": "Local", "auth_type": "None",
        "description": "Fetch web pages and convert HTML to clean markdown.",
        "transport": "stdio", "command": "uvx", "args": ["mcp-server-fetch"],
        "env_fields": [],
    },
]

TRANSPORTS = ("stdio", "http", "sse")


def connector_catalog(db: Any) -> list[dict[str, Any]]:
    installed = {item["connector_id"]: item for item in db.list_app_connectors()}
    result: list[dict[str, Any]] = []
    for item in CONNECTOR_CATALOG:
        current = installed.get(item["id"])
        result.append({
            **item,
            "installed": bool(current and current.get("enabled", True)),
            "configured": bool(current),
            "status": (current or {}).get("status", "available"),
            "config_fields": sorted(((current or {}).get("config") or {}).keys()),
        })
    # Custom app connectors saved outside the static catalog stay visible.
    known = {item["id"] for item in CONNECTOR_CATALOG}
    for connector_id, current in installed.items():
        if connector_id in known:
            continue
        result.append({
            "id": connector_id,
            "name": current.get("name", connector_id),
            "category": current.get("category", "Custom"),
            "auth_type": current.get("auth_type", "API Key"),
            "description": "Custom app connector stored locally.",
            "transport": "stdio",
            "env_fields": [],
            "installed": bool(current.get("enabled", True)),
            "configured": True,
            "status": current.get("status", "connected"),
            "config_fields": sorted((current.get("config") or {}).keys()),
        })
    return result


def scan_extensions(repo: Path | None) -> list[dict[str, Any]]:
    roots: list[Path] = []
    if repo is not None:
        roots.append(repo / "extensions")
    roots.append(Path(__file__).resolve().parents[2] / "extensions")
    extensions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for manifest in sorted(root.glob("*/manifest.yaml")):
            try:
                data = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            name = str(data.get("name") or manifest.parent.name)
            if name in seen:
                continue
            seen.add(name)
            extensions.append({
                "id": name,
                "name": name,
                "version": str(data.get("version") or "0.0.0"),
                "description": str(data.get("description") or ""),
                "author": str(data.get("author") or ""),
                "entry": str(data.get("entry") or ""),
                "capabilities": list(data.get("capabilities") or []),
                "tools": list(data.get("tools") or []),
                "path": f"extensions/{manifest.parent.name}/manifest.yaml",
            })
    return extensions


# ----------------------------------------------------------------- MCP probe
def _rpc(request_id: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


def _sanitize_tools(raw: Any) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return tools
    for item in raw:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        schema = item.get("inputSchema") or item.get("input_schema") or {"type": "object", "properties": {}}
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        tools.append({
            "name": str(item["name"])[:128],
            "description": str(item.get("description") or "")[:900],
            "inputSchema": schema,
        })
    return tools


def _parse_sse_json(text: str, wanted_id: int | None = None) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        data_lines = [line[5:].strip() for line in block.split("\n") if line.startswith("data:")]
        if not data_lines:
            continue
        payload = "\n".join(data_lines)
        try:
            parsed = json.loads(payload)
        except ValueError:
            continue
        for item in parsed if isinstance(parsed, list) else [parsed]:
            if isinstance(item, dict):
                messages.append(item)
    if wanted_id is not None:
        matching = [item for item in messages if item.get("id") == wanted_id]
        return matching or messages
    return messages


async def _probe_stdio(config: dict[str, Any], timeout: float) -> dict[str, Any]:
    command = str(config.get("command") or "").strip()
    if not command:
        raise ValueError("command is required for stdio transport")
    args = [str(arg) for arg in (config.get("args") or [])]
    env = os.environ.copy()
    for key, value in (config.get("env") or {}).items():
        env[str(key)] = str(value)
    proc = await asyncio.create_subprocess_exec(
        command, *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        async def call(request: dict[str, Any]) -> dict[str, Any]:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                if not line:
                    stderr = b""
                    if proc.stderr is not None:
                        try:
                            stderr = await asyncio.wait_for(proc.stderr.read(2000), timeout=1.0)
                        except Exception:  # noqa: BLE001
                            stderr = b""
                    raise ValueError(f"MCP server closed stdout: {stderr.decode('utf-8', 'replace')[:200]}")
                try:
                    message = json.loads(line.decode("utf-8").strip())
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(message, dict) and message.get("id") == request["id"]:
                    return message

        init = await call(_rpc(1, "initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "orx", "version": "1.0.0"},
        }))
        if "error" in init:
            raise ValueError(str((init["error"] or {}).get("message") or "initialize failed"))
        if proc.stdin is not None:
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        listed = await call(_rpc(2, "tools/list", {}))
        if "error" in listed:
            raise ValueError(str((listed["error"] or {}).get("message") or "tools/list failed"))
        result = listed.get("result") or {}
        server = (init.get("result") or {}).get("serverInfo") or {}
        return {
            "server": {"name": server.get("name", config.get("name", "")), "version": server.get("version", "")},
            "protocol_version": (init.get("result") or {}).get("protocolVersion"),
            "tools": _sanitize_tools(result.get("tools")),
        }
    finally:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except ProcessLookupError:
                pass


async def _probe_http(config: dict[str, Any], timeout: float) -> dict[str, Any]:
    url = str(config.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("http(s) url is required")
    base_headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    for key, value in (config.get("headers") or {}).items():
        base_headers[str(key)] = str(value)
    async with httpx.AsyncClient(timeout=timeout) as client:
        session_id: str | None = None

        async def send(request: dict[str, Any]) -> dict[str, Any]:
            nonlocal session_id
            headers = dict(base_headers)
            if session_id:
                headers["Mcp-Session-Id"] = session_id
            response = await client.post(url, json=request, headers=headers)
            if response.status_code >= 400:
                raise ValueError(f"HTTP {response.status_code} from MCP endpoint")
            sid = response.headers.get("mcp-session-id")
            if sid:
                session_id = sid
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" in content_type or response.text.lstrip().startswith(("event:", "data:")):
                messages = _parse_sse_json(response.text, wanted_id=request["id"])
            else:
                try:
                    body = response.json()
                except ValueError as exc:
                    raise ValueError("MCP endpoint returned non-JSON response") from exc
                messages = body if isinstance(body, list) else [body]
            for message in messages:
                if isinstance(message, dict) and message.get("id") == request["id"]:
                    return message
            raise ValueError("MCP endpoint did not return a matching JSON-RPC response")

        init = await send(_rpc(1, "initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "orx", "version": "1.0.0"},
        }))
        if "error" in init:
            raise ValueError(str((init["error"] or {}).get("message") or "initialize failed"))
        headers = dict(base_headers)
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        try:
            await client.post(
                url,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers=headers,
                timeout=min(timeout, 3.0),
            )
        except Exception:  # noqa: BLE001 - notifications may return 202/empty
            pass
        listed = await send(_rpc(2, "tools/list", {}))
        if "error" in listed:
            raise ValueError(str((listed["error"] or {}).get("message") or "tools/list failed"))
        result = listed.get("result") or {}
        server = (init.get("result") or {}).get("serverInfo") or {}
        return {
            "server": {"name": server.get("name", config.get("name", "")), "version": server.get("version", "")},
            "protocol_version": (init.get("result") or {}).get("protocolVersion"),
            "tools": _sanitize_tools(result.get("tools")),
        }


async def _probe_sse(config: dict[str, Any], timeout: float) -> dict[str, Any]:
    url = str(config.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("http(s) url is required")
    base_headers = {"Accept": "text/event-stream"}
    for key, value in (config.get("headers") or {}).items():
        base_headers[str(key)] = str(value)
    post_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    for key, value in (config.get("headers") or {}).items():
        post_headers[str(key)] = str(value)
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
        async with client.stream("GET", url, headers=base_headers) as stream:
            if stream.status_code >= 400:
                raise ValueError(f"HTTP {stream.status_code} from SSE endpoint")
            lines = stream.aiter_lines()
            endpoint: str | None = None
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    line = await asyncio.wait_for(lines.__anext__(), timeout=max(0.1, deadline - time.monotonic()))
                except (asyncio.TimeoutError, StopAsyncIteration):
                    break
                if line.startswith("data:"):
                    candidate = line[5:].strip()
                    if candidate:
                        endpoint = candidate
                        break
            if not endpoint:
                raise ValueError("SSE endpoint did not send an endpoint event")
            target = endpoint if endpoint.startswith(("http://", "https://")) else httpx.URL(url).join(endpoint).__str__()

            async def read_response(wanted_id: int) -> dict[str, Any]:
                deadline_local = time.monotonic() + timeout
                while time.monotonic() < deadline_local:
                    try:
                        line = await asyncio.wait_for(lines.__anext__(), timeout=max(0.1, deadline_local - time.monotonic()))
                    except (asyncio.TimeoutError, StopAsyncIteration):
                        break
                    if not line.startswith("data:"):
                        continue
                    try:
                        message = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if isinstance(message, dict) and message.get("id") == wanted_id:
                        return message
                raise ValueError("SSE endpoint did not return a JSON-RPC response")

            init_req = _rpc(1, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "orx", "version": "1.0.0"},
            })
            posted = await client.post(target, json=init_req, headers=post_headers)
            if posted.status_code >= 400:
                raise ValueError(f"HTTP {posted.status_code} posting to SSE messages endpoint")
            init = await read_response(1)
            if "error" in init:
                raise ValueError(str((init["error"] or {}).get("message") or "initialize failed"))
            try:
                await client.post(target, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=post_headers)
            except Exception:  # noqa: BLE001
                pass
            await client.post(target, json=_rpc(2, "tools/list", {}), headers=post_headers)
            listed = await read_response(2)
            if "error" in listed:
                raise ValueError(str((listed["error"] or {}).get("message") or "tools/list failed"))
            result = listed.get("result") or {}
            server = (init.get("result") or {}).get("serverInfo") or {}
            return {
                "server": {"name": server.get("name", config.get("name", "")), "version": server.get("version", "")},
                "protocol_version": (init.get("result") or {}).get("protocolVersion"),
                "tools": _sanitize_tools(result.get("tools")),
            }


async def probe_mcp(config: dict[str, Any], *, timeout: float = 8.0) -> dict[str, Any]:
    """Run a real MCP ``initialize`` + ``tools/list`` probe."""
    transport = str(config.get("transport") or "stdio")
    started = time.monotonic()
    try:
        if transport == "stdio":
            result = await asyncio.wait_for(_probe_stdio(config, timeout), timeout=timeout + 5.0)
        elif transport == "http":
            result = await asyncio.wait_for(_probe_http(config, timeout), timeout=timeout + 2.0)
        elif transport == "sse":
            result = await asyncio.wait_for(_probe_sse(config, timeout), timeout=timeout + 2.0)
        else:
            raise ValueError(f"unsupported transport: {transport}")
        return {
            "ok": True,
            "latency_ms": max(0, int((time.monotonic() - started) * 1000)),
            "error": None,
            **result,
        }
    except Exception as exc:  # noqa: BLE001 - probe failures are user-visible
        message = str(exc) or type(exc).__name__
        return {
            "ok": False,
            "latency_ms": max(0, int((time.monotonic() - started) * 1000)),
            "error": message[:300],
            "server": {"name": str(config.get("name") or ""), "version": ""},
            "protocol_version": None,
            "tools": [],
        }


# ------------------------------------------------------- progressive tools
def search_tools(
    servers: list[dict[str, Any]],
    query: str,
    *,
    server_id: int | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Rank and return only the matching MCP tools (schema on demand)."""
    terms = [term for term in re_split(query) if term]
    ranked: list[dict[str, Any]] = []
    total = 0
    for server in servers:
        if server_id is not None and int(server["id"]) != int(server_id):
            continue
        if not server.get("enabled", True):
            continue
        for tool in server.get("tools") or []:
            if not isinstance(tool, dict) or not tool.get("name"):
                continue
            total += 1
            name = str(tool["name"])
            description = str(tool.get("description") or "")
            haystack = f"{name} {description}".lower()
            score = 0
            if not terms:
                score = 1
            else:
                for term in terms:
                    if term == name.lower():
                        score += 12
                    elif name.lower().startswith(term):
                        score += 8
                    elif term in name.lower():
                        score += 6
                    elif term in description.lower():
                        score += 3
                    elif term in haystack:
                        score += 1
            if score > 0:
                ranked.append({
                    "server_id": server["id"],
                    "server_name": server.get("name", ""),
                    "transport": server.get("transport", "stdio"),
                    "name": name,
                    "description": description,
                    "score": score,
                    "inputSchema": tool.get("inputSchema") or {"type": "object", "properties": {}},
                })
    ranked.sort(key=lambda item: (-int(item["score"]), item["server_name"], item["name"]))
    capped = max(1, min(int(limit), 50))
    return {
        "query": query,
        "total_tools": total,
        "matched": len(ranked),
        "tools": ranked[:capped],
    }


def re_split(query: str) -> list[str]:
    import re

    return [part for part in re.split(r"[^a-z0-9]+", (query or "").lower()) if len(part) >= 2]


def mask_config(mapping: dict[str, Any]) -> dict[str, str]:
    """Return a masked view of env/headers/config dictionaries."""
    from forgecorp.core.secrets import mask_secret

    return {str(key): mask_secret(str(value)) for key, value in (mapping or {}).items()}
