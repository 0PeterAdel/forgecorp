"""ForgeCorp command line interface."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from forgecorp import __version__

TOOL_SPECS: dict[str, tuple[list[str], str]] = {
    "opencode": (["opencode", "--version"], "ACP harness (OpenCode + FreeLLMAPI)"),
    "codex": (["codex", "--version"], "OpenAI Codex CLI"),
    "agy": (["agy", "--version"], "Google Antigravity CLI"),
    "claude": (["claude", "--version"], "Claude Code CLI (optional)"),
    "docker": (["docker", "--version"], "Docker (full-local profile / Pi sandbox)"),
    "tailscale": (["tailscale", "version"], "Tailscale (hybrid-worker HTTPS)"),
    "bwrap": (["bwrap", "--version"], "bubblewrap (Pi sandbox)"),
    "uv": (["uv", "--version"], "uv Python package manager"),
}
PROFILE_CHOICES = ["minimal-vps", "full-local", "hybrid-worker"]


@dataclass(slots=True)
class ToolStatus:
    name: str
    installed: bool
    path: str | None
    version: str | None
    purpose: str


@dataclass(slots=True)
class SystemReport:
    forgecorp_version: str
    os: str
    kernel: str
    arch: str
    cpu_count: int
    ram_total_mb: int
    ram_available_mb: int
    python_version: str
    tools: list[ToolStatus]
    recommended_profile: str
    profile_reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_meminfo_mb(path: Path = Path("/proc/meminfo")) -> tuple[int, int]:
    """Return (total_mb, available_mb) from /proc/meminfo, or (0, 0)."""
    total_kb = available_kb = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                available_kb = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return 0, 0
    return total_kb // 1024, available_kb // 1024


def _probe_version(command: list[str], timeout: float = 2.0) -> str | None:
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (proc.stdout or proc.stderr or "").strip().splitlines()
    if not output:
        return None
    return output[0][:120]


def detect_tools(
    *,
    which: Callable[[str], str | None] = shutil.which,
    probe: Callable[[list[str]], str | None] = _probe_version,
    names: Iterable[str] | None = None,
) -> list[ToolStatus]:
    result: list[ToolStatus] = []
    for name in names or TOOL_SPECS:
        command, purpose = TOOL_SPECS[name]
        path = which(command[0])
        if path is None:
            result.append(ToolStatus(name=name, installed=False, path=None, version=None, purpose=purpose))
            continue
        # Avoid blocking doctor on a harness that starts a slow first-run install.
        version = probe([path, *command[1:]])
        result.append(ToolStatus(name=name, installed=True, path=path, version=version, purpose=purpose))
    return result


def recommend_profile(ram_total_mb: int, tools: list[ToolStatus]) -> tuple[str, str]:
    """Pick the lightest profile that still matches the machine's capability."""
    by_name = {tool.name: tool for tool in tools}
    if by_name.get("tailscale") and by_name["tailscale"].installed and ram_total_mb >= 8192:
        return "hybrid-worker", "Tailscale and >= 8 GB RAM: local core plus remote A2A worker and HTTPS control."
    if by_name.get("docker") and by_name["docker"].installed and ram_total_mb >= 8192:
        return "full-local", "Docker and >= 8 GB RAM: full stack with LiveKit, MetaMCP, and compose services."
    if ram_total_mb and ram_total_mb < 4096:
        return "minimal-vps", f"{ram_total_mb} MB RAM: native SQLite/FastAPI core stays under the 1.8 GB budget."
    return "minimal-vps", "Default lightweight single-process profile (FastAPI + SQLite WAL, no Docker/Redis)."


def collect_report() -> SystemReport:
    ram_total, ram_available = read_meminfo_mb()
    tools = detect_tools()
    profile, reason = recommend_profile(ram_total, tools)
    return SystemReport(
        forgecorp_version=__version__,
        os=platform.platform(),
        kernel=platform.release(),
        arch=platform.machine(),
        cpu_count=os.cpu_count() or 0,
        ram_total_mb=ram_total,
        ram_available_mb=ram_available,
        python_version=platform.python_version(),
        tools=tools,
        recommended_profile=profile,
        profile_reason=reason,
    )


def render_report(report: SystemReport) -> str:
    lines = [
        f"ForgeCorp {report.forgecorp_version} — system doctor",
        f"OS:          {report.os} ({report.arch})",
        f"Kernel:      {report.kernel}",
        f"CPU cores:   {report.cpu_count}",
        f"RAM:         {report.ram_total_mb} MB total / {report.ram_available_mb} MB available",
        f"Python:      {report.python_version}",
        "",
        "Tools:",
    ]
    for tool in report.tools:
        if tool.installed:
            version = f" ({tool.version})" if tool.version else " (version probe unavailable)"
            lines.append(f"  [ok]   {tool.name:<10} {tool.path}{version}")
        else:
            lines.append(f"  [miss] {tool.name:<10} — {tool.purpose}")
    lines.extend(
        [
            "",
            f"Recommended profile: {report.recommended_profile}",
            f"Why: {report.profile_reason}",
        ]
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forgecorp", description="Autonomous AI engineering company")
    parser.add_argument("--version", action="version", version=f"forgecorp {__version__}")
    sub = parser.add_subparsers(dest="command")

    doctor = sub.add_parser("doctor", help="Inspect this machine and recommend a deployment profile")
    doctor.add_argument("--json", action="store_true", help="Print the report as JSON")
    doctor.add_argument("--no-probe", action="store_true", help="Only check tool paths, do not run --version")

    status = sub.add_parser("status", help="Show board status and running server state")
    status.add_argument("--dir", default=".", help="Workspace directory")
    status.add_argument("--json", action="store_true", help="Print status as JSON")

    init = sub.add_parser("init", help="Initialize a ForgeCorp workspace")
    init.add_argument("--profile", choices=PROFILE_CHOICES, default=None)
    init.add_argument("--dir", default=".")
    init.add_argument("--non-interactive", action="store_true")

    up = sub.add_parser("up", help="Start the ForgeCorp core service")
    up.add_argument("--profile", choices=PROFILE_CHOICES, default=None)
    up.add_argument("--dir", default=".")
    up.add_argument("--host", default=None)
    up.add_argument("--port", type=int, default=None)
    up.add_argument("--detach", action="store_true", help="Run in the background and wait for health")
    up.add_argument("--dry-run", action="store_true", help="Print the launch command without starting")

    down = sub.add_parser("down", help="Stop a detached ForgeCorp core service")
    down.add_argument("--dir", default=".")

    meet = sub.add_parser("meet", help="Show the Live Voice Meet room URL")
    meet.add_argument("--dir", default=".")
    meet.add_argument("--json", action="store_true")
    return parser


def _status(args: argparse.Namespace | None = None) -> int:
    from forgecorp.core.db import Database
    from forgecorp.deploy import running_state

    directory = Path(getattr(args, "dir", ".") if args is not None else ".")
    data_dir = Path(os.environ.get("FORGECORP_DATA_DIR", str(directory / ".forgecorp")))
    db_path = Path(os.environ.get("FORGECORP_DB_PATH", str(data_dir / "forgecorp.db")))
    server = running_state(directory)
    payload: dict[str, Any] = {"database": str(db_path), "server": server, "tasks": []}
    if db_path.exists():
        db = Database(db_path)
        tasks = db.list_tasks()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task.status] = counts.get(task.status, 0) + 1
        payload["tasks"] = [
            {"id": task.id, "status": task.status, "role": task.role, "title": task.title}
            for task in tasks
        ]
        payload["tasks_total"] = len(tasks)
        payload["tasks_by_status"] = counts
    elif not server.get("running"):
        if args is not None and getattr(args, "json", False):
            print(json.dumps(payload, indent=2))
        else:
            print(f"No database at {db_path}. Run 'forgecorp init' first.")
        return 1
    if args is not None and getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return 0
    if server.get("running"):
        print(f"Server: running ({server.get('profile')}) {server.get('url')} pid={server.get('pid')} rss={server.get('rss_mb')} MB")
    else:
        print("Server: not running")
    print(f"Database: {db_path}")
    tasks = payload["tasks"]
    counts = payload.get("tasks_by_status", {})
    print(f"Tasks: {len(tasks)} " + " ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    for task in tasks:
        print(f"  [{task['status']:>11}] {task['id']} ({task['role']}) {task['title']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "doctor":
        if args.no_probe:
            tools = detect_tools(probe=lambda _cmd: None)
            ram_total, ram_available = read_meminfo_mb()
            profile, reason = recommend_profile(ram_total, tools)
            report = SystemReport(
                forgecorp_version=__version__,
                os=platform.platform(),
                kernel=platform.release(),
                arch=platform.machine(),
                cpu_count=os.cpu_count() or 0,
                ram_total_mb=ram_total,
                ram_available_mb=ram_available,
                python_version=platform.python_version(),
                tools=tools,
                recommended_profile=profile,
                profile_reason=reason,
            )
        else:
            report = collect_report()
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(render_report(report))
        return 0
    if args.command == "status":
        return _status(args)
    if args.command in {"init", "up", "meet", "down"}:
        from forgecorp.deploy import handle_deploy_command

        return handle_deploy_command(args)
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
