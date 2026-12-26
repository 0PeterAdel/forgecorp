#!/usr/bin/env python3
"""Deterministic fake ACP harness used by offline tests.

Implements ACP stdio JSON-RPC (initialize, session/new, session/prompt,
session/update notifications, session/request_permission, and
account/rateLimits/read) with configurable behaviors that simulate real
harness outcomes: completion, quota exhaustion mid-task, flaky verification,
soft denial, and permission handling.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def notify_update(session_id: str, update: dict) -> None:
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session_id, "update": update}})


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def append_line(directory: Path, filename: str, obj: dict) -> None:
    target = directory / filename
    target.write_text(
        (target.read_text(encoding="utf-8") if target.exists() else "")
        + json.dumps(obj, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="fake")
    parser.add_argument("--behavior", default="complete")
    args = parser.parse_args()

    sessions: dict[str, Path] = {}
    waiting: tuple[object, str, Path, str] | None = None

    def finish_prompt(prompt_id: object, sid: str, cwd: Path, behavior: str, permission: dict | None = None) -> None:
        state = cwd / ".forgecorp"
        state.mkdir(parents=True, exist_ok=True)
        env_snapshot = {
            key: os.environ.get(key, "")
            for key in ("OPENAI_API_KEY", "GEMINI_API_KEY", "FREELLMAPI_API_KEY", "FORGECORP_AGENT_SESSION")
        }
        (state / f"agent_env_{args.name}.json").write_text(json.dumps(env_snapshot), encoding="utf-8")

        if permission is not None:
            (state / f"permission_response_{args.name}.json").write_text(
                json.dumps(permission), encoding="utf-8"
            )
            outcome = (permission.get("result") or {}).get("outcome") or {}
            if outcome.get("optionId") != "allow_once":
                notify_update(sid, {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "permission rejected"},
                })
                send({"jsonrpc": "2.0", "id": prompt_id, "result": {"stopReason": "end_turn"}})
                return

        if behavior == "partial_then_quota":
            write_file(cwd / "hello.py", BROKEN)
            notify_update(sid, {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "wrote partial hello.py before quota wall"},
            })
            send({
                "jsonrpc": "2.0",
                "id": prompt_id,
                "error": {"code": -32000, "message": "HTTP 429 quota exhausted, retry after 120"},
            })
            return

        if behavior == "always_quota":
            send({
                "jsonrpc": "2.0",
                "id": prompt_id,
                "error": {"code": -32000, "message": "429 rate limit: quota exhausted"},
            })
            return

        if behavior == "soft_deny":
            sys.stderr.write("Tool write_file denied by permission policy\n")
            sys.stderr.flush()
            notify_update(sid, {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "tool was denied"},
            })
            send({"jsonrpc": "2.0", "id": prompt_id, "result": {"stopReason": "end_turn"}})
            return

        if behavior == "broken":
            write_file(cwd / "hello.py", BROKEN)
        elif behavior == "flaky":
            counter = state / "flaky_counter.txt"
            count = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
            counter.write_text(str(count + 1), encoding="utf-8")
            write_file(cwd / "hello.py", FIXED if count >= 1 else BROKEN)
        else:  # complete
            write_file(cwd / "hello.py", FIXED)
            write_file(cwd / "docs" / "design.md", "# Design\n\nGenerated design notes for acceptance verification.\n")

        notify_update(sid, {
            "sessionUpdate": "tool_call",
            "toolCallId": "call-1",
            "title": "write_file",
            "status": "in_progress",
        })
        notify_update(sid, {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": f"{args.name} updated hello.py"},
        })
        send({"jsonrpc": "2.0", "id": prompt_id, "result": {"stopReason": "end_turn"}})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        if "method" not in message:
            if waiting is not None:
                prompt_id, sid, cwd, behavior = waiting
                waiting = None
                finish_prompt(prompt_id, sid, cwd, behavior, permission=message)
            continue

        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}
        if request_id is None:
            continue

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"protocolVersion": 1, "agentInfo": {"name": args.name, "version": "1.0"}},
            })
        elif method == "session/new":
            session_id = f"sess-{args.name}-{len(sessions) + 1}"
            sessions[session_id] = Path(params.get("cwd") or ".").resolve()
            send({"jsonrpc": "2.0", "id": request_id, "result": {"sessionId": session_id}})
        elif method == "account/rateLimits/read":
            remaining = 0 if args.behavior in ("always_quota", "quota") else 100
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"rateLimits": {"remaining": remaining, "limit": 100}},
            })
        elif method == "session/prompt":
            session_id = params.get("sessionId")
            cwd = sessions[session_id]
            state = cwd / ".forgecorp"
            state.mkdir(parents=True, exist_ok=True)
            prompt_text = "".join(
                part.get("text", "") for part in params.get("prompt", []) if part.get("type") == "text"
            )
            append_line(
                state,
                f"prompts_{args.name}.jsonl",
                {
                    "prompt": prompt_text,
                    "task_contract_present": (state / "task_contract.json").exists(),
                    "recovery_present": (state / "recovery.md").exists(),
                },
            )
            if args.behavior in ("complete", "flaky"):
                send({
                    "jsonrpc": "2.0",
                    "id": "perm-1",
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": session_id,
                        "toolCall": {"toolCallId": "call-1", "title": "write_file", "kind": "edit"},
                        "options": [
                            {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                            {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
                        ],
                    },
                })
                waiting = (request_id, session_id, cwd, args.behavior)
            else:
                finish_prompt(request_id, session_id, cwd, args.behavior)
        else:
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"unknown method {method}"},
            })
    return 0


if __name__ == "__main__":
    sys.exit(main())
