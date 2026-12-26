"""Workspace initialization and process launcher for the three profiles.

Profiles:
- ``minimal-vps``: native single-process FastAPI + SQLite WAL core, systemd unit.
- ``full-local``: Docker Compose stack (core + LiveKit SFU + MetaMCP).
- ``hybrid-worker``: native core + remote A2A worker bridge + tailscale serve.

No secrets are written by init. Existing ``.env`` files are never overwritten.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping

import yaml

from forgecorp.core.db import Database, iso, utcnow
from forgecorp.interfaces.voice_room import select_voice_stack

REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILE_FILES = {
    "minimal-vps": "minimal-vps.toml",
    "full-local": "full-local.yml",
    "hybrid-worker": "hybrid-worker.toml",
}
DEFAULT_RAM_BUDGET_MB = 1800
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787


class ProfileError(ValueError):
    pass


def profiles_dir() -> Path:
    candidates = [Path.cwd() / "config" / "profiles", REPO_ROOT / "config" / "profiles"]
    env = os.environ.get("FORGECORP_CONFIG_DIR")
    if env:
        candidates.insert(0, Path(env) / "profiles")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise ProfileError("config/profiles directory not found")


def load_profile(name: str) -> dict[str, Any]:
    if name not in PROFILE_FILES:
        raise ProfileError(f"Unknown profile '{name}'. Choose one of: {', '.join(PROFILE_FILES)}")
    path = profiles_dir() / PROFILE_FILES[name]
    if not path.exists():
        raise ProfileError(f"Profile file missing: {path}")
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        data = tomllib.loads(text)
    else:
        data = yaml.safe_load(text) or {}
    data.setdefault("name", name)
    return data


def _env_template() -> str:
    template = REPO_ROOT / ".env.example"
    if template.exists():
        return template.read_text(encoding="utf-8")
    return (
        "# ForgeCorp local configuration\n"
        "FORGECORP_PROFILE=minimal-vps\n"
        "FORGECORP_API_HOST=127.0.0.1\n"
        "FORGECORP_API_PORT=8787\n"
    )


def _write_env(directory: Path, profile: str) -> Path:
    env_path = directory / ".env"
    if env_path.exists():
        return env_path
    lines = []
    for line in _env_template().splitlines():
        if line.startswith("FORGECORP_PROFILE="):
            line = f"FORGECORP_PROFILE={profile}"
        lines.append(line)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    return env_path


def _systemd_unit(directory: Path, port: int) -> str:
    return (
        "[Unit]\n"
        "Description=ForgeCorp core (minimal-vps)\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={directory}\n"
        f"EnvironmentFile=-{directory}/.env\n"
        f"Environment=FORGECORP_PROFILE=minimal-vps\n"
        f"Environment=FORGECORP_API_PORT={port}\n"
        f"ExecStart={sys.executable} -m uvicorn forgecorp.interfaces.api:create_app "
        "--factory --host 127.0.0.1 --port ${FORGECORP_API_PORT}\n"
        "Restart=on-failure\n"
        "MemoryMax=1800M\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _compose_file() -> str:
    return (
        "services:\n"
        "  core:\n"
        "    image: python:3.12-slim\n"
        f"    command: \"sh -c 'pip install -e . && python -m uvicorn forgecorp.interfaces.api:create_app --factory --host 0.0.0.0 --port 8787'\"\n"
        "    working_dir: /app\n"
        "    volumes:\n"
        "      - .:/app\n"
        "    ports:\n"
        "      - 127.0.0.1:8787:8787\n"
        "    environment:\n"
        "      FORGECORP_PROFILE: full-local\n"
        "      FORGECORP_API_HOST: 0.0.0.0\n"
        "      FORGECORP_API_PORT: \"8787\"\n"
        "  livekit:\n"
        "    image: livekit/livekit-server:latest\n"
        "    command: --dev --bind 0.0.0.0\n"
        "    ports:\n"
        "      - 127.0.0.1:7880:7880\n"
        "      - 7882:7882/udp\n"
        "  metamcp:\n"
        "    image: metatool/metamcp:latest\n"
        "    ports:\n"
        "      - 127.0.0.1:12008:12008\n"
        "    environment:\n"
        "      METAMCP_API_KEY: ${METAMCP_API_KEY:-}\n"
    )


def _tailscale_script(port: int) -> str:
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        "# Expose the local ForgeCorp PWA over HTTPS on your tailnet.\n"
        f"tailscale serve --bg http://127.0.0.1:{port}\n"
    )


def init_workspace(
    directory: str | Path = ".",
    *,
    profile: str | None = None,
    non_interactive: bool = False,
    recommended_profile: str | None = None,
    port: int = DEFAULT_PORT,
    stdin: Any = None,
    stdout: Any = None,
) -> dict[str, Any]:
    """Create workspace dirs, database, .env, and profile-specific artifacts."""
    target = Path(directory).resolve()
    target.mkdir(parents=True, exist_ok=True)
    reader = stdin or sys.stdin
    writer = stdout or sys.stdout

    if profile is None:
        recommended = recommended_profile
        if recommended is None:
            try:
                from forgecorp.cli import collect_report

                recommended = collect_report().recommended_profile
            except Exception:  # noqa: BLE001 - fall back to the lightest profile
                recommended = "minimal-vps"
        if not non_interactive and getattr(reader, "isatty", lambda: False)():
            writer.write(
                f"Choose a profile [minimal-vps/full-local/hybrid-worker] (recommended: {recommended}): "
            )
            writer.flush()
            answer = (reader.readline() or "").strip() or recommended
            profile = answer
        else:
            profile = "minimal-vps"
    if profile not in PROFILE_FILES:
        raise ProfileError(f"Unknown profile '{profile}'. Choose one of: {', '.join(PROFILE_FILES)}")
    metadata = load_profile(profile)

    state_dir = target / ".forgecorp"
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "forgecorp.db"
    db = Database(db_path)
    env_path = _write_env(target, profile)
    artifacts: list[str] = [str(db_path), str(env_path)]

    systemd_path = state_dir / "systemd" / "forgecorp.service"
    systemd_path.parent.mkdir(parents=True, exist_ok=True)
    systemd_path.write_text(_systemd_unit(target, port), encoding="utf-8")
    artifacts.append(str(systemd_path))

    if profile == "full-local":
        compose_path = target / "docker-compose.yml"
        compose_path.write_text(_compose_file(), encoding="utf-8")
        artifacts.append(str(compose_path))
    elif profile == "hybrid-worker":
        script_path = state_dir / "tailscale-serve.sh"
        script_path.write_text(_tailscale_script(port), encoding="utf-8")
        try:
            script_path.chmod(0o755)
        except OSError:
            pass
        artifacts.append(str(script_path))

    profile_path = state_dir / "profile.json"
    profile_state = {
        "profile": profile,
        "workspace": str(target),
        "db_path": str(db_path),
        "api_host": str(metadata.get("api_host", DEFAULT_HOST)),
        "api_port": int(port),
        "ram_budget_mb": int(metadata.get("ram_budget_mb", DEFAULT_RAM_BUDGET_MB)),
        "deploy": metadata.get("deploy"),
        "created_at": iso(utcnow()),
    }
    profile_path.write_text(json.dumps(profile_state, indent=2), encoding="utf-8")
    artifacts.append(str(profile_path))
    db.audit("workspace.initialized", actor="init", target=str(target), detail={"profile": profile})
    return {
        "workspace": str(target),
        "profile": profile,
        "db_path": str(db_path),
        "env_path": str(env_path),
        "profile_path": str(profile_path),
        "artifacts": artifacts,
        "metadata": metadata,
    }


def read_profile_state(directory: str | Path = ".") -> dict[str, Any]:
    path = Path(directory).resolve() / ".forgecorp" / "profile.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _proc_rss_mb(pid: int) -> float:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return 0.0
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            try:
                return round(int(line.split()[1]) / 1024.0, 1)
            except (ValueError, IndexError):
                return 0.0
    return 0.0


def process_tree_rss_mb(pid: int) -> float:
    """Sum RSS for a process and its children (Linux /proc; 0 elsewhere)."""
    children: dict[int, list[int]] = {}
    proc = Path("/proc")
    if proc.exists():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="utf-8")
            except OSError:
                continue
            close = stat.rfind(")")
            fields = stat[close + 2 :].split()
            if len(fields) < 2:
                continue
            parent = int(fields[1])
            children.setdefault(parent, []).append(int(entry.name))
    total = _proc_rss_mb(pid)
    stack = list(children.get(pid, []))
    seen = {pid}
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        total += _proc_rss_mb(current)
        stack.extend(children.get(current, []))
    return round(total, 1)


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _wait_for_health(host: str, port: int, timeout: float, process: subprocess.Popen[Any] | None = None) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://{host}:{port}/api/health"
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(0.1)
    return False


def up_workspace(
    directory: str | Path = ".",
    *,
    profile: str | None = None,
    host: str | None = None,
    port: int | None = None,
    detach: bool = False,
    dry_run: bool = False,
    wait_timeout: float = 25.0,
) -> dict[str, Any]:
    """Start the core service for the selected profile."""
    target = Path(directory).resolve()
    state = read_profile_state(target)
    if not state:
        init_workspace(target, profile=profile or "minimal-vps", non_interactive=True, port=port or DEFAULT_PORT)
        state = read_profile_state(target)
    chosen = profile or state.get("profile", "minimal-vps")
    if chosen not in PROFILE_FILES:
        raise ProfileError(f"Unknown profile '{chosen}'")
    if chosen != state.get("profile"):
        init_workspace(target, profile=chosen, non_interactive=True, port=port or DEFAULT_PORT)
        state = read_profile_state(target)

    listen_host = host or state.get("api_host", DEFAULT_HOST)
    listen_port = int(port or state.get("api_port", DEFAULT_PORT))
    state_dir = target / ".forgecorp"
    env = {
        **os.environ,
        "FORGECORP_PROFILE": chosen,
        "FORGECORP_DATA_DIR": str(state_dir),
        "FORGECORP_DB_PATH": str(state_dir / "forgecorp.db"),
        "FORGECORP_API_HOST": listen_host,
        "FORGECORP_API_PORT": str(listen_port),
        "FORGECORP_WORKSPACE": str(target),
    }

    if chosen == "full-local":
        compose_file = target / "docker-compose.yml"
        if not compose_file.exists():
            compose_file.write_text(_compose_file(), encoding="utf-8")
        command = ["docker", "compose", "-f", str(compose_file), "up", "-d"]
        if dry_run:
            return {"dry_run": True, "profile": chosen, "command": command, "url": f"http://{listen_host}:{listen_port}/"}
        if not (subprocess.run(["sh", "-c", "command -v docker"], capture_output=True).returncode == 0):
            raise ProfileError("full-local needs Docker; use minimal-vps or install Docker")
        result = subprocess.run(command, cwd=target, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"docker compose up failed: {result.stderr.strip()[-400:]}")
        return {"started": True, "profile": chosen, "mode": "docker-compose", "command": command,
                "url": f"http://{listen_host}:{listen_port}/"}

    command = [
        sys.executable, "-m", "uvicorn", "forgecorp.interfaces.api:create_app",
        "--factory", "--host", listen_host, "--port", str(listen_port),
    ]
    if dry_run:
        return {"dry_run": True, "profile": chosen, "command": command, "url": f"http://{listen_host}:{listen_port}/"}

    existing = running_state(target)
    if existing.get("running"):
        return {**existing, "already_running": True}

    log_path = state_dir / "up.log"
    log_handle = open(log_path, "ab")
    process = subprocess.Popen(
        command,
        cwd=str(target),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    healthy = _wait_for_health(listen_host, listen_port, wait_timeout, process)
    if not healthy:
        if process.poll() is None:
            process.terminate()
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
        raise RuntimeError(f"ForgeCorp failed to become healthy on {listen_host}:{listen_port}: {tail}")

    tailscale: dict[str, Any] | None = None
    if chosen == "hybrid-worker" and os.environ.get("FORGECORP_NO_TAILSCALE") != "1":
        if subprocess.run(["sh", "-c", "command -v tailscale"], capture_output=True).returncode == 0:
            result = subprocess.run(
                ["tailscale", "serve", "--bg", f"http://127.0.0.1:{listen_port}"],
                capture_output=True, text=True, check=False,
            )
            tailscale = {"configured": result.returncode == 0, "output": (result.stdout + result.stderr).strip()[-200:]}
        else:
            tailscale = {"configured": False, "reason": "tailscale CLI not found; run .forgecorp/tailscale-serve.sh on the host"}

    rss_mb = process_tree_rss_mb(process.pid)
    run_state = {
        "running": True,
        "pid": process.pid,
        "profile": chosen,
        "host": listen_host,
        "port": listen_port,
        "url": f"http://{listen_host}:{listen_port}/",
        "rss_mb": rss_mb,
        "ram_budget_mb": int(state.get("ram_budget_mb", DEFAULT_RAM_BUDGET_MB)),
        "log_path": str(log_path),
        "started_at": iso(utcnow()),
    }
    if tailscale is not None:
        run_state["tailscale"] = tailscale
    (state_dir / "state.json").write_text(json.dumps(run_state, indent=2), encoding="utf-8")
    (state_dir / "forgecorp.pid").write_text(str(process.pid), encoding="utf-8")
    Database(state_dir / "forgecorp.db").audit(
        "server.started", actor="up", target=f"{listen_host}:{listen_port}",
        detail={"pid": process.pid, "profile": chosen, "rss_mb": rss_mb},
    )

    if not detach:
        try:
            process.wait()
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        finally:
            (state_dir / "state.json").unlink(missing_ok=True)
            (state_dir / "forgecorp.pid").unlink(missing_ok=True)
            log_handle.close()
        return {**run_state, "running": False, "detached": False}
    log_handle.close()
    return {**run_state, "detached": True}


def running_state(directory: str | Path = ".") -> dict[str, Any]:
    target = Path(directory).resolve()
    state_path = target / ".forgecorp" / "state.json"
    if not state_path.exists():
        return {"running": False}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"running": False}
    pid = int(state.get("pid", 0))
    if not pid or not _is_alive(pid):
        return {**state, "running": False}
    state["running"] = True
    state["rss_mb"] = process_tree_rss_mb(pid)
    return state


def down_workspace(directory: str | Path = ".", *, timeout: float = 8.0) -> dict[str, Any]:
    target = Path(directory).resolve()
    state_path = target / ".forgecorp" / "state.json"
    state = running_state(target)
    if not state.get("running"):
        state_path.unlink(missing_ok=True)
        (target / ".forgecorp" / "forgecorp.pid").unlink(missing_ok=True)
        return {"stopped": False, "running": False}
    pid = int(state["pid"])
    try:
        if state.get("profile") == "full-local":
            subprocess.run(
                ["docker", "compose", "-f", str(target / "docker-compose.yml"), "down"],
                cwd=target, capture_output=True, text=True, check=False,
            )
        else:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and _is_alive(pid):
                time.sleep(0.05)
            if _is_alive(pid):
                os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    state_path.unlink(missing_ok=True)
    (target / ".forgecorp" / "forgecorp.pid").unlink(missing_ok=True)
    return {"stopped": True, "running": False, "pid": pid}


def meet_info(directory: str | Path = ".") -> dict[str, Any]:
    state = running_state(directory)
    url = state.get("url") if state.get("running") else None
    base = url or f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/"
    return {
        "running": bool(state.get("running")),
        "url": base,
        "meet_url": base.rstrip("/") + "/#meet",
        "voice_stack": select_voice_stack(),
        "hint": "Open the URL, go to the Meet tab, or run `tailscale serve` for HTTPS on mobile.",
    }


def handle_deploy_command(args: Any) -> int:
    command = getattr(args, "command", None)
    if command == "init":
        result = init_workspace(
            getattr(args, "dir", "."),
            profile=getattr(args, "profile", None),
            non_interactive=getattr(args, "non_interactive", False),
        )
        print(f"ForgeCorp workspace initialized at {result['workspace']}")
        print(f"Profile: {result['profile']}")
        print(f"Database: {result['db_path']}")
        print(f"Env: {result['env_path']} (edit this to add provider keys)")
        print("Next: run `forgecorp up` (or `forgecorp up --detach` for background).")
        return 0
    if command == "up":
        result = up_workspace(
            getattr(args, "dir", "."),
            profile=getattr(args, "profile", None),
            host=getattr(args, "host", None),
            port=getattr(args, "port", None),
            detach=getattr(args, "detach", False),
            dry_run=getattr(args, "dry_run", False),
        )
        if result.get("dry_run"):
            print(json.dumps(result, indent=2))
            return 0
        if result.get("running") is False:
            print("ForgeCorp stopped.")
            return 0
        print(f"ForgeCorp is running ({result.get('profile')}): {result.get('url')}")
        print(f"PID: {result.get('pid', 'n/a')}  RSS: {result.get('rss_mb', 0)} MB")
        if result.get("tailscale"):
            print(f"Tailscale: {result['tailscale']}")
        return 0
    if command == "down":
        result = down_workspace(getattr(args, "dir", "."))
        print(f"Stopped PID {result.get('pid')}." if result.get("stopped") else "ForgeCorp is not running.")
        return 0
    if command == "meet":
        info = meet_info(getattr(args, "dir", "."))
        if getattr(args, "json", False):
            print(json.dumps(info, indent=2))
        else:
            print(f"Live Voice Meet: {info['meet_url']}")
            print(f"Voice stack: {info['voice_stack']['mode']} ({info['voice_stack']['asr']} + {info['voice_stack']['tts']})")
            print(info["hint"])
        return 0
    raise ProfileError(f"Unsupported deploy command: {command}")
