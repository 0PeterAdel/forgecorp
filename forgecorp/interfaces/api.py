"""FastAPI REST + WebSocket API serving the mobile-first PWA and boardroom."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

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
from forgecorp.mcp_hub.internal_mcp import (
    SUPPORTED_PROTOCOL_VERSIONS,
    InternalMCP,
    create_mcp_router,
)
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing.ladder import CapabilityRouter, config_dir, load_roles
from forgecorp.routing.secret_proxy import redact_secrets

REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS_NAMES = ("opencode", "codex", "agy", "claude", "pi")
THREAD_KINDS = {"chat", "boardroom"}
THREAD_MODES = {"direct", "boardroom", "sprint"}
SETTINGS_DEFAULTS: dict[str, Any] = {
    "auto_launch": False,
    "default_mode": "direct",
    "default_role": "all",
    "workspace_label": "Local Workspace",
}
BUILT_IN_SKILLS: list[dict[str, str]] = [
    {"name": "Boardroom floor control", "kind": "voice", "detail": "Single-ingress coordinator with Gemini Live or Groq Whisper + Piper/Kokoro fallback."},
    {"name": "Meeting compiler", "kind": "planner", "detail": "Bilingual Arabic/English transcript to dependency-linked fixed task contracts."},
    {"name": "Verification gate", "kind": "quality", "detail": "Runs acceptance commands in the task worktree and only marks done on exit code 0."},
    {"name": "Worktree steward", "kind": "git", "detail": "Isolated Git worktrees, branch locking, and lease conflict checks."},
    {"name": "ACE playbooks", "kind": "memory", "detail": "Helpful/harmful role rules learned from verified outcomes and curated to a bounded size."},
    {"name": "Policy gates", "kind": "safety", "detail": "Risk classification before dispatch plus secret redaction across logs and API responses."},
]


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
    auto_launch: bool | None = None


class DecisionRequest(BaseModel):
    approver: str = "human"


class ChatRequest(BaseModel):
    text: str
    role: str = "cto"
    model: str | None = None
    harness: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class ThreadCreate(BaseModel):
    title: str | None = None
    kind: str = "chat"
    mode: str = "direct"
    role: str = "all"


class ThreadPatch(BaseModel):
    title: str | None = None
    messages: list[dict[str, Any]] | None = None
    kind: str | None = None
    mode: str | None = None
    role: str | None = None


class RoleConfigPatch(BaseModel):
    preferred_harness: str | None = None
    preferred_tier: str | None = None
    model: str | None = None


class RolesConfigUpdate(BaseModel):
    roles: dict[str, RoleConfigPatch]


class SettingsUpdate(BaseModel):
    auto_launch: StrictBool | None = None
    default_mode: str | None = None
    default_role: str | None = None
    workspace_label: str | None = None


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
    roles_path: str | Path | None = None,
) -> FastAPI:
    if not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("FORGECORP_NO_DOTENV"):
        load_dotenv()
    resolved_db_path = db_path or os.environ.get("FORGECORP_DB_PATH", ".forgecorp/forgecorp.db")
    database = db or Database(resolved_db_path)
    repo = Path(repo_path).resolve() if repo_path else None
    roles_file = Path(roles_path) if roles_path else config_dir() / "roles.yaml"
    # Production defaults are real transports. dry_run=True is only for tests.
    bot = telegram or TelegramBot()
    alerts = notifier or NtfyNotifier()
    registry = roles or load_roles(roles_file if roles is None else None)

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

    def _settings() -> dict[str, Any]:
        result = dict(SETTINGS_DEFAULTS)
        for key, raw in database.get_settings().items():
            if key not in result:
                continue
            try:
                result[key] = json.loads(raw)
            except (TypeError, ValueError):
                result[key] = raw
        return result

    def _roles_payload() -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "display_name": role.display_name,
                "persona": role.persona,
                "preferred_harness": role.preferred_harness,
                "preferred_tier": role.preferred_tier,
                "allowed_harnesses": role.allowed_harnesses,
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

    async def _fleet_payload(refresh: bool = False) -> dict[str, Any]:
        cached = getattr(app.state, "fleet_cache", None)
        loop = asyncio.get_running_loop()
        if cached and not refresh and loop.time() - cached[0] < 15.0:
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
        app.state.fleet_cache = (loop.time(), payload)
        return payload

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

    @app.post("/api/tasks/{task_id}/{action}")
    async def control_task(task_id: str, action: str) -> dict[str, Any]:
        if action not in {"pause", "retry", "cancel"}:
            raise HTTPException(status_code=404, detail=f"Unknown task action: {action}")
        try:
            task = database.control_task(task_id, action)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Task not found: {task_id}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        database.audit(f"task.{action}d" if action == "cancel" else f"task.{action}ed", actor="human",
                       target=task_id, detail={"status": task.status})
        await manager.broadcast({"type": "task.status", "task_id": task_id, "status": task.status})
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
        return {"roles": _roles_payload()}

    # ------------------------------------------------ roles config & settings
    @app.get("/api/roles/config")
    async def get_roles_config() -> dict[str, Any]:
        return {
            "roles": _roles_payload(),
            "options": {
                "harnesses": list(HARNESS_NAMES),
                "tiers": list(registry.tiers),
            },
            "path": str(roles_file),
        }

    @app.put("/api/roles/config")
    async def put_roles_config(payload: RolesConfigUpdate) -> dict[str, Any]:
        nonlocal registry
        if not payload.roles:
            raise HTTPException(status_code=400, detail="no role updates provided")
        data = yaml.safe_load(roles_file.read_text(encoding="utf-8")) or {}
        raw_roles = data.setdefault("roles", {})
        updated: list[str] = []
        for name, patch in payload.roles.items():
            if name not in registry.roles or name not in raw_roles:
                raise HTTPException(status_code=400, detail=f"Unknown role: {name}")
            raw = raw_roles[name]
            harness = patch.preferred_harness
            if harness is not None:
                if harness not in HARNESS_NAMES:
                    raise HTTPException(status_code=400, detail=f"Unsupported harness: {harness}")
                raw["preferred_harness"] = harness
            tier = patch.preferred_tier
            if tier is not None:
                if tier not in registry.tiers:
                    raise HTTPException(status_code=400, detail=f"Unsupported tier: {tier}")
                raw["preferred_tier"] = tier
            if patch.model is not None:
                model = patch.model.strip()
                if not model or len(model) > 200 or any(ch.isspace() for ch in model):
                    raise HTTPException(status_code=400, detail="model must be a single non-empty id")
                effective_harness = raw.get("preferred_harness", "opencode")
                effective_tier = raw.get("preferred_tier", "strong")
                if model.startswith("freellmapi/") or effective_harness == "opencode":
                    provider = "freellmapi"
                    model_id = model if model.startswith("freellmapi/") else f"freellmapi/{model}"
                elif "/" in model:
                    provider = model.split("/", 1)[0]
                    model_id = model
                else:
                    provider = effective_harness
                    model_id = model
                ladder = raw.setdefault("ladder", [])
                entry = {"tier": effective_tier, "harness": effective_harness, "model": model_id, "provider": provider}
                if ladder:
                    ladder[0].update(entry)
                else:
                    ladder.append(entry)
                allowed = raw.setdefault("allowed_harnesses", [])
                if effective_harness not in allowed:
                    allowed.append(effective_harness)
            updated.append(name)
        tmp = roles_file.with_suffix(roles_file.suffix + ".tmp")
        tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        tmp.replace(roles_file)
        registry = load_roles(roles_file)
        app.state.roles = registry
        if capability_router is not None:
            capability_router.registry = registry
        database.audit("roles.config_updated", actor="human", target="roles.yaml",
                       detail={"roles": sorted(updated)})
        return {"roles": _roles_payload(), "updated": sorted(updated)}

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return {
            "settings": _settings(),
            "workspace": str(repo) if repo else str(Path.cwd()),
            "api_base": "/api",
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
        }

    @app.put("/api/settings")
    async def put_settings(payload: SettingsUpdate) -> dict[str, Any]:
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(status_code=400, detail="no settings provided")
        if "auto_launch" in changes:
            if not isinstance(changes["auto_launch"], bool):
                raise HTTPException(status_code=400, detail="auto_launch must be a boolean")
        if "default_mode" in changes and changes["default_mode"] not in THREAD_MODES:
            raise HTTPException(status_code=400, detail=f"default_mode must be one of {sorted(THREAD_MODES)}")
        if "default_role" in changes:
            if changes["default_role"] != "all" and changes["default_role"] not in registry.roles:
                raise HTTPException(status_code=400, detail="unknown default_role")
        if "workspace_label" in changes:
            label = str(changes["workspace_label"]).strip()
            if not label or len(label) > 60:
                raise HTTPException(status_code=400, detail="workspace_label must be 1-60 characters")
            changes["workspace_label"] = label
        database.set_settings(changes)
        database.audit("settings.updated", actor="human", target="app_settings", detail={"keys": sorted(changes)})
        return {"settings": _settings(), "updated": sorted(changes)}

    # ----------------------------------------------------------------- threads
    @app.get("/api/threads")
    async def list_threads() -> dict[str, Any]:
        rows = database.list_threads()
        return {
            "threads": [
                {key: value for key, value in item.items() if key != "messages"}
                for item in rows
            ]
        }

    @app.post("/api/threads", status_code=201)
    async def create_thread(payload: ThreadCreate) -> dict[str, Any]:
        kind = payload.kind if payload.kind in THREAD_KINDS else "chat"
        mode = payload.mode if payload.mode in THREAD_MODES else "direct"
        role = payload.role if payload.role == "all" or payload.role in registry.roles else "all"
        title = (payload.title or ("Boardroom meeting" if kind == "boardroom" else "New thread")).strip()[:80]
        thread_id = f"thr-{uuid.uuid4().hex[:10]}"
        thread = database.create_thread(thread_id, title, kind=kind, mode=mode, role=role)
        database.audit("thread.created", actor="human", target=thread_id, detail={"kind": kind})
        return thread

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str) -> dict[str, Any]:
        try:
            return database.get_thread(thread_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}") from exc

    @app.patch("/api/threads/{thread_id}")
    async def patch_thread(thread_id: str, payload: ThreadPatch) -> dict[str, Any]:
        if payload.kind is not None and payload.kind not in THREAD_KINDS:
            raise HTTPException(status_code=400, detail=f"kind must be one of {sorted(THREAD_KINDS)}")
        if payload.mode is not None and payload.mode not in THREAD_MODES:
            raise HTTPException(status_code=400, detail=f"mode must be one of {sorted(THREAD_MODES)}")
        if payload.role is not None and payload.role != "all" and payload.role not in registry.roles:
            raise HTTPException(status_code=400, detail="unknown role")
        if payload.title is not None and not payload.title.strip():
            raise HTTPException(status_code=400, detail="title must not be empty")
        try:
            return database.update_thread(
                thread_id,
                title=payload.title.strip()[:80] if payload.title is not None else None,
                messages=payload.messages,
                kind=payload.kind,
                mode=payload.mode,
                role=payload.role,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}") from exc

    @app.delete("/api/threads/{thread_id}")
    async def delete_thread(thread_id: str) -> dict[str, Any]:
        deleted = database.delete_thread(thread_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        database.audit("thread.deleted", actor="human", target=thread_id)
        return {"deleted": True, "thread_id": thread_id}

    # ---------------------------------------------------- system & telemetry
    def _meminfo_mb() -> dict[str, float] | None:
        try:
            info: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if ":" in line:
                    key, _, rest = line.partition(":")
                    info[key.strip()] = int(rest.strip().split()[0])
            total = info.get("MemTotal", 0) / 1024.0
            avail = info.get("MemAvailable", info.get("MemFree", 0)) / 1024.0
            if total <= 0:
                return None
            used = max(0.0, total - avail)
            return {
                "used_mb": round(used, 1),
                "total_mb": round(total, 1),
                "percent": round(used / total * 100.0, 1),
            }
        except (OSError, ValueError):
            return None

    def _host_uptime_seconds() -> float:
        try:
            return round(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]), 1)
        except (OSError, ValueError, IndexError):
            return round(time.monotonic(), 1)

    def _rss_mb() -> float:
        try:
            for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
        except (OSError, ValueError, IndexError):
            pass
        return 0.0

    @app.get("/api/system/telemetry")
    async def system_telemetry() -> dict[str, Any]:
        tasks = database.list_tasks()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task.status] = counts.get(task.status, 0) + 1
        active = counts.get("ready", 0) + counts.get("in_progress", 0) + counts.get("pending", 0)
        runs = database.list_runs()
        tokens_in = sum(int(run.get("tokens_in") or 0) for run in runs)
        tokens_out = sum(int(run.get("tokens_out") or 0) for run in runs)
        rates: list[float] = []
        for run in runs:
            total_tokens = int(run.get("tokens_in") or 0) + int(run.get("tokens_out") or 0)
            if total_tokens <= 0 or not run.get("finished_at") or not run.get("started_at"):
                continue
            try:
                seconds = (parse_iso(run["finished_at"]) - parse_iso(run["started_at"])).total_seconds()
            except (TypeError, ValueError):
                continue
            if seconds > 0:
                rates.append(total_tokens / seconds)
        tokens_per_second = round(sum(rates) / len(rates), 1) if rates else 0.0
        fleet = await _fleet_payload()
        provider = fleet.get("freellmapi") or {}
        harnesses = fleet.get("harnesses") or []
        trees = await asyncio.to_thread(_worktree_rows, repo)
        cooldowns = [row for row in _cooldown_rows(database) if row.get("active")]
        loop = asyncio.get_running_loop()
        history = list(getattr(app.state, "telemetry_history", []))
        history.append({"t": iso(utcnow()), "active": active})
        if len(history) > 24:
            history = history[-24:]
        app.state.telemetry_history = history
        mem = await asyncio.to_thread(_meminfo_mb)
        uptime = await asyncio.to_thread(_host_uptime_seconds)
        rss = await asyncio.to_thread(_rss_mb)
        services: list[dict[str, Any]] = [{
            "name": "FreeLLMAPI",
            "online": bool(provider.get("live")),
            "detail": (
                f"{provider.get('models_count', 0)} models"
                if provider.get("live")
                else str(provider.get("hint") or provider.get("error") or "offline")
            ),
        }]
        for tool in harnesses:
            services.append({
                "name": tool.get("name", "harness"),
                "online": bool(tool.get("installed")),
                "detail": tool.get("version") or tool.get("purpose") or "",
            })
        default_channel = None
        first_role = next(iter(registry.roles.values()), None)
        if first_role is not None and first_role.ladder:
            entry = first_role.ladder[0]
            default_channel = {"harness": entry.harness, "model": entry.model, "provider": entry.provider}
        online = sum(1 for item in services if item["online"])
        return {
            "active_tasks": active,
            "tasks_total": len(tasks),
            "tasks_by_status": counts,
            "tokens_per_second": tokens_per_second,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_source": "runs" if tokens_in + tokens_out > 0 else "none",
            "activity": history,
            "uptime_seconds": uptime,
            "ram": mem,
            "rss_mb": rss,
            "worktrees": len(trees),
            "models_count": int(provider.get("models_count") or 0) if provider.get("live") else 0,
            "cooldowns_active": len(cooldowns),
            "services_online": online,
            "services_total": len(services),
            "services": services,
            "default_channel": default_channel,
            "voice_mode": (fleet.get("voice") or {}).get("mode"),
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
            "workspace": str(repo) if repo else str(Path.cwd()),
            "timestamp": iso(utcnow()),
        }

    @app.get("/api/models")
    async def list_models(refresh: bool = False) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        cached = getattr(app.state, "models_cache", None)
        if cached and not refresh and loop.time() - cached[0] < 60.0:
            return cached[1]
        fleet = await _fleet_payload(refresh=refresh)
        tools = {tool.get("name"): tool for tool in fleet.get("harnesses") or []}
        free_models: list[str] = []
        source = "config"
        if capability_router is not None:
            try:
                free_models = await capability_router.available_models(refresh=refresh)
            except Exception:  # noqa: BLE001 - keep configured channels available
                free_models = []
            if free_models:
                source = "freellmapi"
        channels: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        priority = {name: index for index, name in enumerate(("auto:coding-tested", "auto:coding-fast", "claude-sonnet-4-5"))}
        for model_name in sorted(free_models, key=lambda name: (priority.get(name, 99), name)):
            full = f"freellmapi/{model_name}"
            seen.add(("opencode", full))
            channels.append({
                "harness": "opencode",
                "model": full,
                "provider": "freellmapi",
                "label": model_name,
                "live": True,
            })
        for role in registry.roles.values():
            for entry in role.ladder:
                key = (entry.harness, entry.model)
                if key in seen:
                    continue
                seen.add(key)
                channels.append({
                    "harness": entry.harness,
                    "model": entry.model,
                    "provider": entry.provider,
                    "label": entry.model.split("/")[-1],
                    "live": entry.provider == "freellmapi" and bool(free_models),
                    "tier": entry.tier,
                })
        harnesses = [
            {
                "name": name,
                "installed": bool((tools.get(name) or {}).get("installed")),
                "version": (tools.get(name) or {}).get("version"),
                "path": (tools.get(name) or {}).get("path"),
            }
            for name in (*HARNESS_NAMES, "claude")
        ]
        # de-duplicate harness list while keeping order
        unique_harnesses: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for item in harnesses:
            if item["name"] in used_names:
                continue
            used_names.add(item["name"])
            unique_harnesses.append(item)
        payload = {
            "channels": channels,
            "models": [item["model"] for item in channels],
            "source": source,
            "models_count": len(free_models),
            "harnesses": unique_harnesses,
            "default_channel": channels[0] if channels else None,
            "timestamp": iso(utcnow()),
        }
        app.state.models_cache = (loop.time(), payload)
        return payload

    @app.get("/api/mcp")
    async def mcp_info() -> dict[str, Any]:
        mcp = InternalMCP(database)
        return {
            "endpoints": {"streamable_http": "/mcp", "sse": "/sse", "messages": "/messages"},
            "protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
            "server": mcp.server_info,
            "auth_required": bool(os.environ.get("FORGECORP_MCP_TOKEN")),
            "tools": [
                {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "fields": sorted((tool.get("inputSchema") or {}).get("properties", {}).keys()),
                }
                for tool in mcp.list_tools()
            ],
            "skills": BUILT_IN_SKILLS,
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

    @app.delete("/api/playbooks/roles/{role}/rules/{rule_id}")
    async def prune_playbook_rule(role: str, rule_id: int) -> dict[str, Any]:
        if role not in registry.roles:
            raise HTTPException(status_code=404, detail=f"Unknown role: {role}")
        ace = ACEMemory(database)
        removed = ace.deactivate_rule(rule_id, role=role)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Rule not found for role {role}: {rule_id}")
        return {"pruned": True, "role": role, "rule_id": rule_id}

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
        return await _fleet_payload(refresh=refresh)

    @app.post("/api/chat")
    async def chat(payload: ChatRequest) -> dict[str, Any]:
        text = payload.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="text must not be empty")
        role_name = payload.role if payload.role in registry.roles else "cto"
        role_cfg = registry.roles[role_name]
        started = time.monotonic()
        model = (payload.model or "").strip() or None
        harness = (payload.harness or "").strip() or None
        source = "fallback"
        used_channel: str | None = None
        used_model = model
        used_harness = harness
        error: str | None = None
        reply_text = ""
        if capability_router is not None:
            messages: list[dict[str, Any]] = [{
                "role": "system",
                "content": (
                    f"You are {role_cfg.display_name}, {role_cfg.persona} "
                    "Answer the human concisely and concretely."
                ),
            }]
            for item in payload.history[-8:]:
                content = str(item.get("text") or item.get("content") or "").strip()
                if not content:
                    continue
                kind = str(item.get("role", "user"))
                messages.append({
                    "role": "assistant" if kind in {"assistant", "agent", "persona"} else "user",
                    "content": content[:4000],
                })
            messages.append({"role": "user", "content": text[:8000]})
            try:
                timeout = float(os.environ.get("FORGECORP_CHAT_TIMEOUT", "60"))
                if model:
                    result = await asyncio.wait_for(
                        capability_router.complete_channel(
                            role_name, messages, model=model, harness=harness,
                            temperature=0.3, max_tokens=900,
                        ),
                        timeout=timeout,
                    )
                else:
                    result = await asyncio.wait_for(
                        capability_router.complete(role_name, messages, temperature=0.3, max_tokens=900),
                        timeout=timeout,
                    )
                content = result.content.strip()
                if content:
                    reply_text = content
                    source = "router"
                    used_channel = result.entry.channel_key
                    used_model = result.entry.model
                    used_harness = result.entry.harness
                else:
                    error = "empty model response"
            except Exception as exc:  # noqa: BLE001 - chat always returns a visible reply
                error = f"{type(exc).__name__}: {exc}"[:240]
        else:
            error = "FreeLLMAPI router is not configured (set FREELLMAPI_API_KEY in .env)"
        if not reply_text:
            clip = " ".join(text.split())[:400]
            reply_text = (
                f"{role_cfg.display_name} could not reach a live model, so this is the "
                f"deterministic fallback reply: received \"{clip}\"."
            )
        latency_ms = int((time.monotonic() - started) * 1000)
        database.audit("chat.completed", actor=role_name, target=used_channel or "fallback",
                       detail={"source": source, "latency_ms": latency_ms, "error": error})
        return {
            "reply": {"persona": role_name, "display_name": role_cfg.display_name, "text": reply_text},
            "source": source,
            "channel": used_channel,
            "model": used_model,
            "harness": used_harness,
            "latency_ms": latency_ms,
            "error": error,
        }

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
    async def compile_meeting(payload: CompileRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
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
        auto_launch = payload.auto_launch if payload.auto_launch is not None else bool(_settings().get("auto_launch"))
        auto_launched = False
        launched = False
        created_tasks: list[str] = []
        if auto_launch and card.get("status") == "pending":
            result = approve_meeting(database, card["card_id"], approver="auto-launch")
            created_tasks = list(result.get("created_tasks") or [])
            auto_launched = True
            if created_tasks and orchestrator is not None:
                background_tasks.add_task(orchestrator.run_ready_tasks)
                launched = True
            refreshed = database.get_approval_card(card["card_id"])
            if refreshed is not None:
                card = refreshed
            await alerts.send("Sprint auto-launched", f"{card['card_id']} launched with {len(created_tasks)} tasks", tags=["rocket"])
            await manager.broadcast({"type": "meeting.approved", "card_id": card["card_id"], "tasks": created_tasks})
        return {
            "card": card,
            "approval_text": text,
            "telegram": telegram_receipt,
            "ntfy": ntfy_receipt,
            "auto_launched": auto_launched,
            "launched": launched,
            "tasks": created_tasks,
        }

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
                elif kind == "reset":
                    room.history.clear()
                    pcm_buffer.clear()
                    await send_json({"type": "boardroom.event", "kind": "room.reset", "data": {}})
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
                    auto_launched = False
                    if _settings().get("auto_launch") and card.get("status") == "pending":
                        result = approve_meeting(database, card["card_id"], approver="auto-launch")
                        auto_launched = True
                        if result.get("created_tasks") and orchestrator is not None:
                            asyncio.create_task(orchestrator.run_ready_tasks())
                        refreshed = database.get_approval_card(card["card_id"])
                        if refreshed is not None:
                            card = refreshed
                        await manager.broadcast({"type": "meeting.approved", "card_id": card["card_id"], "tasks": result.get("created_tasks") or []})
                    await send_json({"type": "boardroom.sprint", "card": card, "auto_launched": auto_launched})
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
    # Serve the built Vite bundle from web/dist with an SPA fallback so client
    # routes and deep links work without any Node runtime on the VPS.
    static_dir = (Path(web_dir) if web_dir else REPO_ROOT / "web" / "dist").resolve()
    if static_dir.exists():
        assets_dir = static_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith(("api/", "ws/", "mcp", "sse", "messages")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (static_dir / full_path).resolve()
            if full_path and candidate.is_relative_to(static_dir) and candidate.is_file():
                return FileResponse(candidate)
            index_file = static_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file)
            raise HTTPException(status_code=404, detail="PWA bundle index.html is missing")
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
