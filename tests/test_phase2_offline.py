"""Offline tests for the Phase 2 real-transport implementations."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.harnesses.acp_client import CodexExecSession, HarnessSpec
from forgecorp.interfaces.api import create_app
from forgecorp.interfaces.meeting_compiler import (
    LLMPlanner,
    parse_planner_json,
    submit_meeting_async,
)
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot
from forgecorp.interfaces.voice_room import (
    CompositeTTS,
    DryRunTTS,
    GeminiLiveClient,
    GroqWhisperASR,
    KokoroHTTPTTS,
    LLMFloorCoordinator,
    PersonaReply,
    PiperTTS,
    TTSUnavailable,
    VoiceRoom,
    parse_floor_replies,
    pcm16_to_wav,
)
from forgecorp.mcp_hub.internal_mcp import create_mcp_router
from forgecorp.routing.ladder import (
    AllChannelsExhausted,
    CapabilityRouter,
    TransportResponse,
    load_roles,
)


# ------------------------------------------------------- ladder/routing
class RecordingTransport:
    def __init__(self, response: TransportResponse) -> None:
        self.response = response
        self.requests: list[tuple[str, dict]] = []

    async def send(self, entry, request):
        self.requests.append((entry.channel_key, request))
        return self.response


async def test_router_normalizes_tools_and_reads_mixed_case_retry_after(tmp_path: Path) -> None:
    db = Database(tmp_path / "router.db")
    transport = RecordingTransport(TransportResponse(
        200, {}, {"choices": [{"message": {"content": "ok"}}]},
    ))
    router = CapabilityRouter(db, transport=transport)
    long_name = "mcp__very-long-server-name__" + "tool_" * 20
    await router.complete(
        "backend",
        [{"role": "user", "content": "hi"}],
        tools=[{
            "type": "function",
            "function": {
                "name": long_name,
                "parameters": {
                    "type": "object",
                    "properties": {"value": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
                },
            },
        }],
    )
    sent = transport.requests[0][1]["tools"][0]["function"]
    assert len(sent["name"]) <= 64
    assert "anyOf" not in json.dumps(sent)

    limited = RecordingTransport(TransportResponse(429, {"rEtRy-AfTeR": "90"}, {"error": "rate limit"}))
    router2 = CapabilityRouter(db, transport=limited)
    with pytest.raises(AllChannelsExhausted):
        await router2.complete("backend", [{"role": "user", "content": "go"}])
    first_key = router2.registry.roles["backend"].ladder[0].channel_key
    assert db.get_cooldown(first_key)["retry_after_seconds"] == 90


# ------------------------------------------------------------ codex fallback
async def test_codex_exec_session_parses_jsonl_and_resumes_thread(tmp_path: Path) -> None:
    script = tmp_path / "fake_codex.py"
    script.write_text(
        "import json, sys\n"
        "prompt = sys.stdin.read()\n"
        "print(json.dumps({'type': 'thread.started', 'thread_id': 'th-abc'}))\n"
        "print(json.dumps({'type': 'turn.started'}))\n"
        "print(json.dumps({'type': 'item.completed', 'item': {'id': 'i1', 'type': 'agent_message', 'text': 'PONG'}}))\n"
        "print(json.dumps({'type': 'turn.completed'}))\n",
        encoding="utf-8",
    )
    argv_log = tmp_path / "argv.json"
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import json, pathlib, runpy, sys\n"
        f"pathlib.Path({str(argv_log)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"runpy.run_path({str(script)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    spec = HarnessSpec(name="codex", command=[sys.executable, str(wrapper)], protocol="codex-exec")
    session = CodexExecSession(spec, tmp_path, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    await session.start()
    first = await session.prompt("hello")
    assert first.stop_reason == "end_turn" and first.text == "PONG"
    assert session.thread_id == "th-abc" and session.session_id == "th-abc"
    second = await session.prompt("again")
    assert second.text == "PONG"
    argv = json.loads(argv_log.read_text())
    assert "resume" in argv and "th-abc" in argv


# --------------------------------------------------------------- MCP HTTP
def test_mcp_streamable_http_auth_batch_and_sse(tmp_path: Path) -> None:
    db = Database(tmp_path / "mcp.db")
    app = FastAPI()
    app.include_router(create_mcp_router(db, token="mcp-secret"))
    client = TestClient(app)
    headers = {"Authorization": "Bearer mcp-secret"}

    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).status_code == 401
    init = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
    )
    assert init.status_code == 200
    assert init.json()["result"]["protocolVersion"] == "2025-03-26"
    assert init.json()["result"]["instructions"]

    notification = client.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert notification.status_code == 202

    call = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "agent_mail", "arguments": {
                "action": "send", "sender": "cto", "recipient": "qa", "subject": "HTTP", "body": "works",
            }},
        },
    )
    assert call.status_code == 200 and call.json()["result"]["isError"] is False
    assert json.loads(call.json()["result"]["content"][0]["text"])["sent"] is True

    batch = client.post(
        "/mcp",
        headers=headers,
        json=[
            {"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ],
    )
    assert batch.status_code == 200 and len(batch.json()) == 1
    assert {tool["name"] for tool in batch.json()[0]["result"]["tools"]} == {
        "agent_mail", "file_lease", "session_read", "memory",
    }

    sse = client.post(
        "/mcp",
        headers={**headers, "Accept": "text/event-stream"},
        json={"jsonrpc": "2.0", "id": 5, "method": "ping"},
    )
    assert sse.status_code == 200
    assert sse.headers["content-type"].startswith("text/event-stream")
    assert "event: message" in sse.text and '"id": 5' in sse.text

    legacy = client.post("/messages?session_id=abc", headers=headers, json={"jsonrpc": "2.0", "id": 6, "method": "ping"})
    assert legacy.status_code == 200 and legacy.json()["id"] == 6


# -------------------------------------------------------- Telegram / ntfy
async def test_telegram_real_transport_with_mock_http() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path.endswith("/sendMessage"):
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}})
        if path.endswith("/answerCallbackQuery"):
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": [{
                "update_id": 10, "message": {"chat": {"id": 42}, "text": "/help"},
            }]})
        if path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/a.ogg"}})
        if "/file/bot" in path:
            return httpx.Response(200, content=b"OGGDATA")
        return httpx.Response(404, json={"ok": False})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    approvals: list[tuple[str, str]] = []

    async def on_approve(card_id: str, who: str) -> dict:
        approvals.append((card_id, who))
        return {"created_tasks": ["T1"]}

    bot = TelegramBot(
        token="123456:ABCDEF", allowed_chat_ids=["42"], client=client, timeout=2,
        on_approve=on_approve,
    )
    try:
        sent = await bot.send_message("42", "Approve?", [[{"text": "Approve", "callback_data": "approve:card-1"}]])
        assert sent["sent"] is True and sent["receipt"] == "77"
        send_request = calls[-1]
        assert send_request.url.path == "/bot123456:ABCDEF/sendMessage"
        payload = json.loads(send_request.content)
        assert payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "approve:card-1"

        result = await bot.process_update({
            "callback_query": {
                "id": "cq-1", "data": "approve:card-1", "message": {"chat": {"id": 42}},
            }
        })
        assert result["ok"] is True and approvals == [("card-1", "telegram:42")]
        answered = [c for c in calls if c.url.path.endswith("/answerCallbackQuery")]
        assert answered and b"cq-1" in answered[-1].content
        assert any(c.url.path.endswith("/sendMessage") and b"Approved" in c.content for c in calls)

        updates = await bot.get_updates(timeout=0)
        assert updates and updates[0]["update_id"] == 10
        assert bot._offset == 11
        assert await bot.run_polling(poll_timeout=0, once=True) == 1

        downloaded = await bot.download_voice("file-1")
        assert downloaded["ok"] is True and downloaded["bytes"] == 7
        assert Path(downloaded["local_path"]).read_bytes() == b"OGGDATA"
        Path(downloaded["local_path"]).unlink(missing_ok=True)
    finally:
        await client.aclose()

    unconfigured = TelegramBot(dry_run=False)
    assert (await unconfigured.send_message("1", "hello"))["error"] == "telegram_not_configured"


async def test_ntfy_real_transport_headers_and_unconfigured() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "x"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    notifier = NtfyNotifier(
        topic="forge", server="https://ntfy.example", token="ntfy-token", client=client
    )
    try:
        result = await notifier.send(
            "Sprint approved", "2 tasks", priority="high", tags=["white_check_mark"],
            click="https://forge.example/", actions=[{"action": "view", "label": "Open PWA", "url": "https://forge.example/"}],
        )
    finally:
        await client.aclose()
    assert result["sent"] is True and result["dry_run"] is False
    request = seen[0]
    assert str(request.url) == "https://ntfy.example/forge"
    assert request.headers["Priority"] == "high"
    assert request.headers["Title"] == "Sprint approved"
    assert "Open PWA" in request.headers["Actions"]
    assert request.headers["Authorization"] == "Bearer ntfy-token"

    empty = NtfyNotifier(topic="", dry_run=False)
    denied = await empty.send("x", "y")
    assert denied["sent"] is False and denied["error"] == "ntfy_not_configured"


# ------------------------------------------------------------ LLM planner
def test_parse_planner_json_strict_and_validation() -> None:
    raw = "```json\n" + json.dumps({
        "title": "Sprint",
        "tasks": [{"role": "backend", "action": "build", "goal": "Build API", "task_id": "t1"}],
    }) + "\n```"
    parsed = parse_planner_json(raw)
    assert parsed["tasks"][0]["goal"] == "Build API"
    with pytest.raises(Exception):
        parse_planner_json("no json here")
    with pytest.raises(Exception):
        parse_planner_json('{"tasks": [{"role": "backend", "goal": ""}]}')


class FakeRouter:
    def __init__(self, content: str | None = None, *, error: Exception | None = None) -> None:
        self.content = content or ""
        self.error = error
        self.calls = 0
        self.registry = load_roles()

    async def complete(self, role, messages, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.content)


async def test_llm_planner_and_deterministic_fallback(tmp_path: Path) -> None:
    db = Database(tmp_path / "planner.db")
    roles = load_roles()
    valid = json.dumps({
        "title": "LLM Sprint",
        "summary": "from model",
        "tasks": [
            {"role": "backend", "action": "build", "goal": "Build the billing API", "task_id": "b1"},
            {"role": "qa", "action": "test", "goal": "Test the billing API", "task_id": "q1", "depends_on": ["b1"]},
            {"role": "invalid-role", "action": "build", "goal": "drop me"},
        ],
    })
    router = FakeRouter(valid)
    card = await submit_meeting_async(
        db, "Human: Backend build the billing API. QA test it.", router=router, roles=roles, plan_id="sprint-llm"
    )
    assert router.calls == 1
    assert card["plan"]["compiled_by"] == "llm"
    tasks = card["plan"]["tasks"]
    assert [task["role"] for task in tasks] == ["backend", "qa"]
    assert any("billing" in task["goal"].lower() for task in tasks)

    broken = FakeRouter(error=RuntimeError("router down"))
    card2 = await submit_meeting_async(
        db, "Human: Backend build the export endpoint. QA test it.", router=broken, roles=roles, use_llm=True,
        plan_id="sprint-fallback",
    )
    assert broken.calls == 1
    assert card2["plan"]["compiled_by"] == "deterministic"
    assert "router down" in card2["planner_error"]
    assert len(card2["plan"]["tasks"]) == 2

    bad_json = FakeRouter("not json at all")
    card3 = await submit_meeting_async(
        db, "Human: Backend build the export endpoint.", router=bad_json, roles=roles, use_llm=True, plan_id="sprint-bad",
    )
    assert card3["plan"]["compiled_by"] == "deterministic" and card3["plan"]["tasks"]


# -------------------------------------------------------- voice real stack
def test_pcm16_to_wav_header() -> None:
    wav = pcm16_to_wav(b"\x00\x00" * 160, 16000)
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert len(wav) == 44 + 320


async def test_groq_whisper_and_kokoro_http_with_mock_transport() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "مرحبا يا فريق"})
        if request.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFFFAKEWAV")
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    asr = GroqWhisperASR(api_key="groq-key", client=client)
    kokoro = KokoroHTTPTTS(url="http://kokoro.local/v1/audio/speech", client=client)
    try:
        text = await asr.transcribe_audio(b"WEBMDATA", filename="voice.webm", content_type="audio/webm")
        assert text == "مرحبا يا فريق"
        asr_request = seen[0]
        assert asr_request.url == "https://api.groq.com/openai/v1/audio/transcriptions"
        assert asr_request.headers["Authorization"] == "Bearer groq-key"
        assert b"whisper-large-v3-turbo" in asr_request.content and b"voice.webm" in asr_request.content

        output = await kokoro("cto", "Design it")
        assert output["engine"] == "kokoro"
        assert base64.b64decode(output["audio"]) == b"RIFFFAKEWAV"
        assert seen[1].headers["Content-Type"] == "application/json"
    finally:
        await client.aclose()


class FakeGeminiSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.closed = False

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0.01)
        raise StopAsyncIteration


async def test_gemini_live_client_setup_audio_and_resumption() -> None:
    socket = FakeGeminiSocket()
    transcripts: list[tuple[str, str]] = []
    audio_out: list[tuple[bytes, int]] = []
    events: list[str] = []

    async def connect(url, **kwargs):
        return socket

    client = GeminiLiveClient(
        api_key="test-key",
        on_transcript=lambda speaker, text: transcripts.append((speaker, text)),
        on_audio=lambda pcm, rate: audio_out.append((pcm, rate)),
        on_event=lambda kind, data: events.append(kind),
        ws_connect=connect,
    )
    await client.connect()
    setup = socket.sent[0]["setup"]
    assert setup["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert setup["generationConfig"]["inputAudioTranscription"] == {}

    await client.send_audio(b"\x01\x02" * 8)
    assert socket.sent[1]["realtimeInput"]["mediaChunks"][0]["mimeType"] == "audio/pcm;rate=16000"
    await client.send_text("مرحبا")

    await client._handle_message(json.dumps({"setupComplete": {}}))
    assert client.ready.is_set() and "gemini.ready" in events
    pcm = b"\x10\x00" * 12
    await client._handle_message(json.dumps({
        "serverContent": {
            "inputTranscription": {"text": "hello"},
            "outputTranscription": {"text": "أهلا"},
            "modelTurn": {"parts": [{"inlineData": {
                "mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(pcm).decode("ascii"),
            }}]},
            "interrupted": True,
            "turnComplete": True,
        }
    }))
    assert transcripts == [("human", "hello"), ("agent", "أهلا")]
    assert audio_out == [(pcm, 24000)]
    assert "gemini.interrupted" in events and "gemini.turn_complete" in events

    await client._handle_message(json.dumps({"sessionResumptionUpdate": {"newHandle": "resume-1"}}))
    assert client.resume_handle == "resume-1"
    assert client.setup_message()["setup"]["sessionResumption"] == {"handle": "resume-1"}
    await client.close()
    assert socket.closed is True


async def test_llm_floor_coordinator_parses_json_and_falls_back(tmp_path: Path) -> None:
    roles = load_roles()
    replies = parse_floor_replies(
        '```json\n{"replies": [{"persona": "backend", "text": "Build it"}, {"persona": "bogus", "text": "x"}]}\n```',
        roles,
    )
    assert [(r.persona, r.text) for r in replies] == [("backend", "Build it")]

    fake = FakeRouter(json.dumps({"replies": [{"persona": "qa", "text": "Verified"}]}))
    coordinator = LLMFloorCoordinator(fake, roles)
    result = await coordinator.respond("QA verify it", [])
    assert fake.calls == 1 and result[0].persona == "qa" and result[0].text == "Verified"

    failing = LLMFloorCoordinator(FakeRouter(error=RuntimeError("down")), roles)
    fallback = await failing.respond("CTO plan it", [])
    assert fallback and fallback[0].persona == "cto" and "received" in fallback[0].text


async def test_default_tts_is_real_and_reports_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KOKORO_URL", raising=False)
    monkeypatch.delenv("FORGECORP_KOKORO_URL", raising=False)
    monkeypatch.delenv("FORGECORP_PIPER_MODEL", raising=False)
    tts = CompositeTTS(PiperTTS(binary="", model_path=""), KokoroHTTPTTS(url=""))
    assert tts.engine is None
    with pytest.raises(TTSUnavailable):
        await tts("cto", "hello")


# --------------------------------------------------------- boardroom WS
def test_boardroom_websocket_text_turn_and_end_meeting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_LIVE_API_KEY", raising=False)
    monkeypatch.setenv("FORGECORP_DISABLE_LLM_PLANNER", "1")
    db = Database(tmp_path / "room.db")
    roles = load_roles()
    app = create_app(
        db=db,
        roles=roles,
        telegram=TelegramBot(dry_run=True),
        notifier=NtfyNotifier(dry_run=True),
        voice_overrides={
            "tts": DryRunTTS(),
            "coordinator": lambda text, history: [PersonaReply("cto", f"Plan: {text}")],
        },
    )
    client = TestClient(app)

    with client.websocket_connect("/ws/boardroom") as websocket:
        hello = websocket.receive_json()
        assert hello["type"] == "boardroom.hello"
        assert {p["name"] for p in hello["personas"]} >= {"cto", "backend", "qa"}

        websocket.send_json({"type": "text", "text": "CTO design the export plan"})
        kinds: list[str] = []
        for _ in range(10):
            message = websocket.receive_json()
            kinds.append(message.get("kind") or message.get("type"))
            if message.get("type") == "boardroom.event" and message["kind"] == "tts.end":
                break
        assert "ingress.transcript" in kinds
        assert "coordinator.replies" in kinds
        assert "tts.start" in kinds

        websocket.send_json({"type": "end_meeting"})
        sprint = None
        for _ in range(10):
            message = websocket.receive_json()
            if message.get("type") == "boardroom.sprint":
                sprint = message
                break
        assert sprint is not None
        card = sprint["card"]
        assert card["plan"]["tasks"]
        assert card["plan"]["compiled_by"] == "deterministic"

    assert db.get_approval_card(card["card_id"])["status"] == "pending"


def test_fleet_and_memory_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    db = Database(tmp_path / "fleet.db")
    app = create_app(
        db=db,
        roles=load_roles(),
        telegram=TelegramBot(dry_run=True),
        notifier=NtfyNotifier(dry_run=True),
    )
    client = TestClient(app)
    for path in ["/api/cooldowns", "/api/worktrees", "/api/playbooks", "/api/audit", "/api/voice/stack"]:
        response = client.get(path)
        assert response.status_code == 200, path
    playbooks = client.get("/api/playbooks").json()["roles"]
    assert {"cto", "backend", "frontend", "qa"} <= {role["name"] for role in playbooks}
    fleet = client.get("/api/fleet").json()
    assert "freellmapi" in fleet and "harnesses" in fleet and "cooldowns" in fleet
    harness_names = {item["name"] for item in fleet["harnesses"]}
    assert {"opencode", "codex", "agy"} <= harness_names
