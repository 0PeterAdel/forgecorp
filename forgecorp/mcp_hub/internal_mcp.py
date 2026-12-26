"""Internal MCP server exposing ForgeCorp tools over JSON-RPC stdio.

Tools: ``agent_mail``, ``file_lease``, ``session_read``, ``memory``.
All tool outputs are redacted and trimmed to 20 KiB.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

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


class InternalMCP:
    """Stateless JSON-RPC handler backed by SQLite."""

    def __init__(self, db: Database, *, ace: ACEMemory | None = None) -> None:
        self.db = db
        self.ace = ace or ACEMemory(db)
        self.server_info = {"name": "forgecorp-internal", "version": "1.0.0"}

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
                result: Any = {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": self.server_info,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecorp-internal-mcp")
    parser.add_argument("--db", default=".forgecorp/forgecorp.db")
    args = parser.parse_args(argv)
    run_stdio(args.db)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
