"""Tests for the remote A2A worker bridge (Profile C)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from forgecorp.core.db import Database
from forgecorp.harnesses.a2a_worker import A2AClient, A2AClientError, create_a2a_router


@pytest.fixture()
def setup(tmp_path: Path):
    db = Database(tmp_path / "a2a.db")
    app = FastAPI()
    app.include_router(create_a2a_router(db, token="a2a-secret-token"))
    client = TestClient(app)
    return db, app, client


def test_a2a_requires_bearer_token(setup) -> None:
    db, app, client = setup
    assert client.get("/a2a/health").json() == {
        "status": "ok", "service": "forgecorp-a2a", "auth_required": True,
    }
    assert client.post("/a2a/tasks", json={"title": "T", "goal": "G"}).status_code == 401
    wrong = client.post("/a2a/tasks", json={"title": "T", "goal": "G"},
                        headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    assert client.get("/a2a/tasks").status_code == 401


def test_a2a_submit_and_read_task_and_client(setup) -> None:
    db, app, client = setup
    api = A2AClient("http://testserver", "a2a-secret-token")
    api._client = client
    # TestClient paths are absolute in the app; use bare paths for this client.
    api.base_url = ""

    assert api.health()["status"] == "ok"
    submitted = api.submit_task({
        "task_id": "remote-1",
        "title": "Run remote build",
        "goal": "Build the artifact from the worker node",
        "role": "backend",
        "acceptance_criteria": ["pytest -q"],
        "branch": "feat/remote-build",
    })
    assert submitted == {"task_id": "remote-1", "status": "accepted", "launched": False}

    status = api.get_status("remote-1")
    assert status["id"] == "remote-1"
    assert status["status"] == "ready"
    assert status["branch"] == "feat/remote-build"
    assert status["runs"] == []
    assert api.list_tasks()["tasks"][0]["id"] == "remote-1"

    with pytest.raises(A2AClientError) as excinfo:
        A2AClient("", "wrong-token", client=client).get_status("remote-1")
    assert excinfo.value.status == 401

    duplicate = client.post("/a2a/tasks", json={
        "task_id": "remote-1", "title": "dup", "goal": "dup",
    }, headers={"Authorization": "Bearer a2a-secret-token"})
    assert duplicate.status_code == 409


def test_a2a_router_without_token_refuses_tasks(tmp_path: Path) -> None:
    db = Database(tmp_path / "a2a.db")
    app = FastAPI()
    app.include_router(create_a2a_router(db, token=""))
    client = TestClient(app)
    response = client.post("/a2a/tasks", json={"title": "T", "goal": "G"},
                           headers={"Authorization": "Bearer anything"})
    assert response.status_code == 503
