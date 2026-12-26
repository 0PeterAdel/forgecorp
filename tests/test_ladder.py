"""Tests for the capability ladder router."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from forgecorp.core.db import Database
from forgecorp.routing.ladder import (
    AllChannelsExhausted,
    CapabilityRouter,
    FreeLLMAPITransport,
    LadderEntry,
    TransportResponse,
    parse_retry_after,
)
from forgecorp.routing.secret_proxy import SecretProxy, SecretVault


class FakeTransport:
    """Scripted transport keyed by channel key, with call recording."""

    def __init__(self, scripts: dict[str, list[TransportResponse]]) -> None:
        self.scripts = {key: list(value) for key, value in scripts.items()}
        self.calls: list[tuple[str, dict]] = []

    async def send(self, entry: LadderEntry, request: dict) -> TransportResponse:
        self.calls.append((entry.channel_key, request))
        script = self.scripts.get(entry.channel_key, [])
        if script:
            return script.pop(0) if len(script) > 1 else script[0]
        return TransportResponse(200, {}, {"choices": [{"message": {"content": f"ok from {entry.channel_key}"}}]})


def ok(content: str = "done") -> TransportResponse:
    return TransportResponse(200, {}, {"choices": [{"message": {"content": content}}]})


def rate_limited(retry_after: str | None = "120") -> TransportResponse:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return TransportResponse(429, headers, {"error": {"message": "rate limit exceeded"}})


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "router.db")


def make_router(db: Database, transport: FakeTransport, now: datetime) -> CapabilityRouter:
    return CapabilityRouter(db, transport=transport, now_fn=lambda: now)


async def test_429_fails_over_to_next_same_tier_model_immediately(db: Database) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = "freellmapi:opencode:freellmapi/auto:coding-tested"
    second = "freellmapi:opencode:freellmapi/claude-sonnet-4-5"
    transport = FakeTransport({first: [rate_limited()], second: [ok("fixed by fallback")]})
    router = make_router(db, transport, now)

    result = await router.complete("backend", [{"role": "user", "content": "write code"}])

    assert result.content == "fixed by fallback"
    assert result.entry.channel_key == second
    assert [call[0] for call in transport.calls] == [first, second]
    assert result.attempts[0].status_code == 429
    assert result.switched is True

    # The failover stayed inside the "strong" capability tier.
    backend = router.registry.roles["backend"]
    tiers = {entry.channel_key: entry.tier for entry in backend.ladder}
    assert tiers[first] == "strong" and tiers[second] == "strong"

    cooldown = db.get_cooldown(first)
    assert cooldown["retry_after_seconds"] == 120
    assert cooldown["reason"] == "http_429"
    assert cooldown["cooldown_until"] == "2026-01-01T00:02:00.000+00:00"
    assert db.verify_audit_chain()


async def test_quota_wall_skips_all_cooled_channels_then_exhausts(db: Database) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    transport = FakeTransport({})  # every channel returns 429 below
    router = make_router(db, transport, now)
    backend = router.registry.roles["backend"]

    # First call: every channel rate-limited (default bodies would succeed, so script them).
    scripts = {entry.channel_key: [rate_limited(None)] for entry in backend.ladder}
    transport.scripts = scripts

    with pytest.raises(AllChannelsExhausted) as excinfo:
        await router.complete("backend", [{"role": "user", "content": "hi"}])

    attempted = [call[0] for call in transport.calls]
    assert attempted == [entry.channel_key for entry in backend.ladder]
    # Ladder order is strongest tier first, then weaker tiers.
    tiers = [router.registry.roles["backend"].ladder[i].tier for i in range(len(attempted))]
    assert tiers == sorted(tiers, key=router.registry.tiers.index)
    assert all(db.get_cooldown(key)["retry_after_seconds"] is None for key in attempted)
    assert "All channels exhausted" in str(excinfo.value)

    # While all channels are cooling down, no extra calls are made.
    calls_before = len(transport.calls)
    with pytest.raises(AllChannelsExhausted):
        await router.complete("backend", [{"role": "user", "content": "again"}])
    assert len(transport.calls) == calls_before

    # After the cooldown expires, the preferred channel is usable again.
    later = now + timedelta(seconds=61)
    router._now = lambda: later
    transport.scripts = {}
    result = await router.complete("backend", [{"role": "user", "content": "after"}])
    assert result.entry.channel_key == "freellmapi:opencode:freellmapi/auto:coding-tested"


async def test_sticky_channel_affinity_and_three_error_switch(db: Database) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = "freellmapi:opencode:freellmapi/auto:coding-tested"
    second = "freellmapi:opencode:freellmapi/claude-sonnet-4-5"
    transport = FakeTransport({first: [ok("one")]})
    router = make_router(db, transport, now)

    result1 = await router.complete("backend", [{"role": "user", "content": "1"}])
    result2 = await router.complete("backend", [{"role": "user", "content": "2"}])
    assert result1.channel_key == result2.channel_key == first
    assert [call[0] for call in transport.calls] == [first, first]
    assert router.sticky_channel("backend") == first
    assert db.get_cooldown(first) is None

    # Two transient errors keep affinity: the same channel is retried.
    error = TransportResponse(503, {}, {"error": "unavailable"})
    transport.scripts = {first: [error, error, ok("three")]}
    result3 = await router.complete("backend", [{"role": "user", "content": "3"}])
    assert result3.channel_key == first
    assert result3.content == "three"
    assert [call[0] for call in transport.calls[-3:]] == [first, first, first]

    # Three consecutive errors trigger a switch to the next same-tier channel.
    transport.scripts = {first: [error, error, error], second: [ok("fallback")]}
    transport.calls.clear()
    result4 = await router.complete("backend", [{"role": "user", "content": "4"}])
    assert [call[0] for call in transport.calls] == [first, first, first, second]
    assert result4.channel_key == second
    assert router.sticky_channel("backend") == second
    assert db.get_cooldown(first)["reason"] == "consecutive_errors"


async def test_retry_after_never_shortens_existing_cooldown(db: Database) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = "freellmapi:opencode:freellmapi/auto:coding-tested"
    router = make_router(db, FakeTransport({}), now)

    db.set_cooldown(first, cooldown_until=now + timedelta(seconds=300), retry_after_seconds=300, reason="429")
    db.set_cooldown(first, cooldown_until=now + timedelta(seconds=10), retry_after_seconds=10, reason="heuristic")
    assert db.get_cooldown(first)["retry_after_seconds"] == 300
    assert db.get_cooldown(first)["cooldown_until"] == "2026-01-01T00:05:00.000+00:00"
    assert router.candidates("backend", now)[0].channel_key != first


def test_parse_retry_after_variants() -> None:
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("120") == 120
    assert parse_retry_after("1.5") == 1
    assert parse_retry_after("Thu, 01 Jan 2026 12:02:30 GMT", now) == 150
    assert parse_retry_after("garbage") is None
    assert parse_retry_after(None) is None


async def test_free_llmapi_transport_injects_real_key_and_normalizes_model() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    vault = SecretVault({"FREELLMAPI_API_KEY": "real-freellmapi-key-123456"})
    proxy = SecretProxy(vault)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    transport = FreeLLMAPITransport(proxy, base_url="http://localhost:3001/v1", client=client)
    db = Database(Path(":memory:") if False else Path("/tmp/forgecorp-test-transport.db"))
    try:
        router = CapabilityRouter(db, transport=transport)
        result = await router.complete("backend", [{"role": "user", "content": "ping"}])
        assert result.content == "hello"
        posts = [item for item in seen if item.method == "POST"]
        assert len(posts) == 1
        request = posts[0]
        assert str(request.url) == "http://localhost:3001/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer real-freellmapi-key-123456"
        import json

        payload = json.loads(request.content)
        assert payload["model"] == "auto:coding-tested"  # provider prefix stripped for FreeLLMAPI
    finally:
        await client.aclose()
        Path("/tmp/forgecorp-test-transport.db").unlink(missing_ok=True)
