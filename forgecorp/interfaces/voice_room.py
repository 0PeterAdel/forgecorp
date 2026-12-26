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
import inspect
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Sequence

from forgecorp.routing.ladder import RoleRegistry, load_roles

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
            display = self.roles.roles[role_name].display_name
            replies.append(PersonaReply(role_name, f"{display}: received — {clip}"))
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
    ) -> None:
        self.roles = roles or load_roles()
        self.coordinator = coordinator or OfflineCoordinator(self.roles)
        self.tts = tts or DryRunTTS()
        self.stack = dict(stack) if stack else select_voice_stack()
        self.events: list[RoomEvent] = []
        self.history: list[dict[str, str]] = []
        self.queue: asyncio.Queue[PersonaReply] = asyncio.Queue()
        self.state = "idle"
        self._speech_task: asyncio.Task[None] | None = None
        self._ingress_active = False
        self.coordinator_calls = 0

    async def _emit(self, kind: str, **data: Any) -> None:
        self.events.append(RoomEvent(kind=kind, ts=time.monotonic(), data=data))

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
        output = self.tts(reply.persona, reply.text)
        if inspect.isawaitable(output):
            output = await output
        self.history.append({"role": reply.persona, "text": reply.text})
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
