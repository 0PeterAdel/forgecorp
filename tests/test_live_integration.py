"""Live integration checks against real local services and binaries.

Every test in this module is marked ``live``. Each test skips only when the
specific local dependency it needs is offline or missing on this machine.
Run with ``uv run pytest -m live -v``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import httpx
import pytest

from forgecorp.core.db import Database
from forgecorp.env import load_dotenv

pytestmark = pytest.mark.live

REPO_ROOT = Path(__file__).resolve().parents[1]
PYTEST_CMD = f"{sys.executable} -m pytest -q"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _freellmapi_models() -> list[str]:
    load_dotenv()
    base = os.environ.get("FREELLMAPI_BASE_URL", "http://127.0.0.1:3001/v1").rstrip("/")
    key = os.environ.get("FREELLMAPI_API_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        response = httpx.get(f"{base}/models", headers=headers, timeout=3.0)
    except httpx.HTTPError:
        return []
    if response.status_code != 200:
        return []
    body = response.json()
    items = body.get("data", body) if isinstance(body, dict) else body
    return [str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")]


def _require_freellmapi() -> None:
    if not _freellmapi_models():
        pytest.skip("FreeLLMAPI is offline or unauthenticated at FREELLMAPI_BASE_URL")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


# ---------------------------------------------------------------- Test 1
@pytest.mark.asyncio
async def test_live_freellmapi_models_and_router_completion(tmp_path: Path) -> None:
    _require_freellmapi()
    load_dotenv()
    from forgecorp.routing.ladder import CapabilityRouter

    db = Database(tmp_path / "live-router.db")
    router = CapabilityRouter(db)
    models = await router.available_models(refresh=True)
    assert len(models) > 10, "FreeLLMAPI /v1/models returned too few models"

    result = await router.complete(
        "backend",
        [{"role": "user", "content": "Reply with the single word PONG and nothing else."}],
        max_tokens=80,
        temperature=0,
    )
    assert result.response.status_code == 200, result.response.body
    assert result.content.strip(), "completion returned no text"
    assert result.entry.provider == "freellmapi"
    assert result.channel_key == router.sticky_channel("backend")
    assert db.verify_audit_chain() is True

    health = await router.provider_health()
    assert health["live"] is True and health["models_count"] == len(models)


# ---------------------------------------------------------------- Test 2a
@pytest.mark.asyncio
async def test_live_opencode_acp_writes_file_and_passes_verification_gate(tmp_path: Path) -> None:
    if shutil.which("opencode") is None:
        pytest.skip("opencode binary is not installed")
    _require_freellmapi()
    load_dotenv()
    from forgecorp.core.orchestrator import Orchestrator

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "ForgeCorp Live Test")
    _git(repo, "config", "user.email", "live@example.invalid")
    (repo / "test_hello.py").write_text(
        "from hello import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8"
    )
    _git(repo, "add", "test_hello.py")
    _git(repo, "commit", "-q", "-m", "chore: seed live test")

    db = Database(tmp_path / "live-orch.db")
    db.add_task(
        "T-LIVE",
        "Implement add()",
        "Create hello.py with add(a, b) that returns a + b. Run pytest before finishing. "
        "Use the write tool to create the file in the repository root.",
        role="backend",
        acceptance_criteria=[{"command": PYTEST_CMD, "timeout_seconds": 60}],
        branch="feat/live-hello",
    )
    orchestrator = Orchestrator(
        db,
        repo,
        harness_commands={"opencode": ["opencode", "acp"]},
        max_retries=2,
        max_switches=2,
        prompt_timeout=200,
        verification_timeout=60,
    )
    outcome = await orchestrator.run_task("T-LIVE")
    assert outcome.status == "done", outcome.error
    assert outcome.harness == "opencode"
    assert outcome.verification and outcome.verification[0].exit_code == 0
    assert (repo / "hello.py").exists()
    assert "def add" in (repo / "hello.py").read_text(encoding="utf-8")
    runs = db.list_runs("T-LIVE")
    assert runs and all(run["status"] == "completed" for run in runs)


# ---------------------------------------------------------------- Test 2b
@pytest.mark.asyncio
async def test_live_codex_exec_fallback_session(tmp_path: Path) -> None:
    if shutil.which("codex") is None:
        pytest.skip("codex binary is not installed")
    from forgecorp.harnesses.acp_client import CodexExecSession, HarnessSpec

    login = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, check=False, timeout=15)
    if login.returncode != 0:
        pytest.skip("codex is not logged in")

    repo = tmp_path / "codex-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    session = CodexExecSession(
        HarnessSpec(name="codex", command=["codex", "exec"], protocol="codex-exec", prompt_timeout=90),
        repo,
        env=dict(os.environ),
    )
    await session.start()
    try:
        outcome = await session.prompt("Reply with the single word PONG and nothing else.")
        assert outcome.stop_reason == "end_turn"
        assert "PONG" in outcome.text.upper()
        assert session.thread_id
        # Real ``codex exec resume <thread> --json`` second turn.
        resumed = await session.prompt("Reply with the single word AGAIN and nothing else.")
        assert resumed.stop_reason == "end_turn"
        assert "AGAIN" in resumed.text.upper()
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_live_agy_acp_initialize_handshake(tmp_path: Path) -> None:
    from forgecorp.harnesses.acp_client import ACPSession, default_harness_specs

    spec = default_harness_specs()["agy"]
    agy_path = Path(spec.command[0])
    if not agy_path.exists():
        pytest.skip("direct agy binary is not installed")
    repo = tmp_path / "agy-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    session = ACPSession(spec, repo, env=dict(os.environ))
    try:
        info = await asyncio.wait_for(session.start(), timeout=15)
    except Exception as exc:  # noqa: BLE001 - agy may need login on this host
        await session.close()
        pytest.skip(f"agy ACP handshake unavailable: {exc}")
    try:
        assert info.get("protocolVersion") == 1
        assert info.get("agentCapabilities")
    finally:
        await session.close()


# ---------------------------------------------------------------- Test 3
def test_live_server_websocket_pwa_and_meeting_dispatch_flow(tmp_path: Path) -> None:
    import websockets.sync.client

    workspace = tmp_path / "workspace"
    state_dir = workspace / ".forgecorp"
    state_dir.mkdir(parents=True)
    port = _free_port()
    env = {
        **os.environ,
        "FORGECORP_PROFILE": "minimal-vps",
        "FORGECORP_DATA_DIR": str(state_dir),
        "FORGECORP_DB_PATH": str(state_dir / "forgecorp.db"),
        "FORGECORP_API_HOST": "127.0.0.1",
        "FORGECORP_API_PORT": str(port),
        "FORGECORP_NO_DOTENV": "1",
        "FORGECORP_DISABLE_LLM_PLANNER": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    log_path = tmp_path / "server.log"
    with open(log_path, "wb") as log_handle:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "forgecorp.interfaces.api:create_app",
                "--factory", "--host", "127.0.0.1", "--port", str(port),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        healthy = False
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"{base}/api/health", timeout=1.0) as response:
                    if response.status == 200:
                        healthy = True
                        break
            except OSError:
                time.sleep(0.1)
        assert healthy, log_path.read_text(encoding="utf-8", errors="replace")[-800:]

        # 1) All PWA static assets load with zero 404s (index + every hashed Vite asset).
        index = httpx.get(f"{base}/", timeout=5.0)
        assert index.status_code == 200 and "ForgeCorp" in index.text
        assets = __import__("re").findall(r'(?:src|href)="(/assets/[^"]+)"', index.text)
        assert assets, "built index.html must reference Vite assets"
        for asset in ["/index.html", "/manifest.json", "/icon.svg", "/sw.js", "/manifest.webmanifest", "/board/deep-link", *assets]:
            response = httpx.get(f"{base}{asset}", timeout=5.0)
            assert response.status_code == 200, f"{asset} -> {response.status_code}"
        manifest = httpx.get(f"{base}/manifest.json", timeout=5.0).json()
        assert manifest["display"] == "standalone" and manifest["icons"]

        # 2) Real WebSocket /ws/events and /ws/boardroom connections.
        with websockets.sync.client.connect(f"ws://127.0.0.1:{port}/ws/events", open_timeout=5) as ws:
            hello = json.loads(ws.recv(timeout=5))
            assert hello["type"] == "hello" and hello["board"]["tasks_total"] == 0
        with websockets.sync.client.connect(f"ws://127.0.0.1:{port}/ws/boardroom", open_timeout=5) as ws:
            room_hello = json.loads(ws.recv(timeout=5))
            assert room_hello["type"] == "boardroom.hello"
            assert {p["name"] for p in room_hello["personas"]} >= {"cto", "backend", "frontend", "qa"}

        # 3) Meeting -> Tasks -> Approve -> Dispatch API flow.
        compiled = httpx.post(
            f"{base}/api/meeting/compile",
            json={
                "transcript": "Human: Backend build the export endpoint. QA test the export.",
                "title": "Live export sprint",
                "acceptance_commands": {"build": [PYTEST_CMD], "test": [PYTEST_CMD]},
            },
            timeout=15.0,
        )
        assert compiled.status_code == 200, compiled.text
        card = compiled.json()["card"]
        assert card["plan"]["compiled_by"] == "deterministic"
        assert len(card["plan"]["tasks"]) == 2

        approved = httpx.post(
            f"{base}/api/approvals/{card['card_id']}/approve",
            json={"approver": "live-test"},
            timeout=15.0,
        )
        assert approved.status_code == 200, approved.text
        data = approved.json()
        assert data["approved"] is True and len(data["tasks"]) == 2
        board = httpx.get(f"{base}/api/tasks", timeout=5.0).json()["tasks"]
        assert {task["id"] for task in board} == set(data["tasks"])
        assert all(task["status"] in {"ready", "blocked"} for task in board)

        # 4) Fleet, cooldowns, playbooks, audit endpoints answer.
        for path in ["/api/status", "/api/roles", "/api/cooldowns", "/api/worktrees", "/api/playbooks", "/api/audit", "/api/voice/stack", "/api/fleet"]:
            response = httpx.get(f"{base}{path}", timeout=20.0)
            assert response.status_code == 200, f"{path} -> {response.status_code}"

        # 5) Streamable HTTP MCP initialize on the same server.
        mcp = httpx.post(
            f"{base}/mcp",
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "live-test", "version": "1"}},
            },
            timeout=5.0,
        )
        assert mcp.status_code == 200
        assert mcp.json()["result"]["serverInfo"]["name"] == "forgecorp-internal"
        tools = httpx.post(
            f"{base}/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            timeout=5.0,
        ).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} >= {"agent_mail", "file_lease", "session_read", "memory"}
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
