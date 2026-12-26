"""Minimal ``.env`` loader for ForgeCorp.

Reads local configuration into ``os.environ`` without overriding values that
are already set to a non-empty string. Never logs values.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import MutableMapping


def env_candidates(path: str | Path | None = None) -> list[Path]:
    if path is not None:
        return [Path(path)]
    candidates: list[Path] = []
    workspace = os.environ.get("FORGECORP_WORKSPACE")
    if workspace:
        candidates.append(Path(workspace) / ".env")
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path(__file__).resolve().parents[1] / ".env")
    seen: set[Path] = set()
    unique: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(candidate)
    return unique


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_dotenv(
    path: str | Path | None = None,
    *,
    override: bool = False,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, str]:
    """Load the first existing ``.env`` file and return the applied values."""
    env = os.environ if environ is None else environ
    applied: dict[str, str] = {}
    for candidate in env_candidates(path):
        if not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        for key, value in parse_env_text(text).items():
            current = env.get(key)
            if override or not current:
                env[key] = value
                applied[key] = value
        break
    return applied
