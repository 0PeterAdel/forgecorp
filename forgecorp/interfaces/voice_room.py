"""Single-orchestrator Floor-Control voice room.

Invariants:
- ONE audio ingress and ONE coordinator call per user turn (never four parallel
  Realtime Voice WebSockets).
- Persona replies go through a serialized TTS queue.
- Barge-in cancels the active TTS immediately and drains queued speech.
- Primary backend: Gemini Live API. $0 fallback: Groq Whisper (ASR) +
  Pipecat Smart Turn (CPU turn detection) + Piper/Kokoro-82M (TTS).

The core is offline-testable with dry-run TTS and a deterministic coordinator.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Sequence

from forgecorp.routing.ladder import CapabilityRouter, RoleRegistry, load_roles

ALL_ROLE_NAMES = ("cto", "backend", "frontend", "analyst", "qa")

ROLE_PATTERNS: dict[str, list[str]] = {
    "cto": [r"(?<![\w])@?cto(?![\w])", r"المدير\s+التقني"],
    "backend": [r"(?<![\w])@?backend(?![\w])", r"الباك\s*اند", r"باك\s*اند"],
    "frontend": [r"(?<![\w])@?frontend(?![\w])", r"الفرونت\s*اند", r"الفرونت"],
    "analyst": [r"(?<![\w])@?analyst(?![\w])", r"المحلل"],
    "qa": [r"(?<![\w])@?qa(?![\w])", r"الجودة"],
}


class IngressBusy(RuntimeError):
    """A second concurrent audio ingress is not allowed."""


@dataclass(slots=True)
class PersonaReply:
    persona: str
    text: str


@dataclass(slots=True)
class RoomEvent:
    kind: str
    ts: float
    data: dict[str, Any] = field(default_factory=dict)


def select_voice_stack(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Select Gemini Live primary or the $0 fallback stack."""
    source = os.environ if env is None else env
    if source.get("GEMINI_LIVE_API_KEY") and not source.get("FORGECORP_FORCE_FREE_VOICE"):
        return {
            "mode": "gemini-live",
            "ingress": "gemini-live-websocket",
            "asr": "gemini-live-native",
            "turn_detection": "gemini-live-native",
            "tts": "gemini-live-native",
            "coordinator": "single-floor-control",
        }
    return {
        "mode": "free-fallback",
        "ingress": "single-audio-ingress",
        "asr": "groq-whisper-free",
        "turn_detection": "pipecat-smart-turn-cpu",
        "tts": "piper-or-kokoro-82m",
        "coordinator": "single-floor-control",
    }


class OfflineCoordinator:
    """Deterministic single-coordinator stand-in for tests and dry runs."""

    def __init__(self, roles: RoleRegistry | None = None) -> None:
        self.roles = roles or load_roles()
        self.calls = 0

    async def respond(self, transcript: str, history: Sequence[dict[str, str]]) -> list[PersonaReply]:
        self.calls += 1
        mentioned: list[tuple[int, str]] = []
        for role_name, patterns in ROLE_PATTERNS.items():
            if role_name not in self.roles.roles:
                continue
            positions = [
                match.start()
                for pattern in patterns
                for match in re.finditer(pattern, transcript, flags=re.IGNORECASE)
            ]
            if positions:
                mentioned.append((min(positions), role_name))
        mentioned.sort()
        role_names = [name for _, name in mentioned] or ["cto"]
        clip = " ".join(transcript.split())[:90]
        replies: list[PersonaReply] = []
        for role_name in role_names:
            replies.append(PersonaReply(role_name, f"received — {clip}"))
        return replies


TTSHook = Callable[[str, str], Any]
CoordinatorHook = Callable[[str, Sequence[dict[str, str]]], Any]


class DryRunTTS:
    """Records speech without producing audio."""

    def __init__(self, latency_seconds: float = 0.0) -> None:
        self.latency_seconds = latency_seconds
        self.spoken: list[dict[str, str]] = []

    async def __call__(self, persona: str, text: str) -> dict[str, Any]:
        if self.latency_seconds:
            await asyncio.sleep(self.latency_seconds)
        self.spoken.append({"persona": persona, "text": text})
        return {"audio_bytes": len(text.encode("utf-8")), "engine": "dry-run"}


class VoiceRoom:
    """Single floor-control coordinator + serialized persona TTS queue."""

    def __init__(
        self,
        *,
        roles: RoleRegistry | None = None,
        coordinator: CoordinatorHook | OfflineCoordinator | None = None,
        tts: TTSHook | DryRunTTS | None = None,
        stack: Mapping[str, str] | None = None,
        asr: Any = None,
        on_audio: Callable[[str, dict[str, Any]], Any] | None = None,
        on_event: Callable[[RoomEvent], Any] | None = None,
    ) -> None:
        self.roles = roles or load_roles()
        self.stack = dict(stack) if stack else select_voice_stack()
        self.coordinator = coordinator or OfflineCoordinator(self.roles)
        self.tts = tts if tts is not None else build_tts_from_env()
        self.asr = asr
        self.on_audio = on_audio
        self.on_event = on_event
        self.events: list[RoomEvent] = []
        self.history: list[dict[str, str]] = []
        self.queue: asyncio.Queue[PersonaReply] = asyncio.Queue()
        self.state = "idle"
        self._speech_task: asyncio.Task[None] | None = None
        self._ingress_active = False
        self.coordinator_calls = 0

    @classmethod
    def from_env(
        cls,
        *,
        roles: RoleRegistry | None = None,
        router: CapabilityRouter | None = None,
        asr: Any = None,
        tts: Any = None,
        coordinator: Any = None,
        on_audio: Callable[[str, dict[str, Any]], Any] | None = None,
        on_event: Callable[[RoomEvent], Any] | None = None,
    ) -> "VoiceRoom":
        """Build a room with the real LLM coordinator / TTS / ASR stack."""
        registry = roles or load_roles()
        stack = select_voice_stack()
        resolved_coordinator = coordinator
        if resolved_coordinator is None:
            resolved_coordinator = (
                LLMFloorCoordinator(router, registry) if router is not None else OfflineCoordinator(registry)
            )
        return cls(
            roles=registry,
            coordinator=resolved_coordinator,
            tts=tts if tts is not None else build_tts_from_env(),
            stack=stack,
            asr=asr if asr is not None else GroqWhisperASR(),
            on_audio=on_audio,
            on_event=on_event,
        )

    async def _emit(self, kind: str, **data: Any) -> None:
        event = RoomEvent(kind=kind, ts=time.monotonic(), data=data)
        self.events.append(event)
        if self.on_event is not None:
            result = self.on_event(event)
            if inspect.isawaitable(result):
                await result

    async def transcribe_and_ingest(self, pcm: bytes, *, sample_rate: int = 16000) -> list[PersonaReply]:
        """Transcribe a PCM16 utterance with the ASR backend and route one turn."""
        if self.asr is None:
            raise RuntimeError("no ASR backend configured (set GROQ_API_KEY for the $0 fallback)")
        transcript = await self.asr.transcribe(pcm, sample_rate=sample_rate)
        if not transcript:
            return []
        return await self.ingest_audio(transcript)

    @property
    def ingress_active(self) -> bool:
        return self._ingress_active

    async def _coordinate(self, text: str) -> list[PersonaReply]:
        self.coordinator_calls += 1
        if hasattr(self.coordinator, "respond"):
            result = self.coordinator.respond(text, list(self.history))  # type: ignore[union-attr]
        else:
            result = self.coordinator(text, list(self.history))
        if inspect.isawaitable(result):
            result = await result
        replies: list[PersonaReply] = []
        for item in result or []:
            if isinstance(item, PersonaReply):
                replies.append(item)
            elif isinstance(item, Mapping):
                replies.append(PersonaReply(str(item.get("persona", "cto")), str(item.get("text", ""))))
        return replies

    async def ingest_audio(self, transcript: str) -> list[PersonaReply]:
        """Single audio ingress: transcript -> one coordinator call -> TTS queue."""
        if self._ingress_active:
            raise IngressBusy("another audio ingress is active; the room has one floor-control ingress")
        self._ingress_active = True
        try:
            text = " ".join(transcript.split())
            if not text:
                return []
            self.history.append({"role": "human", "text": text})
            await self._emit("ingress.transcript", text=text)
            replies = await self._coordinate(text)
            await self._emit("coordinator.replies", count=len(replies),
                             personas=[reply.persona for reply in replies])
            for reply in replies:
                await self.queue.put(reply)
            self._ensure_worker()
            return replies
        finally:
            self._ingress_active = False

    def _ensure_worker(self) -> None:
        if self._speech_task is None or self._speech_task.done():
            self._speech_task = asyncio.create_task(self._speech_worker())

    async def _speech_worker(self) -> None:
        while True:
            reply = await self.queue.get()
            try:
                await self._speak_one(reply)
            except asyncio.CancelledError:
                await self._emit("tts.cancelled", persona=reply.persona, text=reply.text)
                raise
            finally:
                self.queue.task_done()

    async def _speak_one(self, reply: PersonaReply) -> None:
        self.state = "speaking"
        await self._emit("tts.start", persona=reply.persona, text=reply.text)
        try:
            output = self.tts(reply.persona, reply.text)
            if inspect.isawaitable(output):
                output = await output
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - TTS failure must not wedge the room
            self.history.append({"role": reply.persona, "text": reply.text})
            await self._emit("tts.error", persona=reply.persona, error=str(exc)[:200])
            output = None
        if output is None:
            if self.queue.empty():
                self.state = "idle"
                await self._emit("state.idle")
            return
        self.history.append({"role": reply.persona, "text": reply.text})
        if self.on_audio is not None and isinstance(output, dict):
            try:
                result = self.on_audio(reply.persona, output)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - client disconnect must not kill the worker
                pass
        await self._emit("tts.end", persona=reply.persona, output=output if isinstance(output, dict) else None)
        if self.queue.empty():
            self.state = "idle"
            await self._emit("state.idle")

    async def barge_in(self) -> dict[str, Any]:
        """Immediately cancel active TTS and drain the queued speech."""
        dropped: list[PersonaReply] = []
        while True:
            try:
                dropped.append(self.queue.get_nowait())
                self.queue.task_done()
            except asyncio.QueueEmpty:
                break
        task = self._speech_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.state = "idle"
        self._speech_task = None
        await self._emit("barge_in", dropped=len(dropped))
        return {"cancelled": True, "dropped": [reply.persona for reply in dropped], "state": self.state}

    async def wait_until_idle(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.queue.empty() and self.state == "idle":
                return True
            await asyncio.sleep(0.005)
        return False

    async def close(self) -> None:
        task = self._speech_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._speech_task = None

    def event_kinds(self) -> list[str]:
        return [event.kind for event in self.events]


# ---------------------------------------------------------------- real stack
class ASRUnavailable(RuntimeError):
    pass


class TTSUnavailable(RuntimeError):
    pass


async def _invoke(callback: Any, *args: Any) -> Any:
    if callback is None:
        return None
    result = callback(*args)
    if inspect.isawaitable(result):
        return await result
    return result


def pcm16_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw PCM16 mono bytes in a WAV container for speech APIs."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class GroqWhisperASR:
    """$0 fallback ASR: Groq Whisper ``whisper-large-v3-turbo`` multipart HTTP."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        client: Any = None,
        timeout: float = 60.0,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("GROQ_API_KEY", "")
        self.model = model or os.environ.get("FORGECORP_GROQ_ASR_MODEL", "whisper-large-v3-turbo")
        self.base_url = (
            base_url or os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
        ).rstrip("/")
        self.client = client
        self.timeout = timeout

    async def transcribe(self, pcm: bytes, *, sample_rate: int = 16000, language: str | None = None) -> str:
        return await self.transcribe_audio(
            pcm16_to_wav(pcm, sample_rate), filename="utterance.wav", content_type="audio/wav", language=language
        )

    async def transcribe_audio(
        self,
        audio: bytes,
        *,
        filename: str = "utterance.webm",
        content_type: str = "audio/webm",
        language: str | None = None,
    ) -> str:
        """Transcribe an encoded audio blob (webm/ogg/wav) with Groq Whisper."""
        if not self.api_key:
            raise ASRUnavailable("GROQ_API_KEY is not configured")
        import httpx

        data: dict[str, str] = {"model": self.model, "response_format": "json"}
        if language:
            data["language"] = language
        headers = {"Authorization": f"Bearer {self.api_key}"}
        client = self.client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.post(
                f"{self.base_url}/audio/transcriptions",
                headers=headers,
                data=data,
                files={"file": (filename, audio, content_type)},
            )
            response.raise_for_status()
            body = response.json()
            return str(body.get("text") or "").strip()
        finally:
            if owned:
                await client.aclose()


class PiperTTS:
    """Piper local neural TTS subprocess (``piper --model ... --output-raw``)."""

    def __init__(
        self,
        *,
        binary: str | None = None,
        model_path: str | None = None,
        sample_rate: int | None = None,
    ) -> None:
        self.binary = binary or os.environ.get("FORGECORP_PIPER_BIN") or shutil.which("piper") or ""
        self.model_path = model_path or os.environ.get("FORGECORP_PIPER_MODEL", "")
        self.sample_rate = int(sample_rate or os.environ.get("FORGECORP_PIPER_SAMPLE_RATE", "22050"))

    def available(self) -> bool:
        return bool(self.binary and self.model_path and Path(self.model_path).exists())

    async def __call__(self, persona: str, text: str) -> dict[str, Any]:
        if not self.available():
            raise TTSUnavailable("Piper binary/model not configured")
        process = await asyncio.create_subprocess_exec(
            self.binary,
            "--model",
            self.model_path,
            "--output-raw",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate(text.encode("utf-8"))
        if process.returncode != 0:
            raise TTSUnavailable(f"piper failed: {stderr.decode('utf-8', errors='replace')[:200]}")
        return {
            "engine": "piper",
            "audio": base64.b64encode(stdout).decode("ascii"),
            "sample_rate": self.sample_rate,
            "audio_bytes": len(stdout),
            "mime": "audio/pcm",
        }


class KokoroHTTPTTS:
    """Kokoro-82M TTS over HTTP (OpenAI-compatible ``/v1/audio/speech``)."""

    def __init__(
        self,
        *,
        url: str | None = None,
        model: str | None = None,
        voice: str | None = None,
        api_key: str | None = None,
        client: Any = None,
        timeout: float = 60.0,
    ) -> None:
        self.url = url or os.environ.get("KOKORO_URL") or os.environ.get("FORGECORP_KOKORO_URL", "")
        self.model = model or os.environ.get("FORGECORP_KOKORO_MODEL", "kokoro")
        self.voice = voice or os.environ.get("FORGECORP_KOKORO_VOICE", "af_heart")
        self.api_key = api_key if api_key is not None else os.environ.get("KOKORO_API_KEY", "")
        self.client = client
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.url)

    async def __call__(self, persona: str, text: str) -> dict[str, Any]:
        if not self.available():
            raise TTSUnavailable("KOKORO_URL is not configured")
        import httpx

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": "wav",
        }
        client = self.client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.post(self.url, json=payload, headers=headers)
            response.raise_for_status()
            audio = response.content
            return {
                "engine": "kokoro",
                "audio": base64.b64encode(audio).decode("ascii"),
                "sample_rate": 24000,
                "audio_bytes": len(audio),
                "mime": "audio/wav",
            }
        finally:
            if owned:
                await client.aclose()


class CompositeTTS:
    """Prefer local Piper, then Kokoro HTTP. Raises when neither is configured."""

    def __init__(self, piper: PiperTTS | None = None, kokoro: KokoroHTTPTTS | None = None) -> None:
        self.piper = piper or PiperTTS()
        self.kokoro = kokoro or KokoroHTTPTTS()

    @property
    def engine(self) -> str | None:
        if self.piper.available():
            return "piper"
        if self.kokoro.available():
            return "kokoro"
        return None

    async def __call__(self, persona: str, text: str) -> dict[str, Any]:
        if self.piper.available():
            return await self.piper(persona, text)
        if self.kokoro.available():
            return await self.kokoro(persona, text)
        raise TTSUnavailable(
            "No TTS backend configured: set FORGECORP_PIPER_BIN + FORGECORP_PIPER_MODEL or KOKORO_URL"
        )


def build_tts_from_env() -> CompositeTTS:
    return CompositeTTS()


DEFAULT_BOARDROOM_PROMPT = (
    "You are @CTO in a ForgeCorp boardroom with employees @CTO, @Backend, @Frontend, @Analyst, @QA. "
    "You are the single floor-control moderator. Reply in the user's language (Arabic or English, "
    "code-switching is fine). Keep replies short because they are spoken. Address only the roles "
    "that the user mentioned; default to @CTO when nobody is named."
)


class LLMFloorCoordinator:
    """Single floor-control moderator backed by ``routing/ladder.py``."""

    def __init__(
        self,
        router: CapabilityRouter,
        roles: RoleRegistry | None = None,
        *,
        fallback: OfflineCoordinator | None = None,
        role: str = "cto",
    ) -> None:
        self.router = router
        self.roles = roles or router.registry
        self.fallback = fallback or OfflineCoordinator(self.roles)
        self.role = role if role in self.roles.roles else next(iter(self.roles.roles))

    async def respond(self, transcript: str, history: Sequence[dict[str, str]]) -> list[PersonaReply]:
        roles_text = "; ".join(
            f"{cfg.display_name} ({name}): {cfg.persona}" for name, cfg in self.roles.roles.items()
        )
        system = (
            DEFAULT_BOARDROOM_PROMPT
            + " Employee roster: "
            + roles_text
            + ' Respond with ONLY strict JSON: {"replies": [{"persona": "cto|backend|frontend|analyst|qa", '
            '"text": "..."}]}. One reply per mentioned role. No prose outside JSON.'
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in list(history)[-12:]:
            speaker = str(item.get("role", "human"))
            messages.append({
                "role": "assistant" if speaker in self.roles.roles else "user",
                "content": str(item.get("text", "")),
            })
        messages.append({"role": "user", "content": transcript})
        try:
            result = await asyncio.wait_for(
                self.router.complete(self.role, messages, temperature=0.3, max_tokens=1200),
                timeout=float(os.environ.get("FORGECORP_FLOOR_TIMEOUT", "45")),
            )
            replies = parse_floor_replies(result.content, self.roles)
            if replies:
                return replies
        except Exception:  # noqa: BLE001 - keep the room responsive on model failure
            pass
        return await self.fallback.respond(transcript, history)


def parse_floor_replies(text: str, roles: RoleRegistry) -> list[PersonaReply]:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end < start:
        return []
    payload = json.loads(cleaned[start : end + 1])
    items = payload.get("replies") if isinstance(payload, dict) else payload
    replies: list[PersonaReply] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        persona = str(item.get("persona", "cto")).lower().lstrip("@")
        if persona not in roles.roles:
            continue
        body = " ".join(str(item.get("text", "")).split())
        if body:
            replies.append(PersonaReply(persona, body))
    return replies


class GeminiLiveClient:
    """Primary voice mode: Gemini Live API ``BidiGenerateContent`` WebSocket.

    16 kHz PCM16 audio in, 24 kHz PCM16 audio out, native Arabic/English
    code-switching, and ``sessionResumption`` handle tracking.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        url: str | None = None,
        system_instruction: str | None = None,
        on_transcript: Callable[[str, str], Any] | None = None,
        on_audio: Callable[[bytes, int], Any] | None = None,
        on_event: Callable[[str, dict[str, Any]], Any] | None = None,
        ws_connect: Any = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_LIVE_API_KEY", "")
        self.model = model or os.environ.get(
            "FORGECORP_GEMINI_LIVE_MODEL", "models/gemini-2.0-flash-exp"
        )
        self.url = url or os.environ.get("FORGECORP_GEMINI_LIVE_URL") or (
            "wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
            f"?key={self.api_key}"
        )
        self.system_instruction = system_instruction or DEFAULT_BOARDROOM_PROMPT
        self.on_transcript = on_transcript
        self.on_audio = on_audio
        self.on_event = on_event
        self._ws_connect = ws_connect
        self._ws: Any = None
        self._receive_task: asyncio.Task[None] | None = None
        self.resume_handle: str | None = None
        self.ready = asyncio.Event()

    def setup_message(self) -> dict[str, Any]:
        setup: dict[str, Any] = {
            "model": self.model,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": os.environ.get("FORGECORP_GEMINI_VOICE", "Aoede")}}
                },
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
            },
            "systemInstruction": {"parts": [{"text": self.system_instruction}]},
        }
        if self.resume_handle:
            setup["sessionResumption"] = {"handle": self.resume_handle}
        return {"setup": setup}

    async def _emit(self, kind: str, **data: Any) -> None:
        await _invoke(self.on_event, kind, data)

    async def connect(self) -> "GeminiLiveClient":
        if not self.api_key and "key=" not in self.url:
            raise RuntimeError("GEMINI_LIVE_API_KEY is not configured")
        connector = self._ws_connect
        if connector is None:
            import websockets

            connector = websockets.connect
        self._ws = await connector(self.url, max_size=16 * 1024 * 1024)
        await self._ws.send(json.dumps(self.setup_message()))
        self._receive_task = asyncio.create_task(self._receive_loop())
        await self._emit("gemini.connecting", model=self.model)
        return self

    async def send_audio(self, pcm16: bytes, *, sample_rate: int = 16000) -> None:
        if self._ws is None:
            raise RuntimeError("GeminiLiveClient is not connected")
        message = {
            "realtimeInput": {
                "mediaChunks": [{
                    "mimeType": f"audio/pcm;rate={sample_rate}",
                    "data": base64.b64encode(pcm16).decode("ascii"),
                }]
            }
        }
        await self._ws.send(json.dumps(message))

    async def send_text(self, text: str) -> None:
        if self._ws is None:
            raise RuntimeError("GeminiLiveClient is not connected")
        message = {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turnComplete": True,
            }
        }
        await self._ws.send(json.dumps(message))

    async def _receive_loop(self) -> None:
        try:
            async for raw in self._ws:
                await self._handle_message(raw)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - surface socket errors as events
            await self._emit("gemini.error", error=str(exc)[:200])

    async def _handle_message(self, raw: Any) -> None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            return
        if "setupComplete" in data:
            self.ready.set()
            await self._emit("gemini.ready", model=self.model)
            return
        resumption = data.get("sessionResumptionUpdate") or {}
        handle = resumption.get("newHandle")
        if handle:
            self.resume_handle = str(handle)
            await self._emit("gemini.resumption", handle=self.resume_handle)
        content = data.get("serverContent") or {}
        if content.get("interrupted"):
            await self._emit("gemini.interrupted")
        input_text = (content.get("inputTranscription") or {}).get("text")
        if input_text:
            await _invoke(self.on_transcript, "human", str(input_text))
        output_text = (content.get("outputTranscription") or {}).get("text")
        if output_text:
            await _invoke(self.on_transcript, "agent", str(output_text))
        for part in ((content.get("modelTurn") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data") or {}
            mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
            encoded = inline.get("data")
            if encoded and mime.startswith("audio/pcm"):
                match = re.search(r"rate=(\d+)", mime)
                rate = int(match.group(1)) if match else 24000
                try:
                    pcm = base64.b64decode(encoded)
                except Exception:  # noqa: BLE001
                    continue
                await _invoke(self.on_audio, pcm, rate)
        if content.get("turnComplete"):
            await self._emit("gemini.turn_complete")
        if data.get("goAway"):
            await self._emit("gemini.go_away", time_left=data.get("goAway"))

    async def close(self) -> None:
        task = self._receive_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._receive_task = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        self._ws = None
