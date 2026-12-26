"""Internal MCP server exposing ForgeCorp tools over JSON-RPC stdio.

Tools: ``agent_mail``, ``file_lease``, ``session_read``, ``memory``.
All tool outputs are redacted and trimmed to 20 KiB.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from forgecorp.core.contract import session_read as read_session_page
from forgecorp.core.db import Database
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.ladder import load_roles
from forgecorp.routing.schema_norm import flatten_json_schema, truncate_tool_output

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "agent_mail",
        "description": "Send and read threaded Agent Mail between role personas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["send", "inbox", "search", "mark_read"]},
                "sender": {"type": "string"},
                "recipient": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "thread_id": {"type": "string"},
                "task_id": {"type": "string"},
                "unread_only": {"type": "boolean"},
                "query": {"type": "string"},
                "mail_id": {"type": "integer"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "file_lease",
        "description": "Acquire, release, or check advisory TTL file leases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["acquire", "release", "check", "list"]},
                "path_glob": {"type": "string"},
                "owner_agent": {"type": "string"},
                "task_id": {"type": "string"},
                "branch": {"type": "string"},
                "ttl_seconds": {"type": "integer"},
                "lease_id": {"type": "integer"},
                "path": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "session_read",
        "description": "Read raw session logs in deterministic pages (<= 8,000 chars).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "page": {"type": "integer"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "memory",
        "description": "Read and update ACE role playbooks (helpful/harmful rules).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add_rule", "reflect", "playbook"]},
                "role": {"type": "string"},
                "rule": {"type": "string"},
                "tag": {"type": "string", "enum": ["helpful", "harmful", "neutral"]},
                "outcome": {"type": "string", "enum": ["success", "failure"]},
                "error_tail": {"type": "string"},
                "rules_applied": {"type": "array", "items": {"type": "integer"}},
                "insight": {"type": "string"},
            },
            "required": ["action", "role"],
        },
    },
]


SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


class InternalMCP:
    """Stateless JSON-RPC handler backed by SQLite."""

    def __init__(self, db: Database, *, ace: ACEMemory | None = None) -> None:
        self.db = db
        self.ace = ace or ACEMemory(db)
        self.server_info = {"name": "forgecorp-internal", "version": "1.0.0"}
        self.instructions = (
            "ForgeCorp internal tools: agent_mail for role messages, file_lease for advisory "
            "TTL path leases, session_read for paged raw session logs, memory for ACE playbooks."
        )

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {**tool, "inputSchema": flatten_json_schema(tool["inputSchema"])}
            for tool in TOOL_SPECS
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        if name == "agent_mail":
            return self._agent_mail(args)
        if name == "file_lease":
            return self._file_lease(args)
        if name == "session_read":
            return self._session_read(args)
        if name == "memory":
            return self._memory(args)
        raise ValueError(f"Unknown tool: {name}")

    def _agent_mail(self, args: dict[str, Any]) -> dict[str, Any]:
        action = args.get("action")
        if action == "send":
            mail_id = self.db.send_mail(
                str(args["sender"]),
                str(args["recipient"]),
                str(args.get("subject", "message")),
                str(args.get("body", "")),
                thread_id=args.get("thread_id"),
                task_id=args.get("task_id"),
            )
            return {"mail_id": mail_id, "sent": True}
        if action == "inbox":
            return {
                "messages": self.db.fetch_inbox(
                    str(args["recipient"]),
                    unread_only=bool(args.get("unread_only", False)),
                    limit=int(args.get("limit", 50)),
                )
            }
        if action == "search":
            return {"messages": self.db.search_mail(str(args["query"]), limit=int(args.get("limit", 20)))}
        if action == "mark_read":
            self.db.mark_mail_read(int(args["mail_id"]))
            return {"marked": True, "mail_id": int(args["mail_id"])}
        raise ValueError(f"Unknown agent_mail action: {action}")

    def _file_lease(self, args: dict[str, Any]) -> dict[str, Any]:
        action = args.get("action")
        if action == "acquire":
            lease_id = self.db.acquire_lease(
                str(args["path_glob"]),
                str(args["owner_agent"]),
                task_id=args.get("task_id"),
                branch=args.get("branch"),
                ttl_seconds=int(args.get("ttl_seconds", 1800)),
            )
            return {"granted": lease_id is not None, "lease_id": lease_id}
        if action == "release":
            released = self.db.release_lease(int(args["lease_id"]))
            return {"released": released}
        if action == "check":
            conflicts = self.db.check_lease_conflict(str(args["path"]), str(args["owner_agent"]))
            return {"conflict": bool(conflicts), "leases": conflicts}
        if action == "list":
            return {
                "leases": self.db.active_leases(
                    owner_agent=args.get("owner_agent"), task_id=args.get("task_id")
                )
            }
        raise ValueError(f"Unknown file_lease action: {action}")

    def _session_read(self, args: dict[str, Any]) -> dict[str, Any]:
        page = read_session_page(
            self.db, str(args["session_id"]), page=int(args.get("page", 1))
        )
        return page

    def _memory(self, args: dict[str, Any]) -> dict[str, Any]:
        action = args.get("action")
        role = str(args["role"])
        if action == "list":
            rules = self.ace.list_rules(role)
            return {
                "rules": [
                    {"id": r.id, "rule": r.rule, "tag": r.tag, "score": r.score, "active": r.active}
                    for r in rules
                ]
            }
        if action == "add_rule":
            rule_id = self.ace.add_rule(
                role, str(args["rule"]), tag=str(args.get("tag", "neutral")),
                source="mcp.internal",
            )
            return {"rule_id": rule_id}
        if action == "reflect":
            return self.ace.reflect(
                role,
                outcome=str(args["outcome"]),
                error_tail=str(args.get("error_tail", "")),
                rules_applied=args.get("rules_applied") or [],
                insight=args.get("insight"),
                source="mcp.internal",
            )
        if action == "playbook":
            text = self.ace.playbook_text(role)
            return {"role": role, "playbook": text}
        raise ValueError(f"Unknown memory action: {action}")

    # ------------------------------------------------------------- JSON-RPC
    def handle_jsonrpc(self, request: dict[str, Any]) -> dict[str, Any] | None:
        method = request.get("method")
        request_id = request.get("id")
        if request_id is None:
            return None  # notification
        params = request.get("params") or {}
        try:
            if method == "initialize":
                requested = str(params.get("protocolVersion") or "")
                version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                result: Any = {
                    "protocolVersion": version,
                    "serverInfo": self.server_info,
                    "instructions": self.instructions,
                    "capabilities": {"tools": {"listChanged": False}},
                }
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                tool_name = params.get("name")
                payload = self.call_tool(str(tool_name), params.get("arguments") or {})
                text = truncate_tool_output(json.dumps(payload, ensure_ascii=False, default=str))
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            elif method == "ping":
                result = {}
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:  # noqa: BLE001 - JSON-RPC error envelope
            message = str(exc)
            if method == "tools/call":
                text = truncate_tool_output(message)
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": True},
                }
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": message}}


def run_stdio(db_path: str | Path) -> None:
    server = InternalMCP(Database(db_path))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response: dict[str, Any] | None = {
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
        else:
            response = server.handle_jsonrpc(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


async def _sse_stream(endpoint: str, *, keepalive: float = 15.0):
    """Legacy HTTP+SSE endpoint event stream (MCP 2024-11-05 compatible)."""
    yield f"event: endpoint\ndata: {endpoint}\n\n"
    while True:
        await asyncio.sleep(keepalive)
        yield ": ping\n\n"


def create_mcp_router(
    db: Database,
    *,
    token: str | None = None,
    path: str = "/mcp",
    sse_path: str = "/sse",
    messages_path: str = "/messages",
) -> APIRouter:
    """Streamable HTTP + legacy SSE transport for the internal MCP server.

    - ``POST /mcp`` accepts a JSON-RPC request (or batch). Notifications return 202.
    - ``GET /mcp`` opens an SSE stream when a client asks for ``text/event-stream``.
    - ``GET /sse`` + ``POST /messages`` provide the 2024-11-05 HTTP+SSE fallback.
    - Optional bearer token (``Authorization: Bearer ...`` or ``?token=``).
    """
    server = InternalMCP(db)
    expected_token = token if token is not None else os.environ.get("FORGECORP_MCP_TOKEN", "")
    router = APIRouter()

    def _authorized(request: Request) -> bool:
        if not expected_token:
            return True
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer ") and header[7:].strip() == expected_token:
            return True
        return request.query_params.get("token") == expected_token

    def _unauthorized() -> JSONResponse:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Unauthorized"}},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    def _handle_payload(payload: Any) -> Any:
        if isinstance(payload, list):
            responses = [server.handle_jsonrpc(item) for item in payload if isinstance(item, dict)]
            return [item for item in responses if item is not None]
        if not isinstance(payload, dict):
            return {
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }
        return server.handle_jsonrpc(payload)

    async def _respond(request: Request) -> Response:
        if not _authorized(request):
            return _unauthorized()
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001 - malformed JSON body
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )
        result = _handle_payload(payload)
        if result is None:
            return Response(status_code=202)
        if result == []:
            return Response(status_code=202)
        accept = request.headers.get("accept", "")
        if "text/event-stream" in accept and "application/json" not in accept:
            body = json.dumps(result, ensure_ascii=False)
            return StreamingResponse(
                iter([f"event: message\ndata: {body}\n\n"]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Mcp-Session-Id": uuid.uuid4().hex},
            )
        return JSONResponse(result, headers={"Mcp-Session-Id": uuid.uuid4().hex})

    @router.post(path)
    async def mcp_post(request: Request) -> Response:
        return await _respond(request)

    @router.get(path)
    async def mcp_get(request: Request) -> Response:
        if not _authorized(request):
            return _unauthorized()
        return StreamingResponse(
            _sse_stream(path),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    @router.get(sse_path)
    async def sse_get(request: Request) -> Response:
        if not _authorized(request):
            return _unauthorized()
        session_id = uuid.uuid4().hex
        return StreamingResponse(
            _sse_stream(f"{messages_path}?session_id={session_id}"),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    @router.post(messages_path)
    async def messages_post(request: Request) -> Response:
        return await _respond(request)

    return router


def create_mcp_http_app(db_path: str | Path | None = None, *, token: str | None = None) -> FastAPI:
    resolved = db_path or os.environ.get("FORGECORP_DB_PATH", ".forgecorp/forgecorp.db")
    app = FastAPI(title="ForgeCorp Internal MCP", version="1.0.0")
    app.include_router(create_mcp_router(Database(resolved), token=token))
    app.state.mcp = InternalMCP(Database(resolved))

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "service": "forgecorp-internal-mcp"}

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecorp-internal-mcp")
    parser.add_argument("--db", default=".forgecorp/forgecorp.db")
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP/SSE instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token", default=os.environ.get("FORGECORP_MCP_TOKEN", ""))
    args = parser.parse_args(argv)
    if args.http:
        import uvicorn

        uvicorn.run(create_mcp_http_app(args.db, token=args.token), host=args.host, port=args.port, log_level="info")
        return 0
    run_stdio(args.db)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
