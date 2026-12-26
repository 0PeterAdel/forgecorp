"""FastAPI REST + WebSocket API serving the mobile-first PWA."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from forgecorp import __version__
from forgecorp.core.db import Database, Task, iso, utcnow
from forgecorp.interfaces.meeting_compiler import approve_meeting, reject_meeting, submit_meeting
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot, format_approval_card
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
) -> FastAPI:
    resolved_db_path = db_path or os.environ.get("FORGECORP_DB_PATH", ".forgecorp/forgecorp.db")
    database = db or Database(resolved_db_path)
    repo = Path(repo_path).resolve() if repo_path else None
    bot = telegram or TelegramBot(dry_run=True)
    alerts = notifier or NtfyNotifier(dry_run=True)

    app = FastAPI(title="ForgeCorp", version=__version__)
    manager = ConnectionManager()
    app.state.db = database
    app.state.orchestrator = orchestrator
    app.state.repo_path = repo
    app.state.telegram = bot
    app.state.notifier = alerts
    app.state.events = manager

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

    @app.get("/api/roles")
    async def list_roles() -> dict[str, Any]:
        if roles is None:
            return {"roles": []}
        return {
            "roles": [
                {
                    "name": name,
                    "display_name": role.display_name,
                    "persona": role.persona,
                    "preferred_harness": role.preferred_harness,
                    "preferred_tier": role.preferred_tier,
                    "can_message": role.can_message,
                }
                for name, role in roles.roles.items()
            ]
        }

    # ------------------------------------------------------------- meetings
    @app.post("/api/meeting/compile")
    async def compile_meeting(payload: CompileRequest) -> dict[str, Any]:
        try:
            card = submit_meeting(
                database, payload.transcript, title=payload.title,
                acceptance_commands=payload.acceptance_commands, roles=roles,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        text, buttons = format_approval_card(card)
        chat_id = payload.chat_id or "owner"
        telegram_receipt = await bot.send_message(chat_id, text, buttons)
        ntfy_receipt = await alerts.send(
            "New ForgeCorp Sprint Contract", f"{card['title']}: {len(card['plan']['tasks'])} tasks — open PWA to approve.",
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

    @app.websocket("/ws/events")
    async def events_websocket(websocket: WebSocket) -> None:
        await manager.connect(websocket)
        try:
            await websocket.send_json({
                "type": "hello",
                "version": __version__,
                "board": _board_summary(database),
            })
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:  # noqa: BLE001 - closed socket
            manager.disconnect(websocket)

    # ------------------------------------------------------------------- PWA
    static_dir = Path(web_dir) if web_dir else REPO_ROOT / "web"
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="pwa")
    return app


def main() -> int:  # pragma: no cover - exercised by forgecorp up
    import uvicorn

    host = os.environ.get("FORGECORP_API_HOST", "127.0.0.1")
    port = int(os.environ.get("FORGECORP_API_PORT", "8787"))
    uvicorn.run("forgecorp.interfaces.api:create_app", factory=True, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
