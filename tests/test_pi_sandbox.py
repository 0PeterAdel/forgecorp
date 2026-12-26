"""Tests for the Pi/Instinct sandbox runner command builders."""

from __future__ import annotations

from pathlib import Path

from forgecorp.harnesses.pi_sandbox import PiSandboxRunner, sandbox_report


def test_bwrap_command_contains_isolation_flags(tmp_path: Path) -> None:
    runner = PiSandboxRunner(tmp_path, mode="auto", dry_run=True)
    command = runner.build_command(["pi", "--task", "hello"], mode="bwrap")
    assert command[0] == "bwrap"
    assert "--die-with-parent" in command
    assert "--unshare-all" in command
    assert "--new-session" in command
    assert "--setenv" in command and "HOME" in command
    workspace = str(tmp_path.resolve())
    bind_index = command.index("--bind")
    assert command[bind_index + 1 : bind_index + 3] == [workspace, workspace]
    assert command[-3:] == ["pi", "--task", "hello"]


def test_docker_command_is_network_isolated_and_memory_limited(tmp_path: Path) -> None:
    runner = PiSandboxRunner(tmp_path, mode="docker", dry_run=True, image="python:3.12-slim")
    command = runner.build_command(["pi", "run"], mode="docker")
    assert command[:2] == ["docker", "run"]
    assert command[command.index("--network") + 1] == "none"
    assert command[command.index("--memory") + 1] == "1g"
    assert command[command.index("--cap-drop") + 1] == "ALL"
    assert f"{tmp_path.resolve()}:/workspace" in command
    assert command[-2:] == ["pi", "run"]
    assert "no-new-privileges" in command


async def test_dry_run_returns_command_without_executing(tmp_path: Path) -> None:
    runner = PiSandboxRunner(tmp_path, mode="bwrap", dry_run=True)
    result = await runner.run(["pi", "run"])
    assert result.exit_code == 0
    assert result.mode == "bwrap"
    assert result.command[0] == "bwrap"


def test_sandbox_report_and_auto_mode(tmp_path: Path) -> None:
    report = sandbox_report()
    assert set(report) == {"bwrap", "docker", "selected"}
    assert report["selected"] in {"bwrap", "docker", "unavailable"}
    runner = PiSandboxRunner(tmp_path, mode="bwrap", dry_run=True)
    assert runner.select_mode() == "bwrap"
