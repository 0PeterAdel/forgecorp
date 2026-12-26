"""Sandboxed runner for Instinct / Pi agents.

Pi has no built-in sandbox, so it must run inside bubblewrap (Linux) or a
network-isolated Docker container. ``dry_run`` returns the exact command for
inspection without executing it.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from forgecorp.routing.secret_proxy import build_agent_env, redact_secrets


class SandboxUnavailable(RuntimeError):
    pass


class SandboxExecutionError(RuntimeError):
    def __init__(self, message: str, exit_code: int | None = None, output: str = "") -> None:
        self.exit_code = exit_code
        self.output = output
        super().__init__(message)


@dataclass(slots=True)
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    command: list[str]
    mode: str


@dataclass(slots=True)
class PiSandboxRunner:
    workspace: str | Path
    mode: str = "auto"  # auto | bwrap | docker
    image: str = "python:3.12-slim"
    memory_limit: str = "1g"
    network: str = "none"
    timeout: float = 900.0
    dry_run: bool = False

    def select_mode(self) -> str:
        if self.mode != "auto":
            return self.mode
        if shutil.which("bwrap"):
            return "bwrap"
        if shutil.which("docker"):
            return "docker"
        raise SandboxUnavailable("Neither bwrap nor docker is available for Pi sandboxing")

    def build_command(self, command: Sequence[str], *, mode: str | None = None) -> list[str]:
        chosen = mode or self.select_mode()
        workspace = str(Path(self.workspace).resolve())
        command_list = list(command)
        if chosen == "bwrap":
            args = [
                "bwrap",
                "--die-with-parent",
                "--unshare-all",
                "--new-session",
                "--proc", "/proc",
                "--dev", "/dev",
                "--tmpfs", "/tmp",
                "--setenv", "HOME", "/tmp/home",
                "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
                "--chdir", workspace,
                "--bind", workspace, workspace,
            ]
            # Read-only system trees needed by interpreters and node.
            for tree in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt"):
                if os.path.exists(tree):
                    args.extend(["--ro-bind", tree, tree])
            args.extend(["--", *command_list])
            return args
        if chosen == "docker":
            network = "none" if self.network in ("none", "isolated") else self.network
            return [
                "docker", "run", "--rm",
                "--memory", self.memory_limit,
                "--pids-limit", "256",
                "--network", network,
                "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "-v", f"{workspace}:/workspace",
                "-w", "/workspace",
                self.image,
                *command_list,
            ]
        raise SandboxUnavailable(f"Unknown sandbox mode: {chosen}")

    async def run(self, command: Sequence[str], *, env: dict[str, str] | None = None,
                  timeout: float | None = None) -> SandboxResult:
        mode = self.select_mode()
        full_command = self.build_command(command, mode=mode)
        if self.dry_run:
            return SandboxResult(exit_code=0, stdout="", stderr="", command=full_command, mode=mode)

        safe_env = build_agent_env("pi-sandbox", env)
        process = await asyncio.create_subprocess_exec(
            *full_command,
            cwd=str(Path(self.workspace).resolve()),
            env=safe_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=timeout if timeout is not None else self.timeout
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise SandboxExecutionError(f"Sandboxed command timed out after {timeout or self.timeout}s")
        return SandboxResult(
            exit_code=process.returncode or 0,
            stdout=redact_secrets(stdout.decode("utf-8", errors="replace")),
            stderr=redact_secrets(stderr.decode("utf-8", errors="replace")),
            command=full_command,
            mode=mode,
        )


def sandbox_report() -> dict[str, bool | str]:
    bwrap = shutil.which("bwrap")
    docker = shutil.which("docker")
    mode = "bwrap" if bwrap else ("docker" if docker else "unavailable")
    return {"bwrap": bool(bwrap), "docker": bool(docker), "selected": mode}
