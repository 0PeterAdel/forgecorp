"""ORX Unified MCP Gateway: one Streamable HTTP MCP endpoint (/mcp) for all agents.

Default mode exposes three progressive-discovery meta-tools so LLM context stays
tiny even with 100+ connected apps:
  - orx_search_tools(query, app_slug?, limit?)
  - orx_describe_tool(app_slug, tool_name)
  - orx_call_tool(app_slug, tool_name, arguments)

Direct mode (``/mcp?mode=direct&apps=github,linear``) exposes the selected apps'
tool schemas directly. Credentials are injected server-side and never exposed.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from typing import Any

from forgecorp.core.secrets import SecretBox
from forgecorp.integrations import executor
from forgecorp.mcp_hub.internal_mcp import SUPPORTED_PROTOCOL_VERSIONS, InternalMCP

META_TOOLS: list[dict[str, Any]] = [
    {
        "name": "orx_search_tools",
        "description": "Search across all enabled ORX connected apps and MCP tools. Returns matching app_slug + tool_name pairs so you can describe and call only the tools you need.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords, e.g. 'create issue' or 'send message'"},
                "app_slug": {"type": "string", "description": "Optional: limit to one connected app slug"},
                "limit": {"type": "integer", "description": "Maximum results (1-30)", "default": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "orx_describe_tool",
        "description": "Return the full JSON Schema parameters, auth status, and permission for one tool on a connected ORX app.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_slug": {"type": "string", "description": "Connected app slug, e.g. github"},
                "tool_name": {"type": "string", "description": "Tool name from orx_search_tools"},
            },
            "required": ["app_slug", "tool_name"],
        },
    },
    {
        "name": "orx_call_tool",
        "description": "Execute one tool on a connected ORX app. ORX enforces role permissions and injects encrypted credentials server-side.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_slug": {"type": "string", "description": "Connected app slug"},
                "tool_name": {"type": "string", "description": "Tool name to execute"},
                "arguments": {"type": "object", "description": "Tool arguments matching orx_describe_tool schema", "default": {}},
            },
            "required": ["app_slug", "tool_name"],
        },
    },
]

META_TOOL_NAMES = {tool["name"] for tool in META_TOOLS}


def _slugify(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return text[:80] or "mcp"


def _connection_tools(connection: dict[str, Any], entry: dict[str, Any]) -> list[dict[str, Any]]:
    tools = connection.get("discovered_tools") or []
    if not tools:
        if entry.get("kind") == "rest_spec":
            tools = executor._endpoint_tools(entry)
        if not tools:
            tools = executor._clean_tools(entry.get("tools_preview") or [])
    return executor._clean_tools(tools)


def _custom_server_tools(server: dict[str, Any]) -> list[dict[str, Any]]:
    return executor._clean_tools(server.get("tools") or [])


class UnifiedMCPGateway:
    """Stateless JSON-RPC 2.0 handler for the ORX Unified MCP Gate."""

    def __init__(self, db: Any, box: SecretBox, roles: dict[str, Any] | None = None) -> None:
        self.db = db
        self.box = box
        self.roles = roles or {}
        self.internal = InternalMCP(db)
        self.server_info = {"name": "orx-unified-mcp-gateway", "version": "1.0.0"}
        self.instructions = (
            "ORX Unified MCP Gateway. Use orx_search_tools to discover tools across connected apps, "
            "orx_describe_tool for JSON Schema parameters, and orx_call_tool to execute with per-role permissions."
        )

    # --------------------------------------------------------------- registry
    def _entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for connection in self.db.list_connections():
            if not connection.get("enabled") or connection.get("status") == "disabled":
                continue
            catalog_entry = self.db.get_catalog_item(connection["slug"]) or {
                "slug": connection["slug"],
                "name": connection.get("name") or connection["slug"],
                "kind": connection.get("kind") or "mcp_stdio",
                "auth_type": connection.get("auth_type") or "none",
                "auth_fields": [],
                "transport_config": connection.get("transport_override") or {},
                "tools_preview": connection.get("discovered_tools") or [],
                "description": "",
            }
            entries.append({
                "app_slug": connection["slug"],
                "app_name": connection.get("name") or catalog_entry.get("name") or connection["slug"],
                "kind": catalog_entry.get("kind") or connection.get("kind"),
                "description": catalog_entry.get("description") or "",
                "source": "connection",
                "connection": connection,
                "catalog": catalog_entry,
                "role_permissions": connection.get("role_permissions") or {},
                "tools": _connection_tools(connection, catalog_entry),
            })
        # Custom MCP servers are also exposed from the same gate.
        for server in self.db.list_mcp_servers():
            if not server.get("enabled"):
                continue
            slug = f"mcp-{server['id']}"
            entries.append({
                "app_slug": slug,
                "app_name": server["name"],
                "kind": "mcp_http" if server.get("transport") in {"http", "sse"} else "mcp_stdio",
                "description": "Custom MCP server connected to ORX.",
                "source": "custom_mcp",
                "server": server,
                "catalog": {},
                "role_permissions": server.get("permissions") or {},
                "tools": _custom_server_tools(server),
            })
        # Internal ORX tools.
        internal_tools = self.internal.list_tools()
        entries.append({
            "app_slug": "orx-internal",
            "app_name": "ORX Internal",
            "kind": "internal",
            "description": "ORX internal Agent Mail, file leases, session logs, and ACE memory.",
            "source": "internal",
            "catalog": {},
            "role_permissions": {},
            "tools": internal_tools,
        })
        return entries

    def _find_tool(self, app_slug: str, tool_name: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        for entry in self._entries():
            if entry["app_slug"] != app_slug:
                continue
            for tool in entry["tools"]:
                if tool["name"] == tool_name:
                    return entry, tool
        return None, None

    def default_role(self, requested: str | None = None) -> str:
        if requested and (not self.roles or requested in self.roles):
            return requested
        if "cto" in self.roles:
            return "cto"
        return next(iter(self.roles), "cto")

    def permission_for(self, entry: dict[str, Any], role: str) -> str:
        perms = entry.get("role_permissions") or {}
        if isinstance(perms, dict) and role in perms:
            return str(perms[role])
        return "read"

    # ------------------------------------------------------------- meta tools
    def search_tools(self, query: str, *, app_slug: str = "", limit: int = 10, role: str = "cto") -> dict[str, Any]:
        terms = [part for part in re.split(r"[^a-z0-9]+", (query or "").lower()) if len(part) >= 2]
        ranked: list[dict[str, Any]] = []
        total = 0
        for entry in self._entries():
            if app_slug and entry["app_slug"] != app_slug:
                continue
            permission = self.permission_for(entry, role)
            for tool in entry["tools"]:
                total += 1
                name = tool["name"]
                description = tool.get("description") or ""
                haystack = f"{name} {description} {entry['app_name']} {entry['app_slug']}".lower()
                score = 1 if not terms else 0
                for term in terms:
                    if term == name.lower():
                        score += 14
                    elif name.lower().startswith(term):
                        score += 9
                    elif term in name.lower():
                        score += 7
                    elif term in entry["app_name"].lower():
                        score += 4
                    elif term in description.lower():
                        score += 3
                    elif term in haystack:
                        score += 1
                if score <= 0:
                    continue
                ranked.append({
                    "app_slug": entry["app_slug"],
                    "app_name": entry["app_name"],
                    "kind": entry["kind"],
                    "tool_name": name,
                    "description": description[:300],
                    "is_write": executor.is_write_tool(name, description),
                    "permission": permission,
                    "score": score,
                })
        ranked.sort(key=lambda item: (-item["score"], item["app_name"].lower(), item["tool_name"]))
        cap = max(1, min(int(limit or 10), 30))
        return {
            "query": query,
            "role": role,
            "total_tools": total,
            "matched": len(ranked),
            "tools": ranked[:cap],
        }

    def describe_tool(self, app_slug: str, tool_name: str, *, role: str = "cto") -> dict[str, Any]:
        entry, tool = self._find_tool(app_slug, tool_name)
        if entry is None or tool is None:
            return {"found": False, "error": f"Tool not found: {app_slug}.{tool_name}"}
        permission = self.permission_for(entry, role)
        write = executor.is_write_tool(tool_name, tool.get("description") or "")
        allowed = permission != "none" and not (permission == "read" and write)
        auth_type = (entry.get("catalog") or {}).get("auth_type") or (
            entry["connection"].get("auth_type") if entry.get("connection") else "none"
        )
        return {
            "found": True,
            "app_slug": app_slug,
            "app_name": entry["app_name"],
            "kind": entry["kind"],
            "tool_name": tool_name,
            "description": tool.get("description") or "",
            "inputSchema": tool.get("inputSchema") or {"type": "object", "properties": {}},
            "is_write": write,
            "auth_type": auth_type,
            "auth_connected": True,
            "role": role,
            "permission": permission,
            "allowed": allowed,
            "permission_reason": None if allowed else ("role has no access to this app" if permission == "none" else "role has read-only access; this tool mutates data"),
        }

    async def _call_custom_mcp(self, server: dict[str, Any], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        def open_map(value: Any) -> dict[str, str]:
            if not isinstance(value, dict):
                return {}
            result: dict[str, str] = {}
            for key, sealed in value.items():
                try:
                    result[str(key)] = self.box.decrypt(str(sealed)) if str(sealed).startswith("orx1:") else str(sealed)
                except ValueError:
                    result[str(key)] = ""
            return result
        probe_config = {
            "transport": "http" if server.get("transport") in {"http", "sse"} else "stdio",
            "command": server.get("command"),
            "args": server.get("args") or [],
            "url": server.get("url"),
            "env": open_map(server.get("env")),
            "headers": open_map(server.get("headers")),
        }
        started = time.monotonic()
        try:
            if probe_config["transport"] == "http":
                result = await executor._call_mcp_http(probe_config, tool_name, arguments)
            else:
                result = await executor._call_mcp_stdio(probe_config, tool_name, arguments)
            return {
                "ok": not bool(result.get("isError")),
                "status_code": None,
                "data": result,
                "error": "Tool returned an error" if result.get("isError") else None,
                "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False, "status_code": None, "data": None,
                "error": str(exc)[:300], "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
            }

    async def call_tool(
        self, app_slug: str, tool_name: str, arguments: dict[str, Any], *,
        role: str = "cto", agent_name: str = "agent", direct: bool = False,
    ) -> dict[str, Any]:
        started = time.monotonic()
        if direct and "__" in app_slug and app_slug not in {entry["app_slug"] for entry in self._entries()}:
            prefix, _, rest = app_slug.partition("__")
            app_slug, tool_name = prefix, rest
        if app_slug in META_TOOL_NAMES:
            meta = await self._call_meta(app_slug, arguments, role=role, agent_name=agent_name)
            return meta
        entry, tool = self._find_tool(app_slug, tool_name)
        if entry is None or tool is None:
            result = {"ok": False, "error": f"Tool not found: {app_slug}.{tool_name}", "status_code": None, "data": None}
        else:
            permission = self.permission_for(entry, role)
            write = executor.is_write_tool(tool_name, tool.get("description") or "")
            if permission == "none":
                result = {"ok": False, "error": f"Permission denied: role '{role}' has no access to {app_slug}", "status_code": 403, "data": None}
            elif permission == "read" and write:
                result = {"ok": False, "error": f"Permission denied: role '{role}' has read-only access to {app_slug}; '{tool_name}' writes data", "status_code": 403, "data": None}
            elif entry["source"] == "internal":
                try:
                    payload = self.internal.call_tool(tool_name, arguments)
                    result = {"ok": True, "status_code": 200, "data": payload, "error": None}
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "status_code": 400, "data": None, "error": str(exc)[:300]}
            elif entry["source"] == "custom_mcp":
                result = await self._call_custom_mcp(entry["server"], tool_name, arguments)
            else:
                connection = entry["connection"]
                credentials = executor.open_credentials(self.box, str(connection.get("encrypted_credentials") or ""))
                result = await executor.execute_tool(entry["catalog"], credentials, tool_name, arguments)
        duration = max(0, int((time.monotonic() - started) * 1000))
        result["duration_ms"] = int(result.get("duration_ms") or duration)
        status = "ok" if result.get("ok") else ("denied" if result.get("status_code") == 403 else "error")
        try:
            self.db.audit(
                "integrations.mcp_tool_called", actor=agent_name or "agent",
                target=f"{app_slug}.{tool_name}",
                detail={
                    "app_slug": app_slug, "tool_name": tool_name, "agent_name": agent_name,
                    "role": role, "duration_ms": result["duration_ms"], "status": status,
                    "ok": bool(result.get("ok")),
                },
            )
        except Exception:  # noqa: BLE001 - telemetry must never fail a tool call
            pass
        return result

    async def _call_meta(self, name: str, arguments: dict[str, Any], *, role: str, agent_name: str) -> dict[str, Any]:
        args = dict(arguments or {})
        if name == "orx_search_tools":
            payload = self.search_tools(
                str(args.get("query") or ""),
                app_slug=str(args.get("app_slug") or ""),
                limit=int(args.get("limit") or 10),
                role=role,
            )
            return {"ok": True, "status_code": 200, "data": payload, "error": None}
        if name == "orx_describe_tool":
            payload = self.describe_tool(str(args.get("app_slug") or ""), str(args.get("tool_name") or ""), role=role)
            return {"ok": bool(payload.get("found")), "status_code": 200 if payload.get("found") else 404, "data": payload, "error": payload.get("error")}
        if name == "orx_call_tool":
            return await self.call_tool(
                str(args.get("app_slug") or ""),
                str(args.get("tool_name") or ""),
                args.get("arguments") if isinstance(args.get("arguments"), dict) else {},
                role=role, agent_name=agent_name,
            )
        return {"ok": False, "status_code": 400, "data": None, "error": f"Unknown meta tool: {name}"}

    # ------------------------------------------------------------- direct mode
    def direct_tools(self, apps: list[str] | None = None) -> list[dict[str, Any]]:
        wanted = {slug.strip().lower() for slug in (apps or []) if slug.strip()}
        tools: list[dict[str, Any]] = []
        for entry in self._entries():
            if wanted and entry["app_slug"] not in wanted:
                continue
            for tool in entry["tools"]:
                tools.append({
                    "name": f"{entry['app_slug']}__{tool['name']}",
                    "description": f"[{entry['app_name']}] {tool.get('description') or ''}".strip(),
                    "inputSchema": tool.get("inputSchema") or {"type": "object", "properties": {}},
                })
        return tools

    def list_tools(self, *, mode: str = "progressive", apps: list[str] | None = None) -> list[dict[str, Any]]:
        if mode == "direct":
            return self.direct_tools(apps)
        return [dict(tool) for tool in META_TOOLS]

    # --------------------------------------------------------------- JSON-RPC
    async def handle_jsonrpc(
        self, request: dict[str, Any], *, role: str | None = None, agent_name: str = "generic-mcp-client",
        mode: str = "progressive", apps: list[str] | None = None,
    ) -> dict[str, Any] | None:
        method = request.get("method")
        request_id = request.get("id")
        if request_id is None:
            return None  # notification (e.g. notifications/initialized)
        params = request.get("params") or {}
        resolved_role = self.default_role(role)
        try:
            if method == "initialize":
                requested = str(params.get("protocolVersion") or "")
                version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                return {
                    "jsonrpc": "2.0", "id": request_id,
                    "result": {
                        "protocolVersion": version,
                        "serverInfo": self.server_info,
                        "instructions": self.instructions,
                        "capabilities": {"tools": {"listChanged": False}},
                    },
                }
            if method == "ping":
                return {"jsonrpc": "2.0", "id": request_id, "result": {}}
            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": self.list_tools(mode=mode, apps=apps)}}
            if method == "tools/call":
                tool_name = str(params.get("name") or "")
                arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if tool_name in META_TOOL_NAMES:
                    result = await self._call_meta(tool_name, arguments, role=resolved_role, agent_name=agent_name)
                elif mode == "direct" and "__" in tool_name:
                    prefix, _, rest = tool_name.partition("__")
                    result = await self.call_tool(prefix, rest, arguments, role=resolved_role, agent_name=agent_name, direct=True)
                else:
                    result = await self.call_tool(tool_name, "", arguments, role=resolved_role, agent_name=agent_name)
                text = json.dumps(result.get("data") if result.get("ok") else {"error": result.get("error")}, ensure_ascii=False, default=str)
                return {
                    "jsonrpc": "2.0", "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": text[:16000]}],
                        "isError": not bool(result.get("ok")),
                        "structuredContent": result,
                    },
                }
            return {
                "jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:  # noqa: BLE001 - JSON-RPC error envelope
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0", "id": request_id,
                    "result": {"content": [{"type": "text", "text": str(exc)[:2000]}], "isError": True},
                }
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": str(exc)}}

    async def handle_payload(
        self, payload: Any, *, role: str | None = None, agent_name: str = "generic-mcp-client",
        mode: str = "progressive", apps: list[str] | None = None,
    ) -> Any:
        if isinstance(payload, list):
            responses = [
                await self.handle_jsonrpc(item, role=role, agent_name=agent_name, mode=mode, apps=apps)
                for item in payload if isinstance(item, dict)
            ]
            return [item for item in responses if item is not None]
        if not isinstance(payload, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        return await self.handle_jsonrpc(payload, role=role, agent_name=agent_name, mode=mode, apps=apps)


def gateway_info_payload(
    db: Any,
    box: Any,
    base_url: str,
    masked_key: str,
    roles: dict[str, Any] | None = None,
    *,
    display_key: str | None = None,
) -> dict[str, Any]:
    """Summary + copyable MCP configs for popular coding agents."""
    from forgecorp.routing import provider_catalog  # local import avoids cycles

    connections = db.list_connections()
    enabled = [item for item in connections if item.get("enabled")]
    tool_count = sum(len(item.get("discovered_tools") or []) for item in enabled)
    mcp_url = f"{base_url.rstrip('/')}/mcp"
    key_text = display_key if display_key else masked_key
    key_revealed = bool(display_key and display_key != masked_key)
    auth_header = f"Authorization: Bearer {key_text}"
    snippets: list[dict[str, Any]] = [
        {
            "slug": "claude-code", "name": "Claude Code", "ui": "CLI",
            "config": (
                f'claude mcp add --transport http orx-gateway {mcp_url} \\\n'
                f'  --header "{auth_header}"\n\n'
                f'# or in .mcp.json\n'
                f'{{"mcpServers":{{"orx-gateway":{{"type":"http","url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}}}}}}}}'
            ),
            "docs_url": "https://docs.anthropic.com/en/docs/claude-code/mcp",
        },
        {
            "slug": "codex", "name": "Codex CLI", "ui": "CLI",
            "config": (
                f'# ~/.codex/config.toml\n'
                f'[mcp_servers.orx]\n'
                f'url = "{mcp_url}"\n'
                f'http_headers = {{ Authorization = "Bearer {key_text}" }}'
            ),
            "docs_url": "https://github.com/openai/codex",
        },
        {
            "slug": "opencode", "name": "OpenCode", "ui": "CLI",
            "config": (
                f'// opencode.json\n'
                f'{{"mcp":{{"orx":{{"type":"remote","url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}},"enabled":true}}}}}}'
            ),
            "docs_url": "https://opencode.ai/docs/mcp-servers/",
        },
        {
            "slug": "cursor", "name": "Cursor", "ui": "IDE",
            "config": (
                f'// .cursor/mcp.json\n'
                f'{{"mcpServers":{{"orx":{{"url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}}}}}}}}'
            ),
            "docs_url": "https://docs.cursor.com/context/model-context-protocol",
        },
        {
            "slug": "cline", "name": "Cline", "ui": "VS Code",
            "config": (
                f'{{"mcpServers":{{"orx":{{"type":"streamableHttp","url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}}}}}}}}'
            ),
            "docs_url": "https://docs.cline.bot/mcp/overview",
        },
        {
            "slug": "roo-code", "name": "Roo Code", "ui": "VS Code",
            "config": (
                f'{{"mcpServers":{{"orx":{{"type":"streamable-http","url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}}}}}}}}'
            ),
            "docs_url": "https://docs.roocode.com/features/mcp/using-mcp-in-roo",
        },
        {
            "slug": "windsurf", "name": "Windsurf", "ui": "IDE",
            "config": (
                f'// ~/.codeium/windsurf/mcp_config.json\n'
                f'{{"mcpServers":{{"orx":{{"serverUrl":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}}}}}}}}'
            ),
            "docs_url": "https://docs.windsurf.com/windsurf/mcp",
        },
        {
            "slug": "generic-openai", "name": "Generic MCP Client", "ui": "MCP",
            "config": (
                f'{{"mcpServers":{{"orx":{{"type":"http","url":"{mcp_url}",'
                f'"headers":{{"Authorization":"Bearer {key_text}"}},'
                f'"x-api-key":"{key_text}"}}}}}}'
            ),
            "docs_url": "https://modelcontextprotocol.io/specification",
        },
    ]
    return {
        "mcp_url": mcp_url,
        "auth_headers": ["Authorization: Bearer <orx_unified_key>", "X-API-Key: <orx_unified_key>"],
        "masked_key": masked_key,
        "key_revealed": key_revealed,
        "mode": "progressive",
        "meta_tools": [tool["name"] for tool in META_TOOLS],
        "connected_apps": len(enabled),
        "connected_tools": tool_count,
        "connections": [
            {
                "slug": item["slug"], "name": item["name"], "kind": item.get("kind"),
                "enabled": bool(item.get("enabled")), "status": item.get("status"),
                "tool_count": len(item.get("discovered_tools") or []),
            }
            for item in connections
        ],
        "snippets": snippets,
        "connected_agents": [agent["slug"] for agent in provider_catalog.CODING_AGENTS][:6],
        "active_agents": db.list_agent_connections(),
        "timestamp": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
