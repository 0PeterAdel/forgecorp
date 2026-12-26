"""MetaMCP namespace generator, Composio upstream, and skills/ sync.

Generates one MetaMCP namespace per role persona. Composio is mounted as a
single upstream MCP server and the local ``skills/`` library is validated and
synchronized into the runtime directory.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from forgecorp.routing.ladder import RoleRegistry, config_dir, load_roles

INTERNAL_TOOLS_BY_ROLE: dict[str, list[str]] = {
    "cto": ["agent_mail", "file_lease", "session_read", "memory"],
    "backend": ["agent_mail", "file_lease", "session_read", "memory"],
    "frontend": ["agent_mail", "file_lease", "session_read", "memory"],
    "analyst": ["agent_mail", "file_lease", "session_read", "memory"],
    "qa": ["agent_mail", "file_lease", "session_read", "memory"],
}
DEFAULT_INTERNAL_TOOLS = ["agent_mail", "file_lease", "session_read", "memory"]
COMPOSIO_MCP_URL = "https://mcp.composio.dev/mcp"


@dataclass(slots=True)
class Skill:
    name: str
    description: str
    path: str
    body_chars: int


def parse_skill_file(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"{path}: missing YAML frontmatter")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError(f"{path}: unterminated frontmatter")
    meta = yaml.safe_load(parts[1]) or {}
    name = str(meta.get("name") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name or not description:
        raise ValueError(f"{path}: frontmatter requires name and description")
    if name != path.parent.name:
        raise ValueError(f"{path}: skill name '{name}' must match directory '{path.parent.name}'")
    body = parts[2].strip()
    if not body:
        raise ValueError(f"{path}: skill body is empty")
    return Skill(name=name, description=description, path=str(path.parent), body_chars=len(body))


def load_skills(skills_dir: str | Path) -> tuple[list[Skill], list[dict[str, str]]]:
    root = Path(skills_dir)
    skills: list[Skill] = []
    errors: list[dict[str, str]] = []
    if not root.exists():
        return skills, [{"path": str(root), "error": "skills directory does not exist"}]
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        skill_file = child / "SKILL.md"
        if not skill_file.exists():
            errors.append({"path": str(child), "error": "missing SKILL.md"})
            continue
        try:
            skills.append(parse_skill_file(skill_file))
        except (ValueError, yaml.YAMLError) as exc:
            errors.append({"path": str(skill_file), "error": str(exc)})
    return skills, errors


def sync_skills(skills_dir: str | Path, target_dir: str | Path) -> dict[str, Any]:
    skills, errors = load_skills(skills_dir)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    synced: list[str] = []
    for skill in skills:
        destination = target / skill.name
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(skill.path, destination)
        synced.append(skill.name)
    index = {
        "skills": [
            {"name": skill.name, "description": skill.description, "path": str(target / skill.name)}
            for skill in skills
        ],
        "errors": errors,
    }
    index_path = target / "index.json"
    index_path.write_text(json.dumps(index, indent=2), encoding="utf-8")
    return {"synced": synced, "errors": errors, "index_path": str(index_path)}


def generate_metamcp_config(
    roles: RoleRegistry | None = None,
    *,
    db_path: str = ".forgecorp/forgecorp.db",
    skill_names: list[str] | None = None,
) -> dict[str, Any]:
    """Build MetaMCP namespaces (one per role) and upstream definitions."""
    registry = roles or load_roles(Path(os.environ["FORGECORP_ROLES_FILE"]) if os.environ.get("FORGECORP_ROLES_FILE") else None)
    if skill_names is None:
        try:
            default_skills_dir = config_dir().parent / "skills"
            skill_names = [skill.name for skill in load_skills(default_skills_dir)[0]]
        except Exception:  # noqa: BLE001 - config may be absent in installed mode
            skill_names = []
    namespaces = []
    for name, role in registry.roles.items():
        internal_tools = INTERNAL_TOOLS_BY_ROLE.get(name, DEFAULT_INTERNAL_TOOLS)
        namespaces.append(
            {
                "name": f"forgecorp-{name}",
                "description": role.persona,
                "display_name": role.display_name,
                "upstreams": ["forgecorp-internal", "composio"],
                "tools": [f"forgecorp-internal:{tool}" for tool in internal_tools] + ["composio:*"],
                "skills": list(skill_names),
            }
        )
    return {
        "version": 1,
        "upstreams": {
            "forgecorp-internal": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "forgecorp.mcp_hub.internal_mcp", "--db", db_path],
                "enabled": True,
            },
            "composio": {
                "transport": "http",
                "url": os.environ.get("COMPOSIO_MCP_URL", COMPOSIO_MCP_URL),
                "api_key_env": "COMPOSIO_API_KEY",
                "enabled": True,
                "description": "Composio tools mounted as one upstream MCP server.",
            },
        },
        "namespaces": namespaces,
    }


def write_metamcp_config(config: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return target


def apply_metamcp_config(
    config: dict[str, Any],
    *,
    metamcp_url: str | None = None,
    dry_run: bool = True,
    output_path: str | Path = ".forgecorp/metamcp/namespaces.json",
) -> dict[str, Any]:
    """Validate and persist namespace config; remote push is explicit (dry_run default)."""
    names = [namespace["name"] for namespace in config.get("namespaces", [])]
    if len(names) != len(set(names)):
        raise ValueError("duplicate MetaMCP namespace names")
    upstreams = config.get("upstreams", {})
    if "forgecorp-internal" not in upstreams or "composio" not in upstreams:
        raise ValueError("MetaMCP config requires forgecorp-internal and composio upstreams")
    path = write_metamcp_config(config, output_path)
    applied = False
    if not dry_run and metamcp_url:
        # Remote MetaMCP sync is an explicit opt-in hook (offline-safe default).
        applied = False
    return {"applied": applied, "dry_run": dry_run, "path": str(path), "namespaces": names}
