"""Lazy connection validation, tool discovery, and declarative REST/MCP execution.

No external containers or sidecars are used. ``rest_spec`` apps run directly with
``httpx.AsyncClient``; MCP apps start only when explicitly tested/called and fall
back to their bundled/config tool previews when a local runtime is unavailable.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any

import httpx

from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.mcp_hub import connector_hub

_WRITE_WORDS = (
    "create", "update", "delete", "remove", "write", "post", "send", "append",
    "insert", "set", "put", "patch", "run", "execute", "deploy", "trigger",
    "upload", "close", "merge", "edit", "add", "move", "purchase", "pay",
)


def is_write_tool(name: str, description: str = "") -> bool:
    text = f"{name} {description}".lower()
    return any(word in text for word in _WRITE_WORDS)


def auth_fields_for(entry: dict[str, Any]) -> list[dict[str, Any]]:
    fields = entry.get("auth_fields") or []
    if fields:
        return fields
    config = entry.get("transport_config") or {}
    keys = config.get("env_fields") or []
    return [
        {"key": str(key), "label": str(key).replace("_", " ").title(), "placeholder": f"Paste {key}", "required": False, "secret": True, "help_url": ""}
        for key in keys
    ]


def validate_credentials(entry: dict[str, Any], credentials: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in auth_fields_for(entry):
        key = str(field.get("key") or "")
        if not key or not field.get("required", True):
            continue
        if not str(credentials.get(key) or "").strip():
            missing.append(key)
    return missing


def mask_credentials(credentials: dict[str, Any]) -> dict[str, str]:
    return {str(key): mask_secret(str(value)) for key, value in (credentials or {}).items() if str(value).strip()}


def seal_credentials(box: SecretBox, credentials: dict[str, Any]) -> str:
    clean = {str(key): str(value) for key, value in (credentials or {}).items() if str(value).strip()}
    return box.encrypt(json.dumps(clean, ensure_ascii=False))


def open_credentials(box: SecretBox, sealed: str) -> dict[str, str]:
    if not sealed:
        return {}
    try:
        parsed = json.loads(box.decrypt(sealed))
    except (ValueError, TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): str(value) for key, value in parsed.items()}


def _substitute(text: str, values: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values and values[key] is not None:
            return str(values[key])
        return match.group(0)
    return re.sub(r"\{([A-Za-z0-9_]+)\}", replace, text)


def _endpoint_tools(entry: dict[str, Any]) -> list[dict[str, Any]]:
    config = entry.get("transport_config") or {}
    tools: list[dict[str, Any]] = []
    for endpoint in config.get("endpoints") or []:
        if not isinstance(endpoint, dict) or not endpoint.get("name"):
            continue
        schema = endpoint.get("inputSchema")
        if not isinstance(schema, dict) or not schema.get("properties"):
            props: dict[str, Any] = {}
            for param in re.findall(r"\{([A-Za-z0-9_]+)\}", str(endpoint.get("path") or "")):
                props[param] = {"type": "string", "description": f"Path parameter {param}"}
            for param in endpoint.get("params") or []:
                if isinstance(param, dict) and param.get("name"):
                    props[str(param["name"])] = {
                        "type": str(param.get("type") or "string"),
                        "description": str(param.get("description") or ""),
                    }
            schema = {"type": "object", "properties": props}
        tools.append({
            "name": str(endpoint["name"]),
            "description": str(endpoint.get("description") or "")[:500],
            "inputSchema": schema,
            "method": str(endpoint.get("method") or "GET").upper(),
            "path": str(endpoint.get("path") or f"/{endpoint['name']}"),
        })
    return tools


def _clean_tools(tools: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tool in tools or []:
        if isinstance(tool, str):
            tool = {"name": tool}
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        schema = tool.get("inputSchema") or tool.get("input_schema") or {"type": "object", "properties": {}}
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        result.append({
            "name": str(tool["name"]),
            "description": str(tool.get("description") or "")[:500],
            "inputSchema": schema,
        })
    return result


def _mcp_probe_config(entry: dict[str, Any], credentials: dict[str, str]) -> dict[str, Any]:
    config = dict(entry.get("transport_config") or {})
    env: dict[str, str] = {}
    for key in config.get("env_fields") or []:
        if str(credentials.get(key) or "").strip():
            env[str(key)] = str(credentials[key])
    for key, value in (config.get("env") or {}).items():
        env[str(key)] = _substitute(str(value), credentials)
    headers: dict[str, str] = {}
    for key, value in (config.get("headers") or {}).items():
        headers[str(key)] = _substitute(str(value), credentials)
    if config.get("url") and not headers:
        token = ""
        for field in auth_fields_for(entry):
            candidate = credentials.get(str(field.get("key") or ""))
            if candidate:
                token = str(candidate)
                break
        if token:
            headers["Authorization"] = f"Bearer {token}"
    args = [_substitute(str(arg), credentials) for arg in (config.get("args") or [])]
    transport = "http" if config.get("url") else "stdio"
    return {
        "name": entry.get("name") or entry.get("slug") or "app",
        "transport": transport,
        "command": config.get("command"),
        "args": args,
        "url": config.get("url"),
        "env": env,
        "headers": headers,
    }


async def discover_tools(entry: dict[str, Any], credentials: dict[str, str], *, live: bool = False) -> dict[str, Any]:
    """Validate config and discover tools. Never starts a server for previewed apps."""
    kind = str(entry.get("kind") or "mcp_stdio")
    if kind == "rest_spec":
        tools = _endpoint_tools(entry)
        if not tools:
            tools = _clean_tools(entry.get("tools_preview") or [])
        return {"ok": True, "tools": tools, "mode": "rest-spec", "error": None}
    preview = _clean_tools(entry.get("tools_preview") or [])
    config = entry.get("transport_config") or {}
    if preview and not live:
        return {"ok": True, "tools": preview, "mode": "config-preview", "error": None}
    if not config.get("url") and not config.get("command"):
        return {"ok": bool(preview), "tools": preview, "mode": "config-preview", "error": "transport command/url is missing"}
    probe = await connector_hub.probe_mcp(_mcp_probe_config(entry, credentials), timeout=4.0)
    if probe.get("ok"):
        tools = _clean_tools(probe.get("tools") or [])
        if tools:
            return {"ok": True, "tools": tools, "mode": "live", "error": None}
    if preview:
        return {"ok": True, "tools": preview, "mode": "config-preview", "error": probe.get("error")}
    return {"ok": False, "tools": [], "mode": "live-failed", "error": probe.get("error")}


# ---------------------------------------------------------------- execution
def _auth_headers(entry: dict[str, Any], credentials: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    auth_type = str(entry.get("auth_type") or "api_key")
    fields = auth_fields_for(entry)
    headers: dict[str, str] = {}
    params: dict[str, str] = {}
    if auth_type == "none":
        return headers, params
    secret = ""
    secret_key = ""
    for field in fields:
        key = str(field.get("key") or "")
        value = str(credentials.get(key) or "").strip()
        if not value:
            continue
        if any(token in key.upper() for token in ("TOKEN", "KEY", "SECRET", "PASSWORD")):
            secret, secret_key = value, key
            break
    if not secret:
        return headers, params
    config = entry.get("transport_config") or {}
    auth_cfg = config.get("auth") if isinstance(config.get("auth"), dict) else {}
    header_name = str(auth_cfg.get("header") or "")
    prefix = str(auth_cfg.get("prefix") if auth_cfg.get("prefix") is not None else "")
    if auth_type in {"bearer", "oauth2"}:
        headers[header_name or "Authorization"] = (prefix or "Bearer ") + secret
    elif auth_type == "api_key":
        if header_name:
            headers[header_name] = prefix + secret
        elif "API_KEY" in secret_key.upper() and "SECRET" not in secret_key.upper():
            headers["X-API-Key"] = secret
        else:
            headers["Authorization"] = "Bearer " + secret
    if auth_cfg.get("query"):
        params[str(auth_cfg["query"])] = secret
    return headers, params


async def execute_rest(
    entry: dict[str, Any],
    credentials: dict[str, str],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a declarative REST endpoint declared in transport_config.endpoints."""
    args = dict(arguments or {})
    config = entry.get("transport_config") or {}
    endpoints = {str(ep.get("name")): ep for ep in (config.get("endpoints") or []) if isinstance(ep, dict)}
    endpoint = endpoints.get(tool_name)
    if endpoint is None:
        return {"ok": False, "error": f"Unknown tool: {tool_name}", "status_code": None, "data": None}
    base_url = str(config.get("base_url") or "").rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        return {"ok": False, "error": "App REST base URL is not configured", "status_code": None, "data": None}
    path = str(endpoint.get("path") or "")
    used: set[str] = set()

    def swap(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in args:
            used.add(key)
            return str(args[key])
        return match.group(0)

    path = re.sub(r"\{([A-Za-z0-9_]+)\}", swap, path)
    leftover = {key: value for key, value in args.items() if key not in used}
    method = str(endpoint.get("method") or "GET").upper()
    headers, auth_params = _auth_headers(entry, credentials)
    headers.setdefault("Accept", "application/json")
    url = f"{base_url}/{path.lstrip('/')}"
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=float(config.get("timeout") or 20.0)) as client:
            if method in {"GET", "DELETE", "HEAD"}:
                response = await client.request(method, url, params={**auth_params, **leftover}, headers=headers)
            else:
                body = {**leftover}
                response = await client.request(method, url, params=auth_params, json=body, headers=headers)
        try:
            data: Any = response.json()
        except ValueError:
            data = response.text[:8000]
        return {
            "ok": 200 <= response.status_code < 400,
            "status_code": response.status_code,
            "data": data,
            "error": None if 200 <= response.status_code < 400 else f"HTTP {response.status_code}",
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }
    except Exception as exc:  # noqa: BLE001 - network failures become tool errors
        return {
            "ok": False,
            "status_code": None,
            "data": None,
            "error": str(exc)[:300],
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }


async def _call_mcp_http(probe_config: dict[str, Any], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    url = str(probe_config.get("url") or "")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    headers.update(probe_config.get("headers") or {})
    async with httpx.AsyncClient(timeout=20.0) as client:
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": connector_hub.PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "orx-mcp-gateway", "version": "1.0.0"},
        }}
        response = await client.post(url, json=init, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f"MCP initialize failed: HTTP {response.status_code}")
        sid = response.headers.get("mcp-session-id")
        call_headers = dict(headers)
        if sid:
            call_headers["Mcp-Session-Id"] = sid
        await client.post(url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=call_headers)
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}}
        response = await client.post(url, json=call, headers=call_headers)
        if response.status_code >= 400:
            raise RuntimeError(f"MCP tools/call failed: HTTP {response.status_code}")
        payload = response.json()
        if isinstance(payload, list):
            payload = next((item for item in payload if isinstance(item, dict) and item.get("id") == 2), payload[0] if payload else {})
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(str(payload["error"].get("message") or payload["error"]))
        return (payload.get("result") if isinstance(payload, dict) else {}) or {}


async def _call_mcp_stdio(probe_config: dict[str, Any], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    command = str(probe_config.get("command") or "")
    if not command:
        raise RuntimeError("MCP command is required")
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in (probe_config.get("env") or {}).items()})
    proc = await asyncio.create_subprocess_exec(
        command, *[str(arg) for arg in (probe_config.get("args") or [])],
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
    )
    try:
        async def send(request: dict[str, Any]) -> dict[str, Any]:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=max(0.1, deadline - time.monotonic()))
                if not line:
                    raise RuntimeError("MCP server closed stdout")
                try:
                    message = json.loads(line.decode("utf-8").strip())
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(message, dict) and message.get("id") == request["id"]:
                    return message
            raise RuntimeError("MCP server timed out")
        init = await send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": connector_hub.PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "orx-mcp-gateway", "version": "1.0.0"},
        }})
        if "error" in init:
            raise RuntimeError(str((init["error"] or {}).get("message") or "initialize failed"))
        if proc.stdin is not None:
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        listed = await send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}})
        if "error" in listed:
            raise RuntimeError(str((listed["error"] or {}).get("message") or "tools/call failed"))
        return listed.get("result") or {}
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


async def execute_tool(
    entry: dict[str, Any],
    credentials: dict[str, str],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one connected tool through the lazy REST runner or MCP client."""
    args = dict(arguments or {})
    if str(entry.get("kind") or "") == "rest_spec":
        return await execute_rest(entry, credentials, tool_name, args)
    started = time.monotonic()
    probe_config = _mcp_probe_config(entry, credentials)
    try:
        if probe_config["transport"] == "http":
            result = await _call_mcp_http(probe_config, tool_name, args)
        else:
            result = await _call_mcp_stdio(probe_config, tool_name, args)
        return {
            "ok": not bool(result.get("isError")),
            "status_code": None,
            "data": result,
            "error": "Tool returned an error" if result.get("isError") else None,
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status_code": None,
            "data": None,
            "error": str(exc)[:300],
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        }
