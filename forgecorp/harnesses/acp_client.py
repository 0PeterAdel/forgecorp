"""Unified ACP (Agent Client Protocol) JSON-RPC stdio client.

Supported harness commands (all official binaries, no OAuth scraping):
- ``opencode acp`` (OpenCode + FreeLLMAPI)
- ``codex-acp`` (OpenAI Codex CLI, supports ``account/rateLimits/read``)
- ``agy acp`` (Google Antigravity CLI; explicit ``permissions.allow`` config)
- ``claude-agent-acp`` (optional Claude Code adapter)

Each prompt runs in a fresh subprocess (Ralph Wiggum pattern). Real provider
keys are never placed in the subprocess environment; only dummy ``fc-local-*``
tokens are passed.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from forgecorp.routing.secret_proxy import build_agent_env, redact_secrets

ACP_PROTOCOL_VERSION = 1
QUOTA_MARKERS = ("429", "quota", "rate limit", "rate_limit", "resource_exhausted", "too many requests", "exhausted")
DENIAL_MARKERS = ("denied", "not permitted", "permission denied", "not allowed", "soft-deny", "soft deny")


class ACPError(RuntimeError):
    """Base error for ACP transport and protocol failures."""


class HarnessQuotaExhausted(ACPError):
    """The harness or its provider hit a 429/quota wall; hand off to the next harness."""

    def __init__(self, harness: str, message: str, retry_after: int | None = None) -> None:
        self.harness = harness
        self.retry_after = retry_after
        super().__init__(f"harness {harness} quota exhausted: {message}")


class HarnessSoftDenied(ACPError):
    """agy-style soft denial: exit 0 but a tool was not approved."""

    def __init__(self, harness: str, message: str) -> None:
        self.harness = harness
        super().__init__(f"harness {harness} soft-denied a tool: {message}")


@dataclass(slots=True)
class HarnessSpec:
    name: str
    command: list[str]
    permissions_allow: list[str] = field(default_factory=list)
    permission_policy: str = "allow"  # "allow" | "deny_unlisted"
    env: dict[str, str] = field(default_factory=dict)
    prompt_timeout: float = 900.0
    request_timeout: float = 60.0
    extra_args: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PromptOutcome:
    stop_reason: str
    text: str
    tool_events: list[dict[str, Any]]
    stderr: str
    rate_limits: dict[str, Any] | None = None
    permission_decisions: list[dict[str, Any]] = field(default_factory=list)


def agy_permission_config(allow: list[str]) -> dict[str, Any]:
    """Explicit ``permissions.allow`` config for agy.

    agy soft-denies unapproved tools with exit 0, so the allow list is written
    to a config file and the stderr is checked after every prompt.
    """
    return {"permissions": {"allow": list(allow), "deny": []}}


def write_agy_permission_config(workspace: Path, allow: list[str]) -> Path:
    target = workspace / ".forgecorp" / "agy_permissions.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(agy_permission_config(allow), indent=2), encoding="utf-8")
    return target


def default_harness_specs() -> dict[str, HarnessSpec]:
    """Official harness launch commands (overridable with FORGECORP_*_ACP_CMD)."""
    def override(name: str, default: list[str]) -> list[str]:
        value = os.environ.get(f"FORGECORP_{name.upper()}_ACP_CMD")
        return value.split() if value else default

    codex_cmd = ["codex-acp"] if shutil.which("codex-acp") else ["codex", "acp"]
    return {
        "opencode": HarnessSpec(name="opencode", command=override("opencode", ["opencode", "acp"])),
        "codex": HarnessSpec(name="codex", command=override("codex", codex_cmd)),
        "agy": HarnessSpec(
            name="agy",
            command=override("agy", ["agy", "acp"]),
            permissions_allow=["read_file", "write_file", "run_command"],
        ),
        "claude": HarnessSpec(name="claude", command=override("claude", ["claude-agent-acp"])),
    }


class ACPSession:
    """One ACP session over a subprocess's stdio."""

    def __init__(
        self,
        spec: HarnessSpec,
        cwd: str | Path,
        *,
        env: dict[str, str] | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.spec = spec
        self.cwd = Path(cwd)
        self.agent_env = build_agent_env(spec.name, env if env is not None else os.environ)
        self.agent_env.update(spec.env)
        self.on_update = on_update
        self.process: asyncio.subprocess.Process | None = None
        self.session_id: str | None = None
        self.updates: list[dict[str, Any]] = []
        self.tool_events: list[dict[str, Any]] = []
        self.permission_decisions: list[dict[str, Any]] = []
        self.stderr_lines: list[str] = []
        self._pending: dict[Any, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._rate_limits: dict[str, Any] | None = None

    async def start(self) -> dict[str, Any]:
        if self.spec.name == "agy" and self.spec.permissions_allow:
            write_agy_permission_config(self.cwd, self.spec.permissions_allow)
        self.process = await asyncio.create_subprocess_exec(
            *self.spec.command,
            *self.spec.extra_args,
            cwd=str(self.cwd),
            env=self.agent_env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self._reader_task = asyncio.create_task(self._reader_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())
        result = await self.request("initialize", {
            "protocolVersion": ACP_PROTOCOL_VERSION,
            "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": True},
        })
        return result if isinstance(result, dict) else {"raw": result}

    async def _stderr_loop(self) -> None:
        assert self.process and self.process.stderr
        while True:
            line = await self.process.stderr.readline()
            if not line:
                return
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                self.stderr_lines.append(text)

    async def _reader_loop(self) -> None:
        assert self.process and self.process.stdout
        while True:
            line = await self.process.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                # Some harnesses print log lines to stdout; keep them as stderr trace.
                self.stderr_lines.append(text)
                continue
            if "id" in message and ("result" in message or "error" in message) and "method" not in message:
                future = self._pending.pop(message["id"], None)
                if future is not None and not future.done():
                    if "error" in message and message["error"] is not None:
                        future.set_exception(ACPError(json.dumps(message["error"], ensure_ascii=False)))
                    else:
                        future.set_result(message.get("result"))
                continue
            method = message.get("method")
            if method == "session/update":
                update = (message.get("params") or {}).get("update") or {}
                self.updates.append(update)
                if update.get("sessionUpdate") in {"tool_call", "tool_call_update"}:
                    self.tool_events.append(update)
                if self.on_update:
                    self.on_update(message.get("params") or {})
                continue
            if method is not None and "id" in message:
                await self._handle_agent_request(message)
                continue
        # Fail any outstanding requests when the process exits.
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ACPError(f"harness {self.spec.name} closed stdout"))
        self._pending.clear()

    async def _handle_agent_request(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        request_id = message["id"]
        params = message.get("params") or {}
        if method == "session/request_permission":
            result = self._decide_permission(params)
            self.permission_decisions.append({"request": params, "response": result})
            self._write({"jsonrpc": "2.0", "id": request_id, "result": result})
            return
        # Client filesystem helpers are optional for our harnesses; answer politely.
        if method in {"fs/read_text_file", "fs/write_text_file"}:
            self._write({
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "client filesystem helpers are disabled"},
            })
            return
        self._write({
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": f"method not supported: {method}"},
        })

    def _decide_permission(self, params: dict[str, Any]) -> dict[str, Any]:
        tool_call = params.get("toolCall") or {}
        title = str(tool_call.get("title") or tool_call.get("name") or "")
        options = params.get("options") or []
        allowed = True
        if self.spec.permission_policy == "deny_unlisted":
            allow_list = self.spec.permissions_allow
            allowed = any(title == item or title.startswith(item) for item in allow_list)
        elif self.spec.permissions_allow:
            allow_list = self.spec.permissions_allow
            allowed = any(title == item or title.startswith(item) for item in allow_list)
        if allowed:
            allow_option = next(
                (opt for opt in options if str(opt.get("kind", "")).startswith("allow")),
                options[0] if options else None,
            )
            if allow_option and allow_option.get("optionId"):
                return {"outcome": {"outcome": "selected", "optionId": allow_option["optionId"]}}
        reject_option = next(
            (opt for opt in options if str(opt.get("kind", "")).startswith("reject")),
            None,
        )
        if reject_option and reject_option.get("optionId"):
            return {"outcome": {"outcome": "selected", "optionId": reject_option["optionId"]}}
        return {"outcome": {"outcome": "cancelled"}}

    def _write(self, payload: dict[str, Any]) -> None:
        if not self.process or not self.process.stdin:
            raise ACPError("harness is not running")
        self.process.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        try:
            # Drain write buffer if the StreamWriter exposes it.
            drain = getattr(self.process.stdin, "drain", None)
            if drain is not None:
                asyncio.create_task(drain())
        except Exception:  # pragma: no cover - best effort flush
            pass

    async def request(self, method: str, params: dict[str, Any], *, timeout: float | None = None) -> Any:
        self._next_id += 1
        request_id = self._next_id
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        self._pending[request_id] = future
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        wait = timeout if timeout is not None else self.spec.request_timeout
        try:
            return await asyncio.wait_for(future, timeout=wait)
        except asyncio.TimeoutError as exc:
            self._pending.pop(request_id, None)
            raise ACPError(f"harness {self.spec.name} timed out on {method} after {wait}s") from exc

    async def new_session(self) -> str:
        result = await self.request("session/new", {"cwd": str(self.cwd), "mcpServers": []})
        if not isinstance(result, dict) or "sessionId" not in result:
            raise ACPError(f"invalid session/new result: {result!r}")
        self.session_id = str(result["sessionId"])
        return self.session_id

    async def read_rate_limits(self) -> dict[str, Any] | None:
        """Read Codex-style rate limits. Returns None when unsupported."""
        try:
            result = await self.request("account/rateLimits/read", {}, timeout=5.0)
        except (ACPError, asyncio.TimeoutError):
            return None
        self._rate_limits = result if isinstance(result, dict) else None
        return self._rate_limits

    @staticmethod
    def rate_limit_exhausted(info: dict[str, Any] | None) -> bool:
        if not info:
            return False
        data = info.get("rateLimits", info)
        if isinstance(data, dict):
            for key in ("remaining", "remaining_tokens", "remaining_requests"):
                value = data.get(key)
                if isinstance(value, (int, float)) and value <= 0:
                    return True
            for key in ("remainingPercent", "remaining_percent"):
                value = data.get(key)
                if isinstance(value, (int, float)) and value <= 0:
                    return True
            if data.get("exhausted") is True:
                return True
        return False

    async def prompt(self, text: str, *, timeout: float | None = None) -> PromptOutcome:
        if not self.session_id:
            await self.new_session()
        self.updates.clear()
        self.tool_events.clear()
        self.stderr_lines.clear()
        try:
            result = await self.request(
                "session/prompt",
                {"sessionId": self.session_id, "prompt": [{"type": "text", "text": text}]},
                timeout=timeout if timeout is not None else self.spec.prompt_timeout,
            )
        except ACPError as exc:
            message = str(exc)
            # Re-read stderr after a failure for agy-style soft denials.
            await self._settle_stderr()
            if any(marker in message.lower() for marker in QUOTA_MARKERS):
                raise HarnessQuotaExhausted(self.spec.name, redact_secrets(message)) from exc
            raise

        await self._settle_stderr()
        stderr_text = "\n".join(self.stderr_lines)
        stop_reason = result.get("stopReason", "end_turn") if isinstance(result, dict) else "end_turn"
        chunks: list[str] = []
        for update in self.updates:
            if update.get("sessionUpdate") == "agent_message_chunk":
                content = update.get("content") or {}
                if isinstance(content, dict) and isinstance(content.get("text"), str):
                    chunks.append(content["text"])
        message_text = "".join(chunks)
        combined_error = " ".join([str(stop_reason), message_text, stderr_text]).lower()

        if stop_reason == "error":
            if any(marker in combined_error for marker in QUOTA_MARKERS):
                raise HarnessQuotaExhausted(self.spec.name, redact_secrets(message_text or stderr_text or "error"))
            raise ACPError(f"harness {self.spec.name} returned error: {redact_secrets(message_text or stderr_text)[:300]}")

        # agy soft-denies with exit 0: always check stderr.
        if any(marker in stderr_text.lower() for marker in DENIAL_MARKERS):
            raise HarnessSoftDenied(self.spec.name, redact_secrets(stderr_text)[-300:])

        return PromptOutcome(
            stop_reason=str(stop_reason),
            text=message_text,
            tool_events=list(self.tool_events),
            stderr=stderr_text,
            rate_limits=self._rate_limits,
            permission_decisions=list(self.permission_decisions),
        )

    async def _settle_stderr(self) -> None:
        # Give the stderr pump a brief chance to drain buffered lines.
        await asyncio.sleep(0.02)

    async def close(self) -> None:
        process = self.process
        if process is None:
            return
        if process.stdin:
            try:
                process.stdin.close()
            except Exception:
                pass
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self.process = None


async def run_prompt_once(
    spec: HarnessSpec,
    cwd: str | Path,
    prompt: str,
    *,
    env: dict[str, str] | None = None,
    check_rate_limits: bool = True,
) -> PromptOutcome:
    """Run one fresh ACP session and close it (no session reuse)."""
    session = ACPSession(spec, cwd, env=env)
    await session.start()
    try:
        await session.new_session()
        if check_rate_limits:
            info = await session.read_rate_limits()
            if session.rate_limit_exhausted(info):
                raise HarnessQuotaExhausted(spec.name, f"preflight rate limits reported exhaustion: {info}")
        return await session.prompt(prompt)
    finally:
        await session.close()
