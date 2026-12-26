"""Tests for the single-orchestrator Floor-Control voice room."""

from __future__ import annotations

import asyncio

import pytest

from forgecorp.interfaces.voice_room import (
    DryRunTTS,
    IngressBusy,
    OfflineCoordinator,
    PersonaReply,
    VoiceRoom,
    select_voice_stack,
)


async def test_single_coordinator_call_and_serialized_tts() -> None:
    coordinator_calls = 0

    async def coordinator(text: str, history: list[dict[str, str]]) -> list[PersonaReply]:
        nonlocal coordinator_calls
        coordinator_calls += 1
        return [PersonaReply("cto", "Design it"), PersonaReply("backend", "Build it")]

    started: list[str] = []
    first_started = asyncio.Event()
    gate = asyncio.Event()

    async def tts(persona: str, text: str) -> dict:
        started.append(persona)
        first_started.set()
        await gate.wait()
        return {"audio_bytes": 1}

    room = VoiceRoom(coordinator=coordinator, tts=tts)
    replies = await room.ingest_audio("CTO and Backend plan the sprint")

    assert coordinator_calls == 1  # one coordinator call for the whole user turn
    assert [reply.persona for reply in replies] == ["cto", "backend"]
    await asyncio.wait_for(first_started.wait(), timeout=1)
    await asyncio.sleep(0.02)
    # TTS is serialized: the second persona must not start while the first speaks.
    assert started == ["cto"]
    assert room.state == "speaking"

    gate.set()
    assert await room.wait_until_idle(timeout=2)
    assert started == ["cto", "backend"]
    assert room.state == "idle"
    kinds = room.event_kinds()
    assert kinds.count("tts.start") == 2
    assert kinds.count("tts.end") == 2
    assert kinds[-1] == "state.idle"
    await room.close()


async def test_barge_in_cancels_active_tts_and_drains_queue() -> None:
    started: list[str] = []
    first_started = asyncio.Event()
    release = asyncio.Event()

    async def tts(persona: str, text: str) -> dict:
        started.append(persona)
        first_started.set()
        if persona == "cto":
            await release.wait()
        return {"audio_bytes": 1}

    async def coordinator(text: str, history: list[dict[str, str]]) -> list[PersonaReply]:
        return [PersonaReply("cto", "long answer"), PersonaReply("backend", "queued answer")]

    room = VoiceRoom(coordinator=coordinator, tts=tts)
    await room.ingest_audio("CTO and Backend discuss the plan")
    await asyncio.wait_for(first_started.wait(), timeout=1)

    result = await room.barge_in()
    assert result["cancelled"] is True
    assert result["dropped"] == ["backend"]
    assert room.state == "idle"
    await asyncio.sleep(0.02)
    assert started == ["cto"]  # queued persona never spoke
    assert "barge_in" in room.event_kinds()
    assert "tts.cancelled" in room.event_kinds()

    # The room accepts a new turn after barge-in.
    room.tts = DryRunTTS()
    room.coordinator = lambda text, history: [PersonaReply("qa", "Verified")]
    await room.ingest_audio("QA verify it")
    assert await room.wait_until_idle(timeout=2)
    assert room.state == "idle"
    assert room.history[-1] == {"role": "qa", "text": "Verified"}
    release.set()
    await room.close()


async def test_single_audio_ingress_guard() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_coordinator(text: str, history: list[dict[str, str]]) -> list[PersonaReply]:
        started.set()
        await release.wait()
        return [PersonaReply("cto", "ok")]

    room = VoiceRoom(coordinator=slow_coordinator, tts=DryRunTTS())
    first_turn = asyncio.create_task(room.ingest_audio("first audio"))
    await asyncio.wait_for(started.wait(), timeout=1)
    assert room.ingress_active is True
    with pytest.raises(IngressBusy):
        await room.ingest_audio("second concurrent stream")
    release.set()
    await first_turn
    assert await room.wait_until_idle(timeout=2)
    assert room.ingress_active is False
    await room.close()


async def test_offline_coordinator_detects_arabic_and_english_roles() -> None:
    room = VoiceRoom(coordinator=OfflineCoordinator(), tts=DryRunTTS())
    replies = await room.ingest_audio("يا CTO و @Backend ابنوا الميزة")
    assert [reply.persona for reply in replies] == ["cto", "backend"]
    assert all("received" in reply.text for reply in replies)
    assert room.coordinator_calls == 1
    assert await room.wait_until_idle(timeout=2)
    await room.close()


def test_voice_stack_selection_gemini_primary_and_free_fallback() -> None:
    free = select_voice_stack({})
    assert free["mode"] == "free-fallback"
    assert free["asr"] == "groq-whisper-free"
    assert free["turn_detection"] == "pipecat-smart-turn-cpu"
    assert free["tts"] == "piper-or-kokoro-82m"
    assert free["coordinator"] == "single-floor-control"

    live = select_voice_stack({"GEMINI_LIVE_API_KEY": "test-key"})
    assert live["mode"] == "gemini-live"
    forced_free = select_voice_stack({"GEMINI_LIVE_API_KEY": "test-key", "FORGECORP_FORCE_FREE_VOICE": "1"})
    assert forced_free["mode"] == "free-fallback"

    room = VoiceRoom(stack=free)
    assert room.stack["mode"] == "free-fallback"
