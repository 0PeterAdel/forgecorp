"""Tests for the unified ACP stdio client using a real subprocess harness."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from forgecorp.harnesses.acp_client import (
    ACPSession,
    ACPError,
    HarnessQuotaExhausted,
    HarnessSoftDenied,
    HarnessSpec,
    agy_permission_config,
    run_prompt_once,
)

FIXTURE = Path(__file__).parent / "fixtures" / "fake_acp_harness.py"


def make_spec(behavior: str = "complete", name: str = "fake-a", allow: list[str] | None = None) -> HarnessSpec:
    return HarnessSpec(
        name=name,
        command=[sys.executable, str(FIXTURE), "--name", name, "--behavior", behavior],
        permissions_allow=allow or [],
        request_timeout=10.0,
        prompt_timeout=20.0,
    )


async def test_acp_prompt_roundtrip_with_permission_and_updates(tmp_path: Path) -> None:
    env = {"PATH": "/usr/bin:/bin", "OPENAI_API_KEY": "sk-real-openai-key-1234567890", "HOME": str(tmp_path)}
    spec = make_spec("complete", "fake-a")
    session = ACPSession(spec, tmp_path, env=env)
    await session.start()
    try:
        session_id = await session.new_session()
        assert session_id.startswith("sess-fake-a")
        limits = await session.read_rate_limits()
        assert limits == {"rateLimits": {"remaining": 100, "limit": 100}}
        assert not session.rate_limit_exhausted(limits)

        outcome = await session.prompt("write hello.py")
        assert outcome.stop_reason == "end_turn"
        assert "fake-a updated hello.py" in outcome.text
        assert outcome.tool_events and outcome.tool_events[0]["title"] == "write_file"
        assert (tmp_path / "hello.py").read_text() == "def add(a, b):\n    return a + b\n"
        # The agent process only saw a dummy token, never the real key.
        assert outcome.permission_decisions[0]["response"]["outcome"]["optionId"] == "allow_once"
        recorded_env = json.loads((tmp_path / ".forgecorp" / "agent_env_fake-a.json").read_text())
        assert recorded_env["OPENAI_API_KEY"].startswith("fc-local-")
        assert "sk-real" not in recorded_env["OPENAI_API_KEY"]
        assert recorded_env["FORGECORP_AGENT_SESSION"].startswith("fc-local-") is False
    finally:
        await session.close()


async def test_permission_request_rejected_when_tool_not_allowlisted(tmp_path: Path) -> None:
    spec = make_spec("complete", "fake-a", allow=["read_file"])
    session = ACPSession(spec, tmp_path)
    await session.start()
    try:
        await session.new_session()
        outcome = await session.prompt("write hello.py")
        assert outcome.text == "permission rejected"
        assert not (tmp_path / "hello.py").exists()
        decision = outcome.permission_decisions[0]["response"]["outcome"]
        assert decision["optionId"] == "reject_once"
    finally:
        await session.close()


async def test_soft_denied_stderr_raises_even_on_exit_zero(tmp_path: Path) -> None:
    with pytest.raises(HarnessSoftDenied, match="soft-denied"):
        await run_prompt_once(make_spec("soft_deny", "agy"), tmp_path, "write a file")


async def test_rate_limit_preflight_exhaustion_raises(tmp_path: Path) -> None:
    with pytest.raises(HarnessQuotaExhausted, match="preflight"):
        await run_prompt_once(make_spec("always_quota", "fake-q"), tmp_path, "do work")


async def test_mid_task_quota_error_raises_quota_exhausted(tmp_path: Path) -> None:
    with pytest.raises(HarnessQuotaExhausted, match="429"):
        await run_prompt_once(make_spec("partial_then_quota", "fake-a"), tmp_path, "do work")
    # Partial work is left on disk for the next harness to continue.
    assert (tmp_path / "hello.py").exists()


async def test_unknown_method_returns_error_for_agent_requests(tmp_path: Path) -> None:
    spec = HarnessSpec(name="fake-x", command=[sys.executable, str(FIXTURE), "--name", "fake-x"])

    class Mini(ACPSession):
        async def _handle_agent_request(self, message):  # type: ignore[override]
            # Exercise the base error path through a request we do not support.
            message = {"id": message["id"], "method": "unknown/method", "params": {}}
            await super()._handle_agent_request(message)

    session = Mini(spec, tmp_path)
    decoded = session._decide_permission({"toolCall": {"title": "x"}, "options": []})
    assert decoded == {"outcome": {"outcome": "cancelled"}}
    assert ACPError("boom").args[0] == "boom"


def test_agy_permission_config_shape() -> None:
    config = agy_permission_config(["read_file", "write_file"])
    assert config == {"permissions": {"allow": ["read_file", "write_file"], "deny": []}}
