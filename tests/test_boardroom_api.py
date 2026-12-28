"""Tests for Track 1 — ORX Live Boardroom API, fast coordinator, and @agent routing."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.meeting_compiler import MeetingCompiler
from forgecorp.interfaces.voice_room import (
    DryRunTTS,
    LLMFloorCoordinator,
    VoiceRoom,
    deterministic_floor_route,
    extract_decisions,
    parse_direct_mentions,
)
from forgecorp.routing.ladder import CapabilityRouter, TransportResponse, load_roles


def _make_client(tmp_path: Path, transport=None):
    db = Database(tmp_path / "boardroom.db")
    roles = load_roles()
    router = CapabilityRouter(db, roles, transport=transport) if transport is not None else CapabilityRouter(db, roles)
    app = create_app(
        db=db,
        roles=roles,
        router=router,
        voice_overrides={"tts": DryRunTTS()},
    )
    return TestClient(app), db, router, roles


def test_parse_direct_mentions_english_arabic_and_all() -> None:
    roles = load_roles()
    assert parse_direct_mentions("@cto review the schema", roles) == ["cto"]
    assert parse_direct_mentions("@frontend and @qa check the dialog", roles) == ["frontend", "qa"]
    assert parse_direct_mentions("@architect please align with @pm and @devops", roles) == [
        "cto",
        "analyst",
        "backend",
    ]
    assert parse_direct_mentions("يا @باك و @فرونت و @الجودة جهزوا الميزة", roles) == [
        "backend",
        "frontend",
        "qa",
    ]
    all_roles = parse_direct_mentions("@all quick standup", roles)
    assert set(all_roles) == set(roles.roles)
    assert parse_direct_mentions("general status check with no handle", roles) == []


def test_deterministic_floor_route_and_bilingual_decisions() -> None:
    roles = load_roles()
    route_en = deterministic_floor_route("Let's check the API database endpoint and compile a sprint", roles)
    assert "backend" in route_en["speakers"]
    assert route_en["should_compile_sprint"] is True
    assert route_en["language"] == "en"

    route_ar = deterministic_floor_route("محتاجين نراجع تصميم الواجهة والصفحة الرئيسية", roles)
    assert "frontend" in route_ar["speakers"]
    assert route_ar["language"] == "ar"

    decs = extract_decisions(
        "Decision: @backend will ship rate limiting by Friday.\n"
        "قرار: @frontend يعتمد تصميم Liquid Glass الجديد.",
        owner="cto",
    )
    assert len(decs) == 2
    assert decs[0]["owner"] == "backend"
    assert decs[1]["owner"] == "frontend"
    assert decs[1]["language"] == "mixed"


async def test_fast_coordinator_fallback_is_instant_when_upstream_fails(tmp_path: Path) -> None:
    db = Database(tmp_path / "coord.db")
    roles = load_roles()

    async def failing_transport(entry, request):
        await asyncio.sleep(0.01)
        return TransportResponse(status_code=503, body={"error": {"message": "upstream down"}})

    router = CapabilityRouter(db, roles, transport=failing_transport)
    coordinator = LLMFloorCoordinator(router, roles, settings_getter=lambda: {"floor_timeout_seconds": 1.0})
    room = VoiceRoom(roles=roles, coordinator=coordinator, tts=DryRunTTS())

    t0 = time.monotonic()
    replies = await room.ingest_audio("Plan the sprint API and UI")
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    assert replies
    assert coordinator.last_route["routed_via"] == "deterministic_fallback"
    assert all(reply.provider_slug for reply in replies)
    await room.wait_until_idle(timeout=2)
    await room.close()


async def test_direct_mention_bypasses_slow_coordinator_routing(tmp_path: Path) -> None:
    db = Database(tmp_path / "direct.db")
    roles = load_roles()
    calls: list[dict] = []

    async def fast_json_transport(entry, request):
        calls.append({"provider": entry.provider, "response_format": request.get("response_format")})
        return TransportResponse(
            status_code=200,
            body={
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "replies": [{"persona": "cto", "text": "Decision: Ship /mcp with 3 meta-tools."}],
                            "decisions": [{"title": "Ship /mcp with 3 meta-tools", "owner": "cto", "rationale": "Keeps context small"}],
                        })
                    }
                }]
            },
        )

    router = CapabilityRouter(db, roles, transport=fast_json_transport)
    coordinator = LLMFloorCoordinator(router, roles)
    room = VoiceRoom(roles=roles, coordinator=coordinator, tts=DryRunTTS())

    t0 = time.monotonic()
    replies = await room.ingest_audio("@cto lock the MCP architecture")
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    assert len(replies) == 1
    assert replies[0].persona == "cto"
    assert replies[0].routed_via == "direct_mention"
    assert coordinator.last_route["routed_via"] == "direct_mention"
    assert room.decisions and room.decisions[0]["title"] == "Ship /mcp with 3 meta-tools"
    assert "boardroom.decision" in room.event_kinds()
    await room.wait_until_idle(timeout=2)
    await room.close()


def test_meeting_compiler_dedupes_task_ids_and_preserves_arabic() -> None:
    compiler = MeetingCompiler(
        planner=lambda *_args: {
            "title": "خطة السبرنت",
            "tasks": [
                {"role": "backend", "action": "build", "goal": "ابنِ API المصادقة", "task_id": "dup-1"},
                {"role": "frontend", "action": "build", "goal": "ابنِ شاشة الدخول", "task_id": "dup-1"},
                {"role": "qa", "action": "test", "goal": "اختبر التدفق", "task_id": "dup-1"},
            ],
        }
    )
    plan = compiler.compile("ابنِ API المصادقة وابنِ شاشة الدخول")
    ids = [t.task_id for t in plan.tasks]
    assert len(ids) == len(set(ids)) == 3
    assert plan.title == "خطة السبرنت"


def test_boardroom_rest_participants_settings_compile_and_bridge(tmp_path: Path) -> None:
    async def mock_transport(entry, request):
        return TransportResponse(status_code=503, body={"error": {"message": "offline"}})

    client, _db, _router, roles = _make_client(tmp_path, transport=mock_transport)

    # Participants endpoint includes Founder + every active role with valid provider_slug.
    p_res = client.get("/api/boardroom/participants")
    assert p_res.status_code == 200
    participants = p_res.json()["participants"]
    assert participants[0]["is_human"] is True
    ai_parts = [p for p in participants if not p["is_human"]]
    assert len(ai_parts) == len(roles.roles)
    assert all(p["provider_slug"] and p["handle"].startswith("@") for p in ai_parts)

    # Settings GET/PATCH persists coordinator preferences.
    s_get = client.get("/api/boardroom/settings")
    assert s_get.status_code == 200
    s_patch = client.patch(
        "/api/boardroom/settings",
        json={
            "floor_coordinator_provider": "groq",
            "floor_coordinator_model": "llama-3.3-70b-versatile",
            "floor_timeout_seconds": 6.5,
            "stt_language": "ar-EG",
            "tts_enabled": False,
        },
    )
    assert s_patch.status_code == 200
    updated = s_patch.json()["settings"]
    assert updated["floor_coordinator_provider"] == "groq"
    assert updated["stt_language"] == "ar-EG"
    assert updated["tts_enabled"] is False
    assert updated["floor_timeout_seconds"] == 6.5

    # Compile sprint from bilingual transcript + decisions.
    comp = client.post(
        "/api/boardroom/compile-sprint",
        json={
            "messages": [
                {"role": "human", "text": "@backend build the export API and @qa verify it"},
                {"role": "assistant", "persona": "cto", "text": "Decision: Ship export endpoint this sprint."},
            ],
            "use_llm": False,
        },
    )
    assert comp.status_code == 200
    card = comp.json()["card"]
    task_ids = [t["task_id"] for t in card["plan"]["tasks"]]
    assert len(task_ids) >= 1
    assert len(task_ids) == len(set(task_ids))

    # External Bridge: Google Meet + Zoom validation + exports.
    bad = client.post("/api/boardroom/external-bridge", json={"url": "https://example.com/call"})
    assert bad.status_code == 400

    meet = client.post(
        "/api/boardroom/external-bridge",
        json={
            "url": "https://meet.google.com/abc-defg-hij",
            "title": "ORX Sprint Sync",
            "messages": [{"role": "human", "text": "@cto finalize launch"}],
            "decisions": [{"title": "Launch Friday", "owner": "cto", "rationale": "All checks green"}],
        },
    )
    assert meet.status_code == 200
    assert meet.json()["bridge"]["provider"] == "google-meet"
    assert "Launch Friday" in meet.json()["post_meeting_minutes"]
    assert "Pre-Meeting Agenda" in meet.json()["pre_meeting_agenda"]

    zoom = client.post(
        "/api/boardroom/external-bridge",
        json={"url": "https://zoom.us/j/9876543210"},
    )
    assert zoom.status_code == 200
    assert zoom.json()["bridge"]["provider"] == "zoom"

    audio = client.get("/api/boardroom/external-bridge/audio-setup")
    assert audio.status_code == 200
    assert set(audio.json()["platforms"]) == {"linux", "macos", "windows"}
    assert "pactl" in "\n".join(audio.json()["platforms"]["linux"]["commands"])


def test_boardroom_websocket_direct_mention_and_mute(tmp_path: Path) -> None:
    async def mock_transport(entry, request):
        return TransportResponse(status_code=503, body={"error": {"message": "offline"}})

    client, _db, _router, _roles = _make_client(tmp_path, transport=mock_transport)
    with client.websocket_connect("/ws/boardroom") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "boardroom.hello"
        assert len(hello["participants"]) >= 5

        ws.send_json({"type": "mute_participant", "persona": "qa"})
        mute_ev = ws.receive_json()
        assert mute_ev["kind"] == "participant.state"
        assert mute_ev["data"]["persona"] == "qa"
        assert mute_ev["data"]["status"] == "muted"

        ws.send_json({"type": "text", "text": "@cto quick status check"})
        seen_events = []
        for _ in range(12):
            ev = ws.receive_json()
            seen_events.append(ev)
            if ev.get("kind") == "state.idle":
                break
        coord = next((e for e in seen_events if e.get("kind") == "coordinator.replies"), None)
        assert coord is not None
        assert coord["data"]["routed_via"] == "direct_mention"
        assert coord["data"]["personas"] == ["cto"]
        tts_ev = next((e for e in seen_events if e.get("kind") == "tts.start"), None)
        assert tts_ev is not None
        assert tts_ev["data"]["provider_slug"]
