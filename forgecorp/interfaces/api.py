"""FastAPI REST + WebSocket API serving the mobile-first PWA and boardroom."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from forgecorp import __version__
from forgecorp.cli import detect_tools, probe_freellmapi
from forgecorp.core.db import Database, Task, iso, parse_iso, utcnow
from forgecorp.env import load_dotenv
from forgecorp.interfaces.meeting_compiler import (
    approve_meeting,
    reject_meeting,
    submit_meeting_async,
)
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot, format_approval_card
from forgecorp.interfaces.voice_room import (
    ASRUnavailable,
    GeminiLiveClient,
    GroqWhisperASR,
    VoiceRoom,
    build_tts_from_env,
    select_voice_stack,
)
from forgecorp.mcp_hub.internal_mcp import create_mcp_router
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.ladder import CapabilityRouter, load_roles
from forgecorp.routing.secret_proxy import redact_secrets

REPO_ROOT = Path(__file__).resolve().parents[2]


class TaskCreate(BaseModel):
    id: str
    title: str
    goal: str
    role: str = "backend"
    priority: int = 0
    acceptance_criteria: list[str | dict[str, Any]] = Field(default_factory=list)
    branch: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class CompileRequest(BaseModel):
    transcript: str | list[dict[str, Any]]
    title: str | None = None
    chat_id: str | None = None
    acceptance_commands: dict[str, list[str]] | None = None
    use_llm: bool | None = None


class DecisionRequest(BaseModel):
    approver: str = "human"


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active:
            self.active.remove(websocket)

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for websocket in list(self.active):
            try:
                await websocket.send_json(event)
            except Exception:  # noqa: BLE001 - client may have disconnected
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)


def task_to_dict(task: Task) -> dict[str, Any]:
    data = asdict(task)
    data["depends_on"] = []
    return data


def _board_summary(db: Database) -> dict[str, Any]:
    tasks = db.list_tasks()
    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    return {
        "tasks_total": len(tasks),
        "tasks_by_status": counts,
        "ready": len(db.ready_tasks()),
        "approvals_pending": len(db.list_approval_cards(status="pending")),
    }


def _cooldown_rows(database: Database) -> list[dict[str, Any]]:
    with database.connect() as conn:
        rows = conn.execute("SELECT * FROM provider_cooldowns ORDER BY provider_key").fetchall()
    now = utcnow()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["active"] = parse_iso(item["cooldown_until"]) > now
        except Exception:  # noqa: BLE001
            item["active"] = False
        result.append(item)
    return result


def _worktree_rows(repo: Path | None) -> list[dict[str, Any]]:
    if repo is None or not (repo / ".git").exists():
        return []
    proc = subprocess.run(
        ["git", "worktree", "list", "--porcelain"], cwd=repo, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return []
    worktrees: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            if current:
                worktrees.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["path"] = value
        elif key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif key == "HEAD":
            current["head"] = value
        elif key == "detached":
            current["detached"] = True
    if current:
        worktrees.append(current)
    return worktrees


def create_app(
    *,
    db: Database | None = None,
    db_path: str | Path | None = None,
    repo_path: str | Path | None = None,
    orchestrator: Any = None,
    web_dir: str | Path | None = None,
    telegram: TelegramBot | None = None,
    notifier: NtfyNotifier | None = None,
    roles: Any = None,
    router: CapabilityRouter | None = None,
    voice_overrides: dict[str, Any] | None = None,
) -> FastAPI:
    if not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("FORGECORP_NO_DOTENV"):
        load_dotenv()
    resolved_db_path = db_path or os.environ.get("FORGECORP_DB_PATH", ".forgecorp/forgecorp.db")
    database = db or Database(resolved_db_path)
    repo = Path(repo_path).resolve() if repo_path else None
    # Production defaults are real transports. dry_run=True is only for tests.
    bot = telegram or TelegramBot()
    alerts = notifier or NtfyNotifier()
    registry = roles or load_roles()

    capability_router = router
    if capability_router is None and os.environ.get("FREELLMAPI_API_KEY"):
        try:
            capability_router = CapabilityRouter(database)
        except Exception:  # noqa: BLE001 - config may be absent; deterministic fallback stays available
            capability_router = None

    app = FastAPI(title="ForgeCorp", version=__version__)
    manager = ConnectionManager()
    app.state.db = database
    app.state.orchestrator = orchestrator
    app.state.repo_path = repo
    app.state.telegram = bot
    app.state.notifier = alerts
    app.state.events = manager
    app.state.roles = registry
    app.state.router = capability_router
    app.state.voice_overrides = dict(voice_overrides or {})

    def _task_detail(task_id: str) -> dict[str, Any]:
        try:
            task = database.get_task(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Task not found: {task_id}") from exc
        data = task_to_dict(task)
        data["depends_on"] = database.dependencies_of(task_id)
        data["runs"] = database.list_runs(task_id)
        return data

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "service": "forgecorp"}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        summary = _board_summary(database)
        summary.update({
            "version": __version__,
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
            "orchestrator": bool(orchestrator),
            "repo": str(repo) if repo else None,
            "timestamp": iso(utcnow()),
        })
        return summary

    @app.get("/api/tasks")
    async def list_tasks(status_filter: str | None = None) -> dict[str, Any]:
        tasks = database.list_tasks(status_filter)
        return {"tasks": [task_to_dict(task) | {"depends_on": database.dependencies_of(task.id)} for task in tasks]}

    @app.post("/api/tasks", status_code=201)
    async def create_task(payload: TaskCreate) -> dict[str, Any]:
        try:
            database.get_task(payload.id)
            raise HTTPException(status_code=409, detail=f"Task already exists: {payload.id}")
        except KeyError:
            pass
        database.add_task(
            payload.id, payload.title, payload.goal,
            role=payload.role, priority=payload.priority,
            acceptance_criteria=payload.acceptance_criteria,
            branch=payload.branch,
        )
        for dependency in payload.depends_on:
            try:
                database.get_task(dependency)
            except KeyError as exc:
                raise HTTPException(status_code=400, detail=f"Unknown dependency: {dependency}") from exc
            database.add_dependency(payload.id, dependency)
        database.audit("task.created", actor="pwa", target=payload.id, detail={"role": payload.role})
        await manager.broadcast({"type": "task.created", "task_id": payload.id})
        return _task_detail(payload.id)

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        return _task_detail(task_id)

    @app.get("/api/diffs")
    async def diffs(task_id: str | None = None) -> dict[str, Any]:
        if repo is None or not (repo / ".git").exists():
            return {"repo": str(repo) if repo else None, "status": "", "diff": "", "task_id": task_id}
        status_proc = subprocess.run(
            ["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=False
        )
        diff_proc = subprocess.run(
            ["git", "diff", "--no-color"], cwd=repo, capture_output=True, text=True, check=False
        )
        return {
            "repo": str(repo),
            "task_id": task_id,
            "status": redact_secrets(status_proc.stdout.strip()),
            "diff": redact_secrets(diff_proc.stdout),
        }

    @app.get("/api/worktrees")
    async def worktrees() -> dict[str, Any]:
        items = await asyncio.to_thread(_worktree_rows, repo)
        for item in items:
            item["task_ids"] = [
                task.id for task in database.list_tasks() if task.branch and task.branch == item.get("branch")
            ]
        return {"repo": str(repo) if repo else None, "worktrees": items}

    @app.get("/api/roles")
    async def list_roles_endpoint() -> dict[str, Any]:
        return {
            "roles": [
                {
                    "name": name,
                    "display_name": role.display_name,
                    "persona": role.persona,
                    "preferred_harness": role.preferred_harness,
                    "preferred_tier": role.preferred_tier,
                    "can_message": role.can_message,
                    "ladder": [
                        {
                            "tier": entry.tier,
                            "harness": entry.harness,
                            "model": entry.model,
                            "provider": entry.provider,
                        }
                        for entry in role.ladder
                    ],
                }
                for name, role in registry.roles.items()
            ]
        }

    # ------------------------------------------------------ fleet & memory API
    @app.get("/api/cooldowns")
    async def cooldowns() -> dict[str, Any]:
        return {"cooldowns": _cooldown_rows(database)}

    @app.get("/api/audit")
    async def audit(limit: int = 70) -> dict[str, Any]:
        entries = database.list_audit(limit=max(1, min(limit, 250)))
        for entry in entries:
            entry["detail"] = redact_secrets(str(entry.get("detail") or ""))[:600]
        return {"entries": entries}

    @app.get("/api/playbooks")
    async def playbooks() -> dict[str, Any]:
        ace = ACEMemory(database)
        items: list[dict[str, Any]] = []
        for name, role in registry.roles.items():
            rules = ace.list_rules(name, active_only=False)
            items.append({
                "name": name,
                "display_name": role.display_name,
                "persona": role.persona,
                "rules": [
                    {
                        "id": rule.id,
                        "rule": rule.rule,
                        "tag": rule.tag,
                        "score": rule.score,
                        "active": rule.active,
                    }
                    for rule in rules
                ],
                "helpful": sum(1 for rule in rules if rule.tag == "helpful" and rule.active),
                "harmful": sum(1 for rule in rules if rule.tag == "harmful"),
            })
        return {"roles": items}

    @app.get("/api/voice/stack")
    async def voice_stack() -> dict[str, Any]:
        stack = select_voice_stack()
        tts = build_tts_from_env()
        return {
            "stack": stack,
            "gemini_live": bool(os.environ.get("GEMINI_LIVE_API_KEY")),
            "groq_asr": bool(os.environ.get("GROQ_API_KEY")),
            "tts_engine": tts.engine,
            "personas": [
                {"name": name, "display_name": role.display_name, "persona": role.persona}
                for name, role in registry.roles.items()
            ],
        }

    @app.get("/api/fleet")
    async def fleet(refresh: bool = False) -> dict[str, Any]:
        cached = getattr(app.state, "fleet_cache", None)
        if cached and not refresh and asyncio.get_running_loop().time() - cached[0] < 15.0:
            return cached[1]
        provider_task = (
            capability_router.provider_health()
            if capability_router is not None
            else asyncio.to_thread(probe_freellmapi)
        )
        provider, tools = await asyncio.gather(provider_task, asyncio.to_thread(detect_tools))
        payload = {
            "freellmapi": provider,
            "harnesses": [asdict(tool) for tool in tools],
            "cooldowns": _cooldown_rows(database),
            "voice": select_voice_stack(),
            "timestamp": iso(utcnow()),
        }
        app.state.fleet_cache = (asyncio.get_running_loop().time(), payload)
        return payload

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(request: Request) -> dict[str, Any]:
        asr = GroqWhisperASR()
        if not asr.api_key:
            raise HTTPException(status_code=503, detail="GROQ_API_KEY is not configured for ASR")
        audio = await request.body()
        if not audio:
            raise HTTPException(status_code=400, detail="empty audio body")
        content_type = request.headers.get("content-type", "audio/webm")
        try:
            text = await asr.transcribe_audio(audio, content_type=content_type)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"ASR failed: {exc}") from exc
        return {"text": text}

    # ------------------------------------------------------------- meetings
    @app.post("/api/meeting/compile")
    async def compile_meeting(payload: CompileRequest) -> dict[str, Any]:
        try:
            card = await submit_meeting_async(
                database,
                payload.transcript,
                title=payload.title,
                acceptance_commands=payload.acceptance_commands,
                roles=registry,
                router=capability_router,
                use_llm=payload.use_llm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        text, buttons = format_approval_card(card)
        chat_id = payload.chat_id or "owner"
        telegram_receipt = await bot.send_message(chat_id, text, buttons)
        ntfy_receipt = await alerts.send(
            "New ForgeCorp Sprint Contract",
            f"{card['title']}: {len(card['plan']['tasks'])} tasks — open PWA to approve.",
            tags=["robot"],
        )
        await manager.broadcast({"type": "approval_card", "card_id": card["card_id"], "card": card})
        return {"card": card, "approval_text": text, "telegram": telegram_receipt, "ntfy": ntfy_receipt}

    @app.get("/api/approvals")
    async def list_approvals(status_filter: str | None = None) -> dict[str, Any]:
        return {"cards": database.list_approval_cards(status_filter)}

    @app.get("/api/approvals/{card_id}")
    async def get_approval(card_id: str) -> dict[str, Any]:
        card = database.get_approval_card(card_id)
        if card is None:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}")
        return card

    @app.post("/api/approvals/{card_id}/approve")
    async def approve(card_id: str, background_tasks: BackgroundTasks,
                      payload: DecisionRequest | None = None) -> dict[str, Any]:
        approver = payload.approver if payload else "human"
        try:
            result = approve_meeting(database, card_id, approver=approver)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}") from exc
        launched = False
        if not result.get("already_decided") and result["created_tasks"] and orchestrator is not None:
            background_tasks.add_task(orchestrator.run_ready_tasks)
            launched = True
        if not result.get("already_decided"):
            await alerts.send("Sprint approved", f"{card_id} launched with {len(result['created_tasks'])} tasks", tags=["white_check_mark"])
            await manager.broadcast({"type": "meeting.approved", "card_id": card_id, "tasks": result["created_tasks"]})
        return {
            "approved": result["status"] == "approved",
            "launched": launched,
            "tasks": result["created_tasks"],
            **result,
        }

    @app.post("/api/approvals/{card_id}/reject")
    async def reject(card_id: str, payload: DecisionRequest | None = None) -> dict[str, Any]:
        approver = payload.approver if payload else "human"
        try:
            result = reject_meeting(database, card_id, approver=approver)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}") from exc
        await manager.broadcast({"type": "meeting.rejected", "card_id": card_id})
        return {"rejected": True, **result}

    # ------------------------------------------------------------ WebSockets
    @app.websocket("/ws/events")
    async def events_websocket(websocket: WebSocket) -> None:
        await manager.connect(websocket)
        pump_task: asyncio.Task[None] | None = None
        try:
            await websocket.send_json({
                "type": "hello",
                "version": __version__,
                "board": _board_summary(database),
            })

            async def pump_audit() -> None:
                known = {row["id"] for row in database.list_audit(limit=100)}
                while True:
                    await asyncio.sleep(1.5)
                    rows = database.list_audit(limit=100)
                    fresh = [row for row in rows if row["id"] not in known]
                    if not fresh:
                        continue
                    known.update(row["id"] for row in fresh)
                    for row in fresh:
                        await websocket.send_json({
                            "type": "audit",
                            "action": row["action"],
                            "actor": row["actor"],
                            "target": row["target"],
                            "detail": redact_secrets(str(row.get("detail") or ""))[:300],
                            "ts": row["ts"],
                        })

            pump_task = asyncio.create_task(pump_audit())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:  # noqa: BLE001 - closed socket
            manager.disconnect(websocket)
        finally:
            if pump_task is not None:
                pump_task.cancel()

    @app.websocket("/ws/boardroom")
    async def boardroom_websocket(websocket: WebSocket) -> None:
        await websocket.accept()
        send_lock = asyncio.Lock()

        async def send_json(payload: dict[str, Any]) -> None:
            async with send_lock:
                try:
                    await websocket.send_json(payload)
                except Exception:  # noqa: BLE001 - client may have disconnected
                    pass

        overrides = app.state.voice_overrides
        stack = select_voice_stack()
        gemini: GeminiLiveClient | None = None
        pcm_buffer = bytearray()

        async def on_room_event(event: Any) -> None:
            await send_json({"type": "boardroom.event", "kind": event.kind, "data": event.data})

        async def on_audio_out(persona: str, output: dict[str, Any]) -> None:
            if output.get("audio"):
                await send_json({
                    "type": "tts.audio",
                    "persona": persona,
                    "audio": output["audio"],
                    "mime": output.get("mime", "audio/pcm"),
                    "sample_rate": output.get("sample_rate", 22050),
                    "engine": output.get("engine"),
                    "audio_bytes": output.get("audio_bytes", 0),
                })

        room = VoiceRoom.from_env(
            roles=registry,
            router=capability_router,
            asr=overrides.get("asr"),
            tts=overrides.get("tts"),
            coordinator=overrides.get("coordinator"),
            on_audio=on_audio_out,
            on_event=on_room_event,
        )
        await send_json({
            "type": "boardroom.hello",
            "stack": stack,
            "personas": [
                {"name": name, "display_name": role.display_name, "persona": role.persona}
                for name, role in registry.roles.items()
            ],
            "mode": stack["mode"],
        })

        if stack.get("mode") == "gemini-live" and overrides.get("gemini") is None:
            async def on_transcript(speaker: str, text: str) -> None:
                room.history.append({"role": speaker, "text": text})
                await send_json({"type": "boardroom.transcript", "speaker": speaker, "text": text})

            async def on_gemini_audio(pcm: bytes, rate: int) -> None:
                await send_json({
                    "type": "tts.audio",
                    "persona": "cto",
                    "audio": base64.b64encode(pcm).decode("ascii"),
                    "mime": "audio/pcm",
                    "sample_rate": rate,
                    "engine": "gemini-live",
                    "audio_bytes": len(pcm),
                })

            gemini = GeminiLiveClient(
                on_transcript=on_transcript,
                on_audio=on_gemini_audio,
                on_event=lambda kind, data: send_json({"type": "boardroom.event", "kind": kind, "data": data}),
            )
            try:
                await gemini.connect()
            except Exception as exc:  # noqa: BLE001 - fall back to text/PTT when Live fails
                await send_json({"type": "boardroom.error", "error": f"gemini-live unavailable: {exc}"})
                gemini = None

        try:
            while True:
                message = await websocket.receive()
                msg_type = message.get("type")
                if msg_type == "websocket.disconnect":
                    break
                text_payload = message.get("text")
                bytes_payload = message.get("bytes")
                if bytes_payload:
                    pcm_buffer.extend(bytes_payload)
                    if gemini is not None:
                        await gemini.send_audio(bytes(pcm_buffer))
                        pcm_buffer.clear()
                    continue
                if not text_payload:
                    continue
                try:
                    data = json.loads(text_payload)
                except json.JSONDecodeError:
                    data = {"type": "text", "text": text_payload}
                kind = str(data.get("type", "text"))
                if kind == "ping":
                    await send_json({"type": "pong"})
                elif kind == "text":
                    text = str(data.get("text", "")).strip()
                    if not text:
                        continue
                    if gemini is not None:
                        await gemini.send_text(text)
                        room.history.append({"role": "human", "text": text})
                        await send_json({"type": "boardroom.event", "kind": "ingress.transcript", "data": {"text": text}})
                    else:
                        await room.ingest_audio(text)
                elif kind == "audio":
                    sample_rate = int(data.get("sample_rate", 16000))
                    if gemini is not None and data.get("data"):
                        pcm = base64.b64decode(data["data"])
                        await gemini.send_audio(pcm, sample_rate=sample_rate)
                        continue
                    if data.get("data"):
                        pcm_buffer.extend(base64.b64decode(data["data"]))
                    if data.get("final") or data.get("data"):
                        pcm = bytes(pcm_buffer)
                        pcm_buffer.clear()
                        if not pcm:
                            continue
                        try:
                            await room.transcribe_and_ingest(pcm, sample_rate=sample_rate)
                        except ASRUnavailable as exc:
                            await send_json({"type": "boardroom.error", "error": str(exc)})
                        except Exception as exc:  # noqa: BLE001 - ASR failures are user-visible
                            await send_json({"type": "boardroom.error", "error": f"ASR failed: {exc}"})
                elif kind == "audio.end":
                    pcm = bytes(pcm_buffer)
                    pcm_buffer.clear()
                    if pcm:
                        try:
                            await room.transcribe_and_ingest(pcm, sample_rate=16000)
                        except Exception as exc:  # noqa: BLE001
                            await send_json({"type": "boardroom.error", "error": f"ASR failed: {exc}"})
                elif kind == "barge_in":
                    await room.barge_in()
                elif kind == "end_meeting":
                    transcript = "\n".join(
                        f"Human: {item['text']}" for item in room.history if item.get("role") == "human"
                    ).strip()
                    if not transcript:
                        await send_json({"type": "boardroom.error", "error": "No transcript yet. Speak or type first."})
                        continue
                    try:
                        card = await submit_meeting_async(
                            database,
                            transcript,
                            title=data.get("title"),
                            roles=registry,
                            router=capability_router,
                            use_llm=data.get("use_llm"),
                        )
                    except ValueError as exc:
                        await send_json({"type": "boardroom.error", "error": str(exc)})
                        continue
                    await send_json({"type": "boardroom.sprint", "card": card})
                    await manager.broadcast({"type": "approval_card", "card_id": card["card_id"], "card": card})
                    await alerts.send(
                        "Boardroom sprint compiled",
                        f"{card['title']}: {len(card['plan']['tasks'])} tasks ready for approval.",
                        tags=["robot"],
                    )
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001 - keep the server healthy
            await send_json({"type": "boardroom.error", "error": str(exc)[:200]})
        finally:
            if gemini is not None:
                await gemini.close()
            await room.close()

    # ------------------------------------------------------------ internal MCP
    app.include_router(create_mcp_router(database))

    # ------------------------------------------------------------------- PWA
    static_dir = Path(web_dir) if web_dir else REPO_ROOT / "web"
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="pwa")
    return app


def main() -> int:  # pragma: no cover - exercised by forgecorp up
    import uvicorn

    load_dotenv()
    host = os.environ.get("FORGECORP_API_HOST", "127.0.0.1")
    port = int(os.environ.get("FORGECORP_API_PORT", "8787"))
    uvicorn.run("forgecorp.interfaces.api:create_app", factory=True, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
