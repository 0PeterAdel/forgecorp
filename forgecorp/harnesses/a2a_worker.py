"""Remote A2A worker bridge for the hybrid-worker profile (Profile C).

Exposes ``/a2a/tasks`` over the local core (front it with ``tailscale serve``
for HTTPS) and ships a small client used by a remote worker node. All task
endpoints require a bearer token (``FORGECORP_A2A_TOKEN``) compared in
constant time.
"""

from __future__ import annotations

import hmac
import os
import uuid
from typing import Any, Mapping

import httpx
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query
from pydantic import BaseModel, Field

from forgecorp.core.db import Database


class A2AClientError(RuntimeError):
    def __init__(self, status: int | None, message: str) -> None:
        self.status = status
        super().__init__(message)


class A2ATaskRequest(BaseModel):
    task_id: str | None = None
    title: str
    goal: str
    role: str = "backend"
    priority: int = 0
    acceptance_criteria: list[str | dict[str, Any]] = Field(default_factory=list)
    branch: str | None = None
    depends_on: list[str] = Field(default_factory=list)


def _task_payload(db: Database, task_id: str) -> dict[str, Any]:
    task = db.get_task(task_id)
    return {
        "id": task.id,
        "title": task.title,
        "goal": task.goal,
        "role": task.role,
        "status": task.status,
        "priority": task.priority,
        "acceptance_criteria": task.acceptance_criteria,
        "branch": task.branch,
        "owner_agent": task.owner_agent,
        "goal_ancestry": task.goal_ancestry,
        "depends_on": db.dependencies_of(task.id),
        "runs": db.list_runs(task.id),
    }


def create_a2a_router(
    db: Database,
    *,
    orchestrator: Any = None,
    token: str | None = None,
    prefix: str = "/a2a",
) -> APIRouter:
    expected = token if token is not None else os.environ.get("FORGECORP_A2A_TOKEN", "")
    router = APIRouter(prefix=prefix)

    def require_auth(authorization: str | None) -> None:
        if not expected:
            raise HTTPException(status_code=503, detail="A2A token is not configured (FORGECORP_A2A_TOKEN)")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        provided = authorization[len("Bearer "):].strip()
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail="Invalid A2A token")

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "service": "forgecorp-a2a", "auth_required": bool(expected)}

    @router.post("/tasks", status_code=201)
    async def submit_task(
        payload: A2ATaskRequest,
        background_tasks: BackgroundTasks,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_auth(authorization)
        task_id = payload.task_id or f"a2a-{uuid.uuid4().hex[:10]}"
        try:
            db.get_task(task_id)
            raise HTTPException(status_code=409, detail=f"Task already exists: {task_id}")
        except KeyError:
            pass
        db.add_task(
            task_id,
            payload.title,
            payload.goal,
            role=payload.role,
            priority=payload.priority,
            acceptance_criteria=payload.acceptance_criteria,
            branch=payload.branch,
        )
        for dependency in payload.depends_on:
            try:
                db.get_task(dependency)
            except KeyError as exc:
                raise HTTPException(status_code=400, detail=f"Unknown dependency: {dependency}") from exc
            db.add_dependency(task_id, dependency)
        db.audit("a2a.task_accepted", actor="a2a", target=task_id, detail={"role": payload.role})
        launched = False
        if orchestrator is not None:
            background_tasks.add_task(orchestrator.run_task, task_id)
            launched = True
        return {"task_id": task_id, "status": "accepted", "launched": launched}

    @router.get("/tasks/{task_id}")
    async def task_status(task_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        require_auth(authorization)
        try:
            return _task_payload(db, task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Task not found: {task_id}") from exc

    @router.get("/tasks")
    async def list_tasks(
        status_filter: str | None = Query(default=None, alias="status"),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_auth(authorization)
        return {
            "tasks": [
                {"id": task.id, "status": task.status, "role": task.role, "title": task.title}
                for task in db.list_tasks(status_filter)
            ]
        }

    return router


class A2AClient:
    """Sync client for the A2A bridge (works with tailscale HTTPS URLs)."""

    def __init__(self, base_url: str, token: str | None = None, *, client: Any = None, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token if token is not None else os.environ.get("FORGECORP_A2A_TOKEN", "")
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = path if self._client is not None and hasattr(self._client, "base_url") and False else path
        try:
            response = self._client.request(method, f"{self.base_url}{url}" if not hasattr(self._client, "app") else url,
                                            headers=self._headers(), **kwargs)
        except httpx.HTTPError as exc:
            raise A2AClientError(None, f"A2A request failed: {exc}") from exc
        if response.status_code >= 400:
            raise A2AClientError(response.status_code, response.text[:300])
        return response.json()

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/a2a/health")

    def submit_task(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/a2a/tasks", json=dict(payload))

    def get_status(self, task_id: str) -> dict[str, Any]:
        return self._request("GET", f"/a2a/tasks/{task_id}")

    def list_tasks(self, status: str | None = None) -> dict[str, Any]:
        params = {"status": status} if status else None
        return self._request("GET", "/a2a/tasks", params=params)
