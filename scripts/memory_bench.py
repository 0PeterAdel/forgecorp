#!/usr/bin/env python3
"""Measure ForgeCorp Profile A resident memory (idle + first request).

Usage:
    uv run python scripts/memory_bench.py [--profile minimal-vps] [--limit-mb 1800]

Runs `forgecorp init` + `forgecorp up --detach` in a temporary workspace,
calls /api/health and /api/status, reads the server process RSS, and reports
PASS/FAIL against the 1.8 GB budget. Exits non-zero on failure.
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_cli(*args: str, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "forgecorp.cli", *args],
        cwd=cwd, capture_output=True, text=True, check=False, timeout=90,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default="minimal-vps")
    parser.add_argument("--limit-mb", type=float, default=1800.0)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)

    workspace = Path(tempfile.mkdtemp(prefix="forgecorp-bench-"))
    port = free_port()
    report: dict = {"profile": args.profile, "limit_mb": args.limit_mb, "workspace": str(workspace)}
    try:
        init = run_cli("init", "--non-interactive", "--profile", args.profile, "--dir", str(workspace))
        if init.returncode != 0:
            report["error"] = init.stderr[-500:] or init.stdout[-500:]
            print(json.dumps(report, indent=2))
            return 1
        up = run_cli("up", "--dir", str(workspace), "--port", str(port), "--detach")
        if up.returncode != 0:
            report["error"] = up.stderr[-500:] or up.stdout[-500:]
            print(json.dumps(report, indent=2))
            return 1
        state = json.loads((workspace / ".forgecorp" / "state.json").read_text(encoding="utf-8"))
        report["pid"] = state["pid"]
        report["idle_rss_mb"] = state["rss_mb"]

        for path in ("/api/health", "/api/status", "/api/tasks"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
                response.read()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
                response.read()
        except Exception:  # noqa: BLE001 - PWA static is optional in benchmark
            pass

        status = run_cli("status", "--dir", str(workspace), "--json")
        if status.returncode == 0:
            try:
                active_rss = json.loads(status.stdout).get("server", {}).get("rss_mb")
            except ValueError:
                active_rss = None
        else:
            active_rss = None
        report["active_rss_mb"] = active_rss if active_rss is not None else state["rss_mb"]
        report["pass"] = bool(report["active_rss_mb"] is not None and report["active_rss_mb"] < args.limit_mb)
        print(json.dumps(report, indent=2))
        return 0 if report["pass"] else 1
    finally:
        run_cli("down", "--dir", str(workspace))
        if not args.keep:
            shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
