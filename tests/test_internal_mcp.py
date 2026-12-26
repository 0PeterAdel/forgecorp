"""Tests for the internal MCP JSON-RPC server and its tools."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from forgecorp.core.db import Database
from forgecorp.mcp_hub.internal_mcp import InternalMCP


def rpc(server: InternalMCP, method: str, params: dict | None = None, request_id: int = 1) -> dict:
    response = server.handle_jsonrpc({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
    assert response is not None
    assert response["id"] == request_id
    return response


def call(server: InternalMCP, name: str, arguments: dict) -> dict:
    response = rpc(server, "tools/call", {"name": name, "arguments": arguments})
    assert "result" in response, response
    result = response["result"]
    payload = json.loads(result["content"][0]["text"]) if not result.get("isError") else result["content"][0]["text"]
    return {"isError": result.get("isError", False), "payload": payload}


def test_initialize_and_tools_list(tmp_path: Path) -> None:
    server = InternalMCP(Database(tmp_path / "mcp.db"))
    init = rpc(server, "initialize")
    assert init["result"]["serverInfo"]["name"] == "forgecorp-internal"
    tools = rpc(server, "tools/list")["result"]["tools"]
    names = [tool["name"] for tool in tools]
    assert names == ["agent_mail", "file_lease", "session_read", "memory"]
    for tool in tools:
        assert "anyOf" not in json.dumps(tool["inputSchema"])
    assert rpc(server, "ping")["result"] == {}
    unknown = rpc(server, "does/not/exist")
    assert unknown["error"]["code"] == -32601
    # Notifications produce no response.
    assert server.handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_agent_mail_and_lease_tools(tmp_path: Path) -> None:
    db = Database(tmp_path / "mcp.db")
    server = InternalMCP(db)

    sent = call(server, "agent_mail", {
        "action": "send", "sender": "@CTO", "recipient": "@Backend",
        "subject": "Contract", "body": "Implement the API", "task_id": "T-1",
    })
    assert sent["isError"] is False and sent["payload"]["sent"] is True

    inbox = call(server, "agent_mail", {"action": "inbox", "recipient": "backend", "unread_only": True})
    assert inbox["payload"]["messages"][0]["subject"] == "Contract"
    mail_id = inbox["payload"]["messages"][0]["id"]
    call(server, "agent_mail", {"action": "mark_read", "mail_id": mail_id})
    inbox2 = call(server, "agent_mail", {"action": "inbox", "recipient": "backend", "unread_only": True})
    assert inbox2["payload"]["messages"] == []
    found = call(server, "agent_mail", {"action": "search", "query": "Implement"})
    assert found["payload"]["messages"]

    backend_lease = call(server, "file_lease", {
        "action": "acquire", "path_glob": "src/api/**", "owner_agent": "backend", "ttl_seconds": 60,
    })
    assert backend_lease["payload"]["granted"] is True
    conflict = call(server, "file_lease", {
        "action": "acquire", "path_glob": "src/api/users.py", "owner_agent": "frontend",
    })
    assert conflict["payload"]["granted"] is False
    check = call(server, "file_lease", {
        "action": "check", "path": "src/api/users.py", "owner_agent": "frontend",
    })
    assert check["payload"]["conflict"] is True
    released = call(server, "file_lease", {"action": "release", "lease_id": backend_lease["payload"]["lease_id"]})
    assert released["payload"]["released"] is True
    listed = call(server, "file_lease", {"action": "list"})
    assert listed["payload"]["leases"] == []


def test_session_read_and_memory_tools(tmp_path: Path) -> None:
    db = Database(tmp_path / "mcp.db")
    server = InternalMCP(db)
    db.create_session("sess-1", task_id="T-1")
    for index in range(80):
        db.append_session_event("sess-1", "tool", {"index": index, "text": "x" * 150})
    db.append_session_event("sess-1", "leak", "Bearer topsecretvalue123456789")

    first = call(server, "session_read", {"session_id": "sess-1", "page": 1})
    assert first["payload"]["total_pages"] >= 2
    assert len(first["payload"]["content"]) <= 8000
    assert "topsecretvalue123456789" not in first["payload"]["content"]
    last = call(server, "session_read", {"session_id": "sess-1", "page": first["payload"]["total_pages"]})
    assert "topsecretvalue123456789" not in last["payload"]["content"]

    added = call(server, "memory", {"action": "add_rule", "role": "backend", "rule": "Run tests first", "tag": "neutral"})
    rule_id = added["payload"]["rule_id"]
    reflected = call(server, "memory", {
        "action": "reflect", "role": "backend", "outcome": "failure",
        "error_tail": "pytest failed assert 1 == 2", "rules_applied": [rule_id],
    })
    assert reflected["payload"]["tagged"][0]["tag"] == "harmful"
    listed = call(server, "memory", {"action": "list", "role": "backend"})
    assert {rule["rule"] for rule in listed["payload"]["rules"]} >= {"Run tests first"}
    playbook = call(server, "memory", {"action": "playbook", "role": "backend"})
    assert "ACE Playbook for backend" in playbook["payload"]["playbook"]

    error_call = call(server, "agent_mail", {"action": "explode"})
    assert error_call["isError"] is True
    unknown_tool = call(server, "no_such_tool", {})
    assert unknown_tool["isError"] is True


def test_stdio_server_subprocess(tmp_path: Path) -> None:
    db_path = tmp_path / "stdio.db"
    Database(db_path)
    proc = subprocess.run(
        [sys.executable, "-m", "forgecorp.mcp_hub.internal_mcp", "--db", str(db_path)],
        input=(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n" +
            json.dumps({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "agent_mail", "arguments": {
                    "action": "send", "sender": "cto", "recipient": "qa", "subject": "Verify", "body": "Run pytest",
                }},
            }) + "\n"
        ),
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
    assert lines[0]["id"] == 1 and lines[0]["result"]["serverInfo"]["name"] == "forgecorp-internal"
    assert lines[1]["id"] == 2 and lines[1]["result"]["isError"] is False
    assert "sent" in lines[1]["result"]["content"][0]["text"]
