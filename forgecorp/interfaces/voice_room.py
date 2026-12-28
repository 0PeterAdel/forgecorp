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
    "cto": [r"(?<![\w])@?cto(?![\w])", r"(?<![\w])@?architect(?![\w])", r"المدير\s+التقني", r"معماري"],
    "backend": [r"(?<![\w])@?backend(?![\w])", r"(?<![\w])@?devops(?![\w])", r"(?<![\w])@?security(?![\w])", r"الباك\s*اند", r"باك\s*اند"],
    "frontend": [r"(?<![\w])@?frontend(?![\w])", r"(?<![\w])@?ui(?![\w])", r"الفرونت\s*اند", r"الفرونت"],
    "analyst": [r"(?<![\w])@?analyst(?![\w])", r"(?<![\w])@?pm(?![\w])", r"المحلل", r"مدير\s+المنتج"],
    "qa": [r"(?<![\w])@?qa(?![\w])", r"(?<![\w])@?quality(?![\w])", r"الجودة"],
}

EXPLICIT_MENTION_ALIASES: dict[str, str] = {
    "cto": "cto",
    "architect": "cto",
    "techlead": "cto",
    "المدير_التقني": "cto",
    "معماري": "cto",
    "backend": "backend",
    "api": "backend",
    "devops": "backend",
    "security": "backend",
    "sec": "backend",
    "باك": "backend",
    "الباك_اند": "backend",
    "frontend": "frontend",
    "ui": "frontend",
    "ux": "frontend",
    "design": "frontend",
    "فرونت": "frontend",
    "الفرونت_اند": "frontend",
    "analyst": "analyst",
    "pm": "analyst",
    "product": "analyst",
    "بي_ام": "analyst",
    "المحلل": "analyst",
    "qa": "qa",
    "test": "qa",
    "tester": "qa",
    "quality": "qa",
    "الجودة": "qa",
}

ALL_MENTION_ALIASES: frozenset[str] = frozenset({
    "all", "team", "everyone", "الكل", "الفريق",
})

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-z]{2,}")
_EXPLICIT_MENTION_RE = re.compile(r"(?<![\w@])@([\w\u0600-\u06FF_]+)", flags=re.IGNORECASE)
_DECISION_LINE_RE = re.compile(
    r"(?:(?<![\w])(?:decision|decided|agreed|approved|go/no-go|final verdict)(?![\w])\s*[:\-–—]|"
    r"(?<![\w])(?:decision|final verdict)\s+(?:is|to)\s+|"
    r"(?:قرار|تم\s+الاتفاق|اتفقنا|نعتمد|اعتمدنا)\s*[:\-–—]?)\s*(.+)",
    flags=re.IGNORECASE,
)
_SPRINT_INTENT_RE = re.compile(
    r"(?:compile|create|start|launch|plan)\s+(?:a\s+|the\s+)?sprint|"
    r"sprint\s+contract|end\s+meeting|ابدا\s+سبرنت|اعمل\s+سبرنت|سبرنت|خطة\s+السبرنت",
    flags=re.IGNORECASE,
)


def detect_language_code(text: str) -> str:
    """Detect whether text is Arabic ('ar'), English ('en'), or code-switched ('mixed')."""
    has_ar = bool(_ARABIC_RE.search(text))
    has_en = bool(_LATIN_RE.search(text))
    if has_ar and has_en:
        return "mixed"
    if has_ar:
        return "ar"
    return "en"


def parse_direct_mentions(
    transcript: str,
    roles: RoleRegistry | None = None,
    *,
    extra_handles: Sequence[str] | None = None,
) -> list[str]:
    """Extract ordered deduplicated active role/employee slugs from explicit ``@handle`` mentions."""
    registry = roles or load_roles()
    extras = {str(h).strip().lstrip("@").lower() for h in (extra_handles or ()) if str(h).strip()}
    valid_roles = list(registry.roles) + [h for h in sorted(extras) if h not in registry.roles]
    ordered: list[str] = []
    for match in _EXPLICIT_MENTION_RE.finditer(transcript or ""):
        token = match.group(1).strip().lower()
        if token in ALL_MENTION_ALIASES:
            for name in valid_roles:
                if name not in ordered:
                    ordered.append(name)
            continue
        mapped = EXPLICIT_MENTION_ALIASES.get(token)
        if mapped and mapped in registry.roles and mapped not in ordered:
            ordered.append(mapped)
        elif (token in registry.roles or token in extras) and token not in ordered:
            ordered.append(token)
    return ordered


def extract_decisions(text: str, *, owner: str = "cto", limit: int = 4) -> list[dict[str, Any]]:
    """Extract structured bilingual Arabic/English Decision Highlights from text."""
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    clean_owner = str(owner or "cto").lower().lstrip("@")
    for raw_line in re.split(r"[\n.!؟;؛]+", str(text or "")):
        line = " ".join(raw_line.split()).strip()
        if len(line) < 10:
            continue
        match = _DECISION_LINE_RE.search(line)
        if not match:
            continue
        body = " ".join(match.group(1).split()).strip(" .:-–—")
        if len(body) < 4:
            body = line[:140]
        title = body[:96]
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        mentioned = parse_direct_mentions(line)
        results.append({
            "id": f"dec-{abs(hash((clean_owner, key))) % 10_000_000:07d}",
            "title": title,
            "owner": mentioned[0] if mentioned else clean_owner,
            "rationale": line[:220],
            "status": "agreed",
            "language": detect_language_code(line),
            "ts": time.strftime("%H:%M"),
        })
        if len(results) >= limit:
            break
    return results


def deterministic_floor_route(transcript: str, roles: RoleRegistry | None = None) -> dict[str, Any]:
    """Sub-2ms deterministic floor router fallback returning strict structured metadata."""
    registry = roles or load_roles()
    direct = parse_direct_mentions(transcript, registry)
    if direct:
        speakers = direct
    else:
        mentioned: list[tuple[int, str]] = []
        for role_name, patterns in ROLE_PATTERNS.items():
            if role_name not in registry.roles:
                continue
            positions = [
                match.start()
                for pattern in patterns
                for match in re.finditer(pattern, transcript, flags=re.IGNORECASE)
            ]
            if positions:
                mentioned.append((min(positions), role_name))
        mentioned.sort()
        speakers = [name for _, name in mentioned]
    if not speakers:
        # Light keyword intent routing when nobody is explicitly named.
        low = transcript.lower()
        if any(w in low for w in ("ui", "css", "react", "page", "screen", "button", "تصميم", "واجهة", "صفحة")):
            if "frontend" in registry.roles:
                speakers.append("frontend")
        if any(w in low for w in ("api", "database", "sql", "server", "endpoint", "auth", "سيرفر", "داتابيز", "قاعدة")):
            if "backend" in registry.roles:
                speakers.append("backend")
        if any(w in low for w in ("test", "bug", "verify", "regression", "pytest", "اختبار", "تست", "فحص")):
            if "qa" in registry.roles:
                speakers.append("qa")
        if any(w in low for w in ("scope", "spec", "metric", "kpi", "user story", "تحليل", "متطلبات")):
            if "analyst" in registry.roles:
                speakers.append("analyst")
    if not speakers:
        default_role = "cto" if "cto" in registry.roles else next(iter(registry.roles))
        speakers = [default_role]
    should_compile = bool(_SPRINT_INTENT_RE.search(transcript))
    intent = "compile_sprint" if should_compile else ("direct_mention" if direct else "discuss")
    lang = detect_language_code(transcript)
    clip = " ".join(transcript.split())[:110]
    return {
        "speakers": speakers,
        "intent": intent,
        "language": lang,
        "should_compile_sprint": should_compile,
        "summary": clip,
    }


def _role_fallback_text(role_name: str, transcript: str, lang: str, direct: bool = False) -> str:
    clip = " ".join(transcript.split())[:110]
    is_ar = lang == "ar"
    if is_ar:
        role_notes = {
            "cto": f"تم الاستلام مباشرة ({clip}). سنبدأ بتحديد المعمارية والخطوات الأساسية ونوزع المهام على الفريق.",
            "backend": f"تم الاستلام ({clip}). جاهز لبناء الـ API وقواعد البيانات مع التحقق والأمان.",
            "frontend": f"تم الاستلام ({clip}). سأهتم بتصميم الواجهة والتفاعل مع الحفاظ على السلاسة.",
            "analyst": f"تم الاستلام ({clip}). سأراجع المتطلبات ومعايير القبول وأحدد الأولويات.",
            "qa": f"تم الاستلام ({clip}). سأجهز حالات الاختبار وأتأكد من تغطية الحالات الحدية.",
        }
        return role_notes.get(role_name, f"تم الاستلام — {clip}")
    prefix = "direct mention received" if direct else "received"
    role_notes_en = {
        "cto": f"CTO {prefix}: \"{clip}\". I'll lock architecture decisions, owners, and sequencing for the team.",
        "backend": f"Backend {prefix}: \"{clip}\". Ready to implement the API, persistence, and guardrails.",
        "frontend": f"Frontend {prefix}: \"{clip}\". I'll handle the Liquid Glass UI layout, interactions, and responsiveness.",
        "analyst": f"Analyst {prefix}: \"{clip}\". I'll clarify requirements, scope boundaries, and acceptance criteria.",
        "qa": f"QA {prefix}: \"{clip}\". I'll define verification checks and catch edge cases before ship.",
    }
    return role_notes_en.get(role_name, f"{prefix} — {clip}")


class IngressBusy(RuntimeError):
    """A second concurrent audio ingress is not allowed."""


@dataclass(slots=True)
class PersonaReply:
    persona: str
    text: str
    routed_via: str = "coordinator"
    provider_slug: str = ""
    model_id: str = ""
    latency_ms: int = 0
    decisions: list[dict[str, Any]] = field(default_factory=list)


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
        self.decisions: list[dict[str, Any]] = []
        self.muted_roles: set[str] = set()
        self.participant_states: dict[str, str] = {name: "idle" for name in self.roles.roles}
        self.last_route: dict[str, Any] = {}
        self.queue: asyncio.Queue[PersonaReply] = asyncio.Queue()
        self.state = "idle"
        self._speech_task: asyncio.Task[None] | None = None
        self._ingress_active = False
        self.coordinator_calls = 0

    def set_role_muted(self, role_name: str, muted: bool) -> None:
        role = str(role_name or "").strip().lower().lstrip("@")
        if role not in self.roles.roles:
            return
        if muted:
            self.muted_roles.add(role)
            self.participant_states[role] = "muted"
        else:
            self.muted_roles.discard(role)
            if self.participant_states.get(role) == "muted":
                self.participant_states[role] = "idle"

    @classmethod
    def from_env(
        cls,
        *,
        roles: RoleRegistry | None = None,
        router: CapabilityRouter | None = None,
        asr: Any = None,
        tts: Any = None,
        coordinator: Any = None,
        settings_getter: Callable[[], dict[str, Any]] | None = None,
        on_audio: Callable[[str, dict[str, Any]], Any] | None = None,
        on_event: Callable[[RoomEvent], Any] | None = None,
    ) -> "VoiceRoom":
        """Build a room with the real LLM coordinator / TTS / ASR stack."""
        registry = roles or load_roles()
        stack = select_voice_stack()
        resolved_coordinator = coordinator
        if resolved_coordinator is None:
            resolved_coordinator = (
                LLMFloorCoordinator(router, registry, settings_getter=settings_getter)
                if router is not None
                else OfflineCoordinator(registry)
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
            direct_targets = parse_direct_mentions(text, self.roles)
            thinking_targets = direct_targets or (["cto"] if "cto" in self.roles.roles else list(self.roles.roles)[:1])
            for target in thinking_targets:
                if target not in self.muted_roles:
                    self.participant_states[target] = "thinking"
                    await self._emit("participant.state", persona=target, status="thinking")
            replies = await self._coordinate(text)
            route_meta = dict(getattr(self.coordinator, "last_route", None) or {})
            if not route_meta:
                route_meta = deterministic_floor_route(text, self.roles)
                route_meta["routed_via"] = replies[0].routed_via if replies else "coordinator"
            self.last_route = route_meta
            for target in thinking_targets:
                if target not in {r.persona for r in replies}:
                    next_state = "muted" if target in self.muted_roles else "idle"
                    self.participant_states[target] = next_state
                    await self._emit("participant.state", persona=target, status=next_state)
            await self._emit(
                "coordinator.replies",
                count=len(replies),
                personas=[reply.persona for reply in replies],
                routed_via=route_meta.get("routed_via", "coordinator"),
                dispatch_ms=route_meta.get("dispatch_ms", 0),
                intent=route_meta.get("intent", "discuss"),
                language=route_meta.get("language", detect_language_code(text)),
                should_compile_sprint=bool(route_meta.get("should_compile_sprint")),
                summary=route_meta.get("summary", ""),
            )
            # Capture decisions from replies without duplicating titles.
            existing_titles = {str(d.get("title", "")).lower() for d in self.decisions}
            for reply in replies:
                candidates = list(reply.decisions) if reply.decisions else extract_decisions(reply.text, owner=reply.persona)
                for dec in candidates:
                    key = str(dec.get("title", "")).lower()
                    if key and key not in existing_titles:
                        existing_titles.add(key)
                        self.decisions.append(dec)
                        await self._emit("boardroom.decision", decision=dec)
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
        is_muted = reply.persona in self.muted_roles
        self.state = "speaking"
        self.participant_states[reply.persona] = "muted" if is_muted else "speaking"
        await self._emit(
            "tts.start",
            persona=reply.persona,
            text=reply.text,
            routed_via=reply.routed_via,
            provider_slug=reply.provider_slug,
            model_id=reply.model_id,
            latency_ms=reply.latency_ms,
            muted=is_muted,
        )
        if is_muted:
            self.history.append({"role": reply.persona, "text": reply.text})
            await self._emit("tts.end", persona=reply.persona, output=None, muted=True)
            if self.queue.empty():
                self.state = "idle"
                await self._emit("state.idle")
            return
        try:
            output = self.tts(reply.persona, reply.text)
            if inspect.isawaitable(output):
                output = await output
        except asyncio.CancelledError:
            self.participant_states[reply.persona] = "idle"
            raise
        except Exception as exc:  # noqa: BLE001 - TTS failure must not wedge the room
            self.history.append({"role": reply.persona, "text": reply.text})
            await self._emit("tts.error", persona=reply.persona, error=str(exc)[:200])
            output = None
        if output is None:
            self.participant_states[reply.persona] = "idle"
            await self._emit("participant.state", persona=reply.persona, status="idle")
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
        self.participant_states[reply.persona] = "idle"
        await self._emit("tts.end", persona=reply.persona, output=output if isinstance(output, dict) else None)
        await self._emit("participant.state", persona=reply.persona, status="idle")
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
    """Fast JSON-strict single floor-control moderator with direct @agent bypass."""

    def __init__(
        self,
        router: CapabilityRouter,
        roles: RoleRegistry | None = None,
        *,
        fallback: OfflineCoordinator | None = None,
        role: str = "cto",
        settings_getter: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.router = router
        self.roles = roles or router.registry
        self.fallback = fallback or OfflineCoordinator(self.roles)
        self.role = role if role in self.roles.roles else next(iter(self.roles.roles))
        self.settings_getter = settings_getter
        self.last_route: dict[str, Any] = {}

    def _runtime_meta(self, persona: str) -> dict[str, Any]:
        resolver = getattr(self.router, "resolve_role_runtime", None)
        if resolver is not None:
            try:
                return dict(resolver(persona))
            except Exception:  # noqa: BLE001
                pass
        return {"provider_slug": "freellmapi", "provider_name": "ORX Gateway", "model_id": "", "latency_ms": 0}

    def _coordinator_settings(self) -> tuple[str | None, str | None, float]:
        cfg = self.settings_getter() if self.settings_getter is not None else {}
        prov = str(cfg.get("floor_coordinator_provider") or "").strip() or None
        model = str(cfg.get("floor_coordinator_model") or "").strip() or None
        default_timeout = float(os.environ.get("FORGECORP_FLOOR_TIMEOUT", "8"))
        try:
            timeout = float(cfg.get("floor_timeout_seconds") or default_timeout)
        except (TypeError, ValueError):
            timeout = default_timeout
        timeout = max(1.0, min(timeout, 20.0))
        return prov, model, timeout

    async def respond(self, transcript: str, history: Sequence[dict[str, str]]) -> list[PersonaReply]:
        started = time.monotonic()
        lang = detect_language_code(transcript)
        direct_mentions = parse_direct_mentions(transcript, self.roles)
        override_provider, override_model, attempt_timeout = self._coordinator_settings()

        # 1. Direct @agent fast path (<20ms deterministic dispatch — bypass floor routing LLM!)
        if direct_mentions:
            dispatch_ms = max(1, int((time.monotonic() - started) * 1000))
            self.last_route = {
                "speakers": direct_mentions,
                "intent": "compile_sprint" if _SPRINT_INTENT_RE.search(transcript) else "direct_mention",
                "language": lang,
                "should_compile_sprint": bool(_SPRINT_INTENT_RE.search(transcript)),
                "summary": " ".join(transcript.split())[:110],
                "routed_via": "direct_mention",
                "dispatch_ms": dispatch_ms,
            }
            replies: list[PersonaReply] = []
            # If the transcript is direct and has an explicit fast lane, attempt a single bounded completion.
            bounded_timeout = min(attempt_timeout, 5.0)
            fast_complete = getattr(self.router, "complete_floor_coordinator", None)
            llm_texts: dict[str, str] = {}
            llm_decisions: list[dict[str, Any]] = []
            used_provider = ""
            used_model = ""
            used_latency = 0
            if fast_complete is not None and len(direct_mentions) <= 5:
                roles_desc = "; ".join(
                    f"{name}: {self.roles.roles[name].persona}" for name in direct_mentions if name in self.roles.roles
                )
                sys_prompt = (
                    f"{DEFAULT_BOARDROOM_PROMPT} Respond ONLY for these directly mentioned roles: "
                    f"{', '.join(direct_mentions)} ({roles_desc}). "
                    'Return ONLY strict JSON: {"replies": [{"persona": "...", "text": "..."}], '
                    '"decisions": [{"title": "...", "owner": "...", "rationale": "..."}]}.'
                )
                msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
                for item in list(history)[-8:]:
                    speaker = str(item.get("role", "human"))
                    msgs.append({
                        "role": "assistant" if speaker in self.roles.roles else "user",
                        "content": str(item.get("text", ""))[:800],
                    })
                msgs.append({"role": "user", "content": transcript[:1600]})
                try:
                    t0 = time.monotonic()
                    result = await fast_complete(
                        msgs,
                        override_provider=override_provider,
                        override_model=override_model,
                        attempt_timeout=bounded_timeout,
                        total_timeout=min(bounded_timeout + 1.0, 6.0),
                        temperature=0.25,
                        max_tokens=700,
                    )
                    used_latency = max(1, int((time.monotonic() - t0) * 1000))
                    res_entry = getattr(result, "entry", None)
                    used_provider = getattr(res_entry, "provider", "") or ""
                    used_model = getattr(res_entry, "model", "") or ""
                    parsed = parse_floor_payload(result.content, self.roles)
                    for pr in parsed.get("replies", []):
                        if pr.persona in direct_mentions:
                            llm_texts[pr.persona] = pr.text
                    llm_decisions = parsed.get("decisions", [])
                except Exception:  # noqa: BLE001 - deterministic direct response never hangs
                    pass

            for idx, persona in enumerate(direct_mentions):
                meta = self._runtime_meta(persona)
                text = llm_texts.get(persona) or _role_fallback_text(persona, transcript, lang, direct=True)
                decs = [d for d in llm_decisions if d.get("owner") == persona] or extract_decisions(text, owner=persona)
                if idx == 0 and not decs and llm_decisions:
                    decs = llm_decisions
                replies.append(
                    PersonaReply(
                        persona,
                        text,
                        routed_via="direct_mention",
                        provider_slug=used_provider or meta["provider_slug"],
                        model_id=used_model or meta["model_id"],
                        latency_ms=used_latency or int(meta.get("latency_ms") or 0),
                        decisions=decs,
                    )
                )
            return replies

        # 2. General Floor Coordinator via fast JSON-strict lane.
        roles_text = "; ".join(
            f"{cfg.display_name} ({name}): {cfg.persona}" for name, cfg in self.roles.roles.items()
        )
        system = (
            DEFAULT_BOARDROOM_PROMPT
            + " Employee roster: "
            + roles_text
            + ' Respond with ONLY strict JSON: {"speakers": ["cto"], "intent": "discuss|compile_sprint|decide", '
            '"language": "en|ar|mixed", "should_compile_sprint": false, "summary": "...", '
            '"replies": [{"persona": "cto|backend|frontend|analyst|qa", "text": "..."}], '
            '"decisions": [{"title": "...", "owner": "cto", "rationale": "..."}]}. '
            "One concise reply per selected speaker. No prose outside JSON."
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in list(history)[-10:]:
            speaker = str(item.get("role", "human"))
            messages.append({
                "role": "assistant" if speaker in self.roles.roles else "user",
                "content": str(item.get("text", ""))[:800],
            })
        messages.append({"role": "user", "content": transcript[:1600]})

        try:
            t0 = time.monotonic()
            fast_complete = getattr(self.router, "complete_floor_coordinator", None)
            if fast_complete is not None:
                result = await fast_complete(
                    messages,
                    override_provider=override_provider,
                    override_model=override_model,
                    attempt_timeout=attempt_timeout,
                    total_timeout=min(attempt_timeout + 2.0, 10.0),
                    temperature=0.2,
                    max_tokens=900,
                )
            else:
                result = await asyncio.wait_for(
                    self.router.complete(self.role, messages, temperature=0.2, max_tokens=900),
                    timeout=attempt_timeout,
                )
            elapsed_ms = max(1, int((time.monotonic() - t0) * 1000))
            parsed = parse_floor_payload(result.content, self.roles)
            replies = parsed["replies"]
            if replies:
                self.last_route = {
                    "speakers": parsed["speakers"] or [r.persona for r in replies],
                    "intent": parsed["intent"],
                    "language": parsed["language"] or lang,
                    "should_compile_sprint": parsed["should_compile_sprint"],
                    "summary": parsed["summary"] or " ".join(transcript.split())[:110],
                    "routed_via": "fast_coordinator",
                    "dispatch_ms": elapsed_ms,
                }
                enriched: list[PersonaReply] = []
                res_entry = getattr(result, "entry", None)
                res_provider = getattr(res_entry, "provider", "") or ""
                res_model = getattr(res_entry, "model", "") or ""
                for idx, reply in enumerate(replies):
                    meta = self._runtime_meta(reply.persona)
                    decs = extract_decisions(reply.text, owner=reply.persona)
                    if idx == 0 and parsed["decisions"]:
                        decs = parsed["decisions"] + decs
                    enriched.append(
                        PersonaReply(
                            reply.persona,
                            reply.text,
                            routed_via="fast_coordinator",
                            provider_slug=res_provider or meta["provider_slug"],
                            model_id=res_model or meta["model_id"],
                            latency_ms=elapsed_ms,
                            decisions=decs,
                        )
                    )
                return enriched
        except Exception:  # noqa: BLE001 - strict fast fallback keeps the room instant
            pass

        # 3. Deterministic local fast-router fallback (<2ms).
        route = deterministic_floor_route(transcript, self.roles)
        route["routed_via"] = "deterministic_fallback"
        route["dispatch_ms"] = max(1, int((time.monotonic() - started) * 1000))
        self.last_route = route
        replies_out: list[PersonaReply] = []
        for persona in route["speakers"]:
            meta = self._runtime_meta(persona)
            text = _role_fallback_text(persona, transcript, route["language"], direct=False)
            replies_out.append(
                PersonaReply(
                    persona,
                    text,
                    routed_via="deterministic_fallback",
                    provider_slug=meta["provider_slug"],
                    model_id=meta["model_id"],
                    latency_ms=route["dispatch_ms"],
                    decisions=extract_decisions(text, owner=persona),
                )
            )
        return replies_out


def parse_floor_payload(text: str, roles: RoleRegistry) -> dict[str, Any]:
    """Parse strict floor-coordinator JSON into speakers, metadata, replies, and decisions."""
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end < start:
        return {"speakers": [], "intent": "discuss", "language": "", "should_compile_sprint": False, "summary": "", "replies": [], "decisions": []}
    payload = json.loads(cleaned[start : end + 1])
    if not isinstance(payload, dict):
        return {"speakers": [], "intent": "discuss", "language": "", "should_compile_sprint": False, "summary": "", "replies": [], "decisions": []}
    items = payload.get("replies") or []
    replies: list[PersonaReply] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        persona = str(item.get("persona", "cto")).lower().lstrip("@")
        if persona not in roles.roles:
            continue
        body = " ".join(str(item.get("text", "")).split())
        if body:
            replies.append(PersonaReply(persona, body))
    speakers: list[str] = []
    for raw_sp in payload.get("speakers") or []:
        sp = str(raw_sp).lower().lstrip("@")
        if sp in roles.roles and sp not in speakers:
            speakers.append(sp)
    decisions: list[dict[str, Any]] = []
    for raw_dec in payload.get("decisions") or []:
        if not isinstance(raw_dec, dict):
            continue
        title = " ".join(str(raw_dec.get("title") or "").split())[:96]
        if not title:
            continue
        owner = str(raw_dec.get("owner") or "cto").lower().lstrip("@")
        if owner not in roles.roles:
            owner = "cto"
        rationale = " ".join(str(raw_dec.get("rationale") or title).split())[:220]
        decisions.append({
            "id": f"dec-{abs(hash((owner, title.lower()))) % 10_000_000:07d}",
            "title": title,
            "owner": owner,
            "rationale": rationale,
            "status": str(raw_dec.get("status") or "agreed"),
            "language": detect_language_code(title),
            "ts": time.strftime("%H:%M"),
        })
    return {
        "speakers": speakers,
        "intent": str(payload.get("intent") or "discuss"),
        "language": str(payload.get("language") or ""),
        "should_compile_sprint": bool(payload.get("should_compile_sprint")),
        "summary": " ".join(str(payload.get("summary") or "").split())[:240],
        "replies": replies,
        "decisions": decisions,
    }


def parse_floor_replies(text: str, roles: RoleRegistry) -> list[PersonaReply]:
    return parse_floor_payload(text, roles)["replies"]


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
