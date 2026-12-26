"""M5 smoke tests: init + up on Profile A under 1.8 GB, profile artifacts, hygiene."""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

from forgecorp.deploy import (
    ProfileError,
    down_workspace,
    init_workspace,
    load_profile,
    meet_info,
    running_state,
    up_workspace,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_cli(*args: str, cwd: Path | None = None, timeout: float = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PY, "-m", "forgecorp.cli", *args],
        cwd=str(cwd or REPO_ROOT), capture_output=True, text=True, check=False, timeout=timeout,
    )


def test_profile_files_and_loading() -> None:
    minimal = load_profile("minimal-vps")
    assert minimal["deploy"] == "systemd" and minimal["ram_budget_mb"] == 1800
    full = load_profile("full-local")
    assert full["deploy"] == "docker-compose"
    assert {"core", "livekit", "metamcp"} <= set(full["services"])
    livekit = full["services"]["livekit"]
    assert any("7882/udp" in port for port in livekit["ports"])
    hybrid = load_profile("hybrid-worker")
    assert hybrid["deploy"] == "native+tailscale"
    with pytest.raises(ProfileError):
        load_profile("does-not-exist")


def test_init_generates_profile_artifacts_and_is_idempotent(tmp_path: Path) -> None:
    minimal = init_workspace(tmp_path / "min", profile="minimal-vps", non_interactive=True)
    assert minimal["profile"] == "minimal-vps"
    assert (tmp_path / "min" / ".forgecorp" / "forgecorp.db").exists()
    assert (tmp_path / "min" / ".forgecorp" / "systemd" / "forgecorp.service").exists()
    unit = (tmp_path / "min" / ".forgecorp" / "systemd" / "forgecorp.service").read_text()
    assert "uvicorn forgecorp.interfaces.api:create_app" in unit
    assert "MemoryMax=1800M" in unit
    env_text = (tmp_path / "min" / ".env").read_text()
    assert "FORGECORP_PROFILE=minimal-vps" in env_text
    assert not re.search(r"=\s*(sk-|ghp_|AIza|xox)[A-Za-z0-9_-]{8,}", env_text)

    # Existing .env is never overwritten by a second init.
    env_path = tmp_path / "min" / ".env"
    env_path.write_text(env_text + "CUSTOM_USER_VALUE=keep-me\n", encoding="utf-8")
    init_workspace(tmp_path / "min", profile="minimal-vps", non_interactive=True)
    assert "CUSTOM_USER_VALUE=keep-me" in env_path.read_text()

    full = init_workspace(tmp_path / "full", profile="full-local", non_interactive=True)
    assert full["profile"] == "full-local"
    compose = yaml.safe_load((tmp_path / "full" / "docker-compose.yml").read_text())
    assert {"core", "livekit", "metamcp"} <= set(compose["services"])
    assert any("7882/udp" in port for port in compose["services"]["livekit"]["ports"])

    hybrid = init_workspace(tmp_path / "hybrid", profile="hybrid-worker", non_interactive=True)
    assert hybrid["profile"] == "hybrid-worker"
    script = (tmp_path / "hybrid" / ".forgecorp" / "tailscale-serve.sh").read_text()
    assert "tailscale serve" in script
    profile_state = json.loads((tmp_path / "hybrid" / ".forgecorp" / "profile.json").read_text())
    assert profile_state["profile"] == "hybrid-worker"


def test_dry_run_up_for_all_profiles(tmp_path: Path) -> None:
    init_workspace(tmp_path / "min", profile="minimal-vps", non_interactive=True)
    dry = up_workspace(tmp_path / "min", dry_run=True)
    assert dry["dry_run"] is True
    assert "uvicorn" in dry["command"]
    assert dry["profile"] == "minimal-vps"

    init_workspace(tmp_path / "full", profile="full-local", non_interactive=True)
    dry_full = up_workspace(tmp_path / "full", dry_run=True)
    assert dry_full["command"][:2] == ["docker", "compose"]
    assert dry_full["profile"] == "full-local"

    init_workspace(tmp_path / "hybrid", profile="hybrid-worker", non_interactive=True)
    info = meet_info(tmp_path / "hybrid")
    assert info["meeting_url"].endswith("/#meet") if "meeting_url" in info else info["meet_url"].endswith("/#meet")
    assert info["voice_stack"]["coordinator"] == "single-floor-control"
    meet_result = run_cli("meet", "--dir", str(tmp_path / "hybrid"), "--json")
    assert meet_result.returncode == 0
    assert json.loads(meet_result.stdout)["voice_stack"]["mode"] in {"gemini-live", "free-fallback"}


def test_cli_init_up_status_down_profile_a_smoke_and_ram_budget(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    port = free_port()

    init = run_cli("init", "--non-interactive", "--profile", "minimal-vps", "--dir", str(workspace))
    assert init.returncode == 0, init.stderr + init.stdout
    assert "Profile: minimal-vps" in init.stdout
    assert (workspace / ".forgecorp" / "forgecorp.db").exists()

    up = run_cli("up", "--dir", str(workspace), "--port", str(port), "--detach", timeout=120)
    try:
        assert up.returncode == 0, up.stderr + up.stdout
        assert f"http://127.0.0.1:{port}/" in up.stdout
        state = json.loads((workspace / ".forgecorp" / "state.json").read_text())
        # Profile A must stay well under the 1.8 GB budget.
        assert 0 < state["rss_mb"] < 1800, state
        assert state["profile"] == "minimal-vps"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as response:
            assert json.loads(response.read())["status"] == "ok"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            html = response.read().decode("utf-8")
            assert "ForgeCorp" in html and 'id="root"' in html and "/assets/" in html
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.webmanifest", timeout=5) as response:
            assert json.loads(response.read())["display"] == "standalone"

        status = run_cli("status", "--dir", str(workspace), "--json")
        assert status.returncode == 0, status.stderr
        report = json.loads(status.stdout)
        assert report["server"]["running"] is True
        assert report["server"]["rss_mb"] < 1800
        assert report["server"]["port"] == port
        assert report["tasks_total"] == 0

        # A second `up` reports the already-running process instead of spawning another.
        again = run_cli("up", "--dir", str(workspace), "--port", str(port), "--detach")
        assert again.returncode == 0
        again_state = json.loads((workspace / ".forgecorp" / "state.json").read_text())
        assert again_state["pid"] == state["pid"]
    finally:
        down = run_cli("down", "--dir", str(workspace))
        assert down.returncode == 0, down.stderr
        time.sleep(0.1)
    assert not (workspace / ".forgecorp" / "state.json").exists()
    pid = state["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert running_state(workspace)["running"] is False


def test_no_hardcoded_secrets_or_user_specific_paths() -> None:
    roots = [
        REPO_ROOT / "forgecorp",
        REPO_ROOT / "config",
        REPO_ROOT / "scripts",
        REPO_ROOT / "skills",
        REPO_ROOT / "web",
        REPO_ROOT / "README.md",
        REPO_ROOT / ".env.example",
        REPO_ROOT / "pyproject.toml",
    ]
    forbidden_paths = ["/home/okal", "1peteradel@gmail.com"]
    secret_pattern = re.compile(r"(sk-(?:proj-|ant-)?[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})")
    offenders: list[str] = []
    for root in roots:
        files = [root] if root.is_file() else [path for path in root.rglob("*") if path.is_file()]
        for path in files:
            if "__pycache__" in path.parts or path.suffix in {".pyc", ".png", ".jpg"}:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for marker in forbidden_paths:
                if marker in text:
                    offenders.append(f"{path}: contains user-specific path/identity '{marker}'")
            for match in secret_pattern.finditer(text):
                # The secret redaction regex itself is a pattern, not a credential.
                if "secret_proxy.py" in path.name:
                    continue
                offenders.append(f"{path}: looks like a hardcoded secret")
    assert offenders == [], offenders
