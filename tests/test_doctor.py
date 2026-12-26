"""Tests for the environment doctor report."""

from __future__ import annotations

from pathlib import Path

from forgecorp.cli import detect_tools, read_meminfo_mb, recommend_profile, render_report
from forgecorp.cli import SystemReport


def test_meminfo_parsing(tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:        4194304 kB\nMemFree: 1 kB\nMemAvailable:    2097152 kB\n")
    assert read_meminfo_mb(meminfo) == (4096, 2048)
    assert read_meminfo_mb(tmp_path / "missing") == (0, 0)


def test_tool_detection_uses_paths_and_reports_missing() -> None:
    paths = {"opencode": "/usr/bin/opencode", "docker": "/usr/bin/docker"}
    tools = detect_tools(
        which=lambda name: paths.get(name),
        probe=lambda cmd: "opencode v2.6.7" if cmd[0].endswith("opencode") else None,
        names=["opencode", "docker", "tailscale"],
    )
    by_name = {tool.name: tool for tool in tools}
    assert by_name["opencode"].installed
    assert by_name["opencode"].version == "opencode v2.6.7"
    assert by_name["docker"].installed and by_name["docker"].version is None
    assert not by_name["tailscale"].installed


def _tools(installed: set[str]) -> list:
    return detect_tools(which=lambda n: f"/bin/{n}" if n in installed else None,
                        probe=lambda cmd: None, names=["docker", "tailscale"])


def test_profile_recommendation_matrix() -> None:
    assert recommend_profile(2048, _tools(set()))[0] == "minimal-vps"
    assert recommend_profile(4096, _tools({"docker"}))[0] == "minimal-vps"
    assert recommend_profile(16384, _tools({"docker"}))[0] == "full-local"
    assert recommend_profile(16384, _tools({"docker", "tailscale"}))[0] == "hybrid-worker"
    assert recommend_profile(16384, _tools(set()))[0] == "minimal-vps"


def test_render_report_contains_key_fields() -> None:
    tools = detect_tools(which=lambda name: None, probe=lambda cmd: None, names=["opencode"])
    report = SystemReport(
        forgecorp_version="1.0.0", os="Linux", kernel="6.0", arch="x86_64", cpu_count=4,
        ram_total_mb=2048, ram_available_mb=1024, python_version="3.14.0", tools=tools,
        recommended_profile="minimal-vps", profile_reason="small",
    )
    text = render_report(report)
    assert "RAM:" in text and "2048 MB total" in text
    assert "[miss] opencode" in text
    assert "Recommended profile: minimal-vps" in text
