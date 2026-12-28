"""FastAPI REST + WebSocket API serving the mobile-first PWA and boardroom."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import platform
import re
import subprocess
import time
import uuid
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Any

import yaml
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from forgecorp import __version__
from forgecorp.cli import detect_tools, probe_freellmapi
from forgecorp.core.db import Database, Task, iso, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.employees import (
    DEPARTMENTS as EMPLOYEE_DEPARTMENTS,
    ROLE_PACKS as EMPLOYEE_ROLE_PACKS,
    BudgetExceededError,
    check_spend_guardrails,
    evaluate_employee_budget,
    get_role_pack,
    seed_default_employees,
)
from forgecorp.env import load_dotenv
from forgecorp.integrations import catalog as integration_catalog
from forgecorp.integrations import catalog_sync, executor as integration_executor, mcp_gateway
from forgecorp.mcp_hub import connector_hub
from forgecorp.mcp_hub import skills_store
from forgecorp.interfaces.meeting_compiler import (
    approve_meeting,
    reject_meeting,
    submit_meeting_async,
)
from forgecorp.interfaces.telegram_bot import NtfyNotifier, TelegramBot, format_approval_card
from forgecorp.interfaces.voice_room import (
    ASRUnavailable,
    GeminiLiveClient,
    GroqWhisperASR,
    VoiceRoom,
    build_tts_from_env,
    detect_language_code,
    extract_decisions,
    select_voice_stack,
)
from forgecorp.mcp_hub.internal_mcp import (
    SUPPORTED_PROTOCOL_VERSIONS,
    InternalMCP,
    create_mcp_router,
)
from forgecorp.memory.ace_playbook import ACEMemory
from forgecorp.routing import provider_catalog, provider_control, provider_hub, unified_gateway
from forgecorp.routing.ladder import CapabilityRouter, config_dir, load_roles
from forgecorp.routing.secret_proxy import redact_secrets

REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS_NAMES = ("opencode", "codex", "agy", "claude", "pi")
THREAD_KINDS = {"chat", "boardroom"}
THREAD_MODES = {"direct", "boardroom", "sprint"}
SETTINGS_DEFAULTS: dict[str, Any] = {
    "auto_launch": False,
    "default_mode": "direct",
    "default_role": "all",
    "workspace_label": "Local Workspace",
}
BUILT_IN_SKILLS: list[dict[str, str]] = [
    {"name": "Boardroom floor control", "kind": "voice", "detail": "Single-ingress coordinator with Gemini Live or Groq Whisper + Piper/Kokoro fallback."},
    {"name": "Meeting compiler", "kind": "planner", "detail": "Bilingual Arabic/English transcript to dependency-linked fixed task contracts."},
    {"name": "Verification gate", "kind": "quality", "detail": "Runs acceptance commands in the task worktree and only marks done on exit code 0."},
    {"name": "Worktree steward", "kind": "git", "detail": "Isolated Git worktrees, branch locking, and lease conflict checks."},
    {"name": "ACE playbooks", "kind": "memory", "detail": "Helpful/harmful role rules learned from verified outcomes and curated to a bounded size."},
    {"name": "Policy gates", "kind": "safety", "detail": "Risk classification before dispatch plus secret redaction across logs and API responses."},
]


class TaskCreate(BaseModel):
    id: str
    title: str
    goal: str
    role: str = "backend"
    priority: int = 0
    acceptance_criteria: list[str | dict[str, Any]] = Field(default_factory=list)
    branch: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class CompileRequest(BaseModel):
    transcript: str | list[dict[str, Any]]
    title: str | None = None
    chat_id: str | None = None
    acceptance_commands: dict[str, list[str]] | None = None
    use_llm: bool | None = None
    auto_launch: bool | None = None


class DecisionRequest(BaseModel):
    approver: str = "human"


class BoardroomSettingsPatch(BaseModel):
    floor_coordinator_provider: str | None = None
    floor_coordinator_model: str | None = None
    floor_timeout_seconds: float | None = None
    stt_language: str | None = None
    tts_enabled: bool | None = None
    captions_enabled: bool | None = None


class BoardroomCompileRequest(BaseModel):
    transcript: str | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list)
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    title: str | None = None
    use_llm: bool | None = None
    auto_launch: bool | None = None


class ExternalBridgeRequest(BaseModel):
    url: str | None = None
    provider: str | None = None
    status: str | None = None
    title: str | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list)
    decisions: list[dict[str, Any]] = Field(default_factory=list)


class EmployeeCreateRequest(BaseModel):
    pack_id: str | None = None
    slug: str | None = None
    name: str | None = None
    title: str | None = None
    department: str | None = None
    reports_to_id: str | None = None
    status: str = "active"
    provider_slug: str | None = None
    model_id: str | None = None
    soul_md: str | None = None
    heartbeat_md: str | None = None
    heartbeat_cadence: str | None = None
    monthly_budget_usd: float | None = None
    monthly_token_cap: int | None = None
    assigned_skills: list[str] = Field(default_factory=list)
    tool_permissions: dict[str, str] = Field(default_factory=dict)


class EmployeePatchRequest(BaseModel):
    slug: str | None = None
    name: str | None = None
    title: str | None = None
    department: str | None = None
    reports_to_id: str | None = None
    status: str | None = None
    provider_slug: str | None = None
    model_id: str | None = None
    soul_md: str | None = None
    heartbeat_md: str | None = None
    heartbeat_cadence: str | None = None
    monthly_budget_usd: float | None = None
    monthly_token_cap: int | None = None
    assigned_skills: list[str] | None = None
    tool_permissions: dict[str, str] | None = None


class CompanyBudgetPatchRequest(BaseModel):
    monthly_cap_usd: float | None = None
    monthly_token_cap: int | None = None
    hard_stop_enabled: StrictBool | None = None


class EmployeeCheckoutRequest(BaseModel):
    task_id: str
    lease_seconds: int = 1800


class EmployeeSteerRequest(BaseModel):
    instruction: str


class ChatRequest(BaseModel):
    text: str
    role: str = "cto"
    model: str | None = None
    harness: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class ThreadCreate(BaseModel):
    title: str | None = None
    kind: str = "chat"
    mode: str = "direct"
    role: str = "all"


class ThreadPatch(BaseModel):
    title: str | None = None
    messages: list[dict[str, Any]] | None = None
    kind: str | None = None
    mode: str | None = None
    role: str | None = None


class RoleConfigPatch(BaseModel):
    preferred_harness: str | None = None
    preferred_tier: str | None = None
    model: str | None = None


class RolesConfigUpdate(BaseModel):
    roles: dict[str, RoleConfigPatch]


class SettingsUpdate(BaseModel):
    auto_launch: StrictBool | None = None
    default_mode: str | None = None
    default_role: str | None = None
    workspace_label: str | None = None


class ProviderChannelCreate(BaseModel):
    name: str | None = None
    provider_type: str = "custom"
    base_url: str = ""
    api_key: str | None = None
    key_label: str | None = None
    enabled: bool = True
    priority: int = 100
    weight: int = 1
    rotation_strategy: str = "priority"
    model_mapping: dict[str, str] = Field(default_factory=dict)
    cooldown_seconds: int = 60


class ProviderChannelUpdate(BaseModel):
    name: str | None = None
    provider_type: str | None = None
    base_url: str | None = None
    enabled: StrictBool | None = None
    priority: int | None = None
    weight: int | None = None
    rotation_strategy: str | None = None
    model_mapping: dict[str, str] | None = None
    cooldown_seconds: int | None = None


class ProviderKeyCreate(BaseModel):
    label: str | None = None
    secret: str
    enabled: bool = True


class ProviderKeyUpdate(BaseModel):
    label: str | None = None
    secret: str | None = None
    enabled: StrictBool | None = None
    reset_health: bool = False
    priority: int | None = None
    weight: int | None = None
    rotation_strategy: str | None = None


class ProviderKeyBulkCreate(BaseModel):
    provider_slug: str
    keys: list[str] = Field(default_factory=list)
    secret: str | None = None
    label: str | None = None
    enabled: bool = True
    custom_base_url: str | None = None
    protocol: str | None = None
    priority: int = 100
    weight: int = 1


class ProviderImportRequest(BaseModel):
    content: str = ""
    content_base64: str | None = None
    filename: str = ""
    dry_run: bool = True


class ProviderCustomCreate(BaseModel):
    name: str
    base_url: str
    protocol: str = "openai"
    api_key: str | None = None
    models: list[str] | str = Field(default_factory=list)
    label: str | None = None
    priority: int = 100
    weight: int = 1


class ProviderSlugPatch(BaseModel):
    enabled: StrictBool | None = None
    rotation_strategy: str | None = None
    base_url: str | None = None
    name: str | None = None
    priority: int | None = None
    weight: int | None = None


class ProviderCheckAll(BaseModel):
    auto_disable_failed: bool = False


class UnifiedKeyPatch(BaseModel):
    require_auth_localhost: StrictBool | None = None


class AnthropicConfigPatch(BaseModel):
    aliases: dict[str, str] | None = None
    require_auth_localhost: StrictBool | None = None


class QuotaSettingsPatch(BaseModel):
    auto_disable_dead: StrictBool


class ProviderTestAll(BaseModel):
    auto_disable_failed: bool = False


class ProviderRouterUpdate(BaseModel):
    base_url: str | None = None
    default_rotation_strategy: str | None = None


class McpServerCreate(BaseModel):
    name: str
    transport: str = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class McpServerUpdate(BaseModel):
    name: str | None = None
    transport: str | None = None
    command: str | None = None
    args: list[str] | None = None
    url: str | None = None
    env: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    enabled: StrictBool | None = None


class McpProbeRequest(BaseModel):
    name: str = "probe"
    transport: str = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)


class McpPermissionsUpdate(BaseModel):
    permissions: dict[str, str]


class SkillInstallRequest(BaseModel):
    source: str
    agents: list[str] | None = None


class SkillUploadRequest(BaseModel):
    filename: str = "SKILL.md"
    content_base64: str


class ConnectorConnect(BaseModel):
    config: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class ConnectorPatch(BaseModel):
    enabled: StrictBool


class AppConnectRequest(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict)
    config: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class AppConnectionPatch(BaseModel):
    enabled: StrictBool | None = None
    role_permissions: dict[str, str] | None = None


class ConnectionToolCall(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    role: str | None = None


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active:
            self.active.remove(websocket)

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for websocket in list(self.active):
            try:
                await websocket.send_json(event)
            except Exception:  # noqa: BLE001 - client may have disconnected
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)


def task_to_dict(task: Task) -> dict[str, Any]:
    data = asdict(task)
    data["depends_on"] = []
    return data


def _board_summary(db: Database) -> dict[str, Any]:
    tasks = db.list_tasks()
    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    return {
        "tasks_total": len(tasks),
        "tasks_by_status": counts,
        "ready": len(db.ready_tasks()),
        "approvals_pending": len(db.list_approval_cards(status="pending")),
    }


def _cooldown_rows(database: Database) -> list[dict[str, Any]]:
    with database.connect() as conn:
        rows = conn.execute("SELECT * FROM provider_cooldowns ORDER BY provider_key").fetchall()
    now = utcnow()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["active"] = parse_iso(item["cooldown_until"]) > now
        except Exception:  # noqa: BLE001
            item["active"] = False
        result.append(item)
    return result


def _worktree_rows(repo: Path | None) -> list[dict[str, Any]]:
    if repo is None or not (repo / ".git").exists():
        return []
    proc = subprocess.run(
        ["git", "worktree", "list", "--porcelain"], cwd=repo, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return []
    worktrees: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            if current:
                worktrees.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["path"] = value
        elif key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif key == "HEAD":
            current["head"] = value
        elif key == "detached":
            current["detached"] = True
    if current:
        worktrees.append(current)
    return worktrees


def create_app(
    *,
    db: Database | None = None,
    db_path: str | Path | None = None,
    repo_path: str | Path | None = None,
    orchestrator: Any = None,
    web_dir: str | Path | None = None,
    telegram: TelegramBot | None = None,
    notifier: NtfyNotifier | None = None,
    roles: Any = None,
    router: CapabilityRouter | None = None,
    voice_overrides: dict[str, Any] | None = None,
    roles_path: str | Path | None = None,
) -> FastAPI:
    if not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("FORGECORP_NO_DOTENV"):
        load_dotenv()
    resolved_db_path = db_path or os.environ.get("FORGECORP_DB_PATH", ".forgecorp/forgecorp.db")
    database = db or Database(resolved_db_path)
    repo = Path(repo_path).resolve() if repo_path else None
    roles_file = Path(roles_path) if roles_path else config_dir() / "roles.yaml"
    # Production defaults are real transports. dry_run=True is only for tests.
    bot = telegram or TelegramBot()
    alerts = notifier or NtfyNotifier()
    registry = roles or load_roles(roles_file if roles is None else None)

    capability_router = router
    if capability_router is None and os.environ.get("FREELLMAPI_API_KEY"):
        try:
            capability_router = CapabilityRouter(database)
        except Exception:  # noqa: BLE001 - config may be absent; deterministic fallback stays available
            capability_router = None

    app = FastAPI(title="ForgeCorp", version=__version__)
    manager = ConnectionManager()
    app.state.db = database
    app.state.orchestrator = orchestrator
    app.state.repo_path = repo
    app.state.telegram = bot
    app.state.notifier = alerts
    app.state.events = manager
    app.state.roles = registry
    app.state.router = capability_router
    app.state.voice_overrides = dict(voice_overrides or {})
    app.state.active_boardroom_room = None
    secret_box = SecretBox(database.path.parent / ".orx" / "secret.key")
    app.state.secret_box = secret_box
    skills_root = (
        repo / ".agents" / "skills"
        if repo is not None
        else Path(os.environ.get("FORGECORP_SKILLS_DIR", str(REPO_ROOT / ".agents" / "skills")))
    )
    skills_lock_path = (repo if repo is not None else REPO_ROOT) / "skills-lock.json"
    app.state.skills_root = skills_root
    app.state.skills_lock_path = skills_lock_path
    try:
        provider_hub.ensure_default_channel(database, secret_box)
    except Exception:  # noqa: BLE001 - channel seeding must never block startup
        pass
    try:
        unified_gateway.ensure_unified_key(database, secret_box)
    except Exception:  # noqa: BLE001 - key seeding must never block startup
        pass
    try:
        integration_catalog.ensure_seeded(database)
    except Exception:  # noqa: BLE001 - bundled catalog seeding must never block startup
        pass
    try:
        seed_default_employees(database)
    except Exception:  # noqa: BLE001 - employee seeding must never block startup
        pass

    def _router_settings() -> dict[str, Any]:
        stored = database.get_settings()
        base_url = provider_hub.PROVIDER_PRESETS["freellmapi"]["base_url"]
        try:
            base_url = str(json.loads(stored.get("freellmapi_base_url", "null")) or base_url)
        except (TypeError, ValueError):
            base_url = os.environ.get("FREELLMAPI_BASE_URL", base_url)
        strategy = "priority"
        try:
            value = json.loads(stored.get("default_rotation_strategy", "\"priority\""))
            if value in provider_hub.ROTATION_STRATEGIES:
                strategy = value
        except (TypeError, ValueError):
            strategy = "priority"
        freellmapi_channel = database.find_provider_channel("freellmapi") or next(
            (item for item in database.list_provider_channels() if item["provider_type"] == "freellmapi"), None
        )
        return {
            "base_url": base_url,
            "default_rotation_strategy": strategy,
            "freellmapi_base_url": (freellmapi_channel or {}).get("base_url") or base_url,
        }

    def _providers_payload(freelmapi_health: dict[str, Any] | None = None) -> dict[str, Any]:
        channels = [
            provider_hub.public_channel(database, secret_box, channel)
            for channel in database.list_provider_channels()
        ]
        keys = [key for channel in channels for key in channel["keys"]]
        strategy = _router_settings()["default_rotation_strategy"]
        freellmapi_channel = next((item for item in channels if item["provider_type"] == "freellmapi"), None)
        health = dict(freelmapi_health or {})
        return {
            "providers": channels,
            "keys": keys,
            "count": len(channels),
            "router": {
                **_router_settings(),
                "freellmapi_health": health,
                "freellmapi_live": bool(health.get("live")),
                "freellmapi_models_count": int(health.get("models_count") or 0),
            },
            "secret_storage": secret_box.status(),
            "provider_types": list(provider_hub.PROVIDER_TYPES),
            "rotation_strategies": list(provider_hub.ROTATION_STRATEGIES),
            "presets": {
                key: {
                    "name": value["name"],
                    "base_url": value["base_url"],
                    "auth": value["auth"],
                    "key_hint": value.get("key_hint", ""),
                }
                for key, value in provider_hub.PROVIDER_PRESETS.items()
            },
            "stats": {
                "total_channels": len(channels),
                "active_channels": sum(1 for item in channels if item["enabled"]),
                "active_keys": sum(1 for key in keys if key["enabled"]),
                "total_keys": len(keys),
                "healthy_keys": sum(1 for key in keys if key["health_status"] == "ok"),
                "rate_limited_keys": sum(
                    1 for key in keys if key["health_status"] == "rate_limited" or key["cooldown_active"]
                ),
                "error_keys": sum(1 for key in keys if key["health_status"] == "error"),
                "discovered_models": int(health.get("models_count") or 0),
            },
            "timestamp": iso(utcnow()),
        }

    def _seal_map(mapping: dict[str, Any] | None) -> dict[str, str]:
        sealed: dict[str, str] = {}
        for key, value in (mapping or {}).items():
            text = str(value)
            if not text:
                continue
            sealed[str(key)] = secret_box.encrypt(text)
        return sealed

    def _open_map(mapping: dict[str, Any] | None) -> dict[str, str]:
        opened: dict[str, str] = {}
        for key, value in (mapping or {}).items():
            try:
                opened[str(key)] = secret_box.decrypt(str(value))
            except ValueError:
                opened[str(key)] = ""
        return opened

    def _public_mcp_server(server: dict[str, Any]) -> dict[str, Any]:
        permissions = {
            name: "read" for name in registry.roles
        }
        permissions.update(
            {role: access for role, access in (server.get("permissions") or {}).items() if role in registry.roles}
        )
        tools = server.get("tools") or []
        return {
            "id": server["id"],
            "name": server["name"],
            "transport": server["transport"],
            "command": server.get("command") or "",
            "args": list(server.get("args") or []),
            "url": server.get("url") or "",
            "env": connector_hub.mask_config(_open_map(server.get("env"))),
            "headers": connector_hub.mask_config(_open_map(server.get("headers"))),
            "env_keys": sorted((server.get("env") or {}).keys()),
            "header_keys": sorted((server.get("headers") or {}).keys()),
            "enabled": bool(server.get("enabled")),
            "health_status": server.get("health_status") or "unknown",
            "last_error": server.get("last_error"),
            "tools": tools,
            "tool_count": len(tools),
            "permissions": permissions,
            "last_tested_at": server.get("last_tested_at"),
            "created_by": server.get("created_by") or "local",
            "created_at": server.get("created_at"),
            "updated_at": server.get("updated_at"),
        }

    def _mcp_probe_config(server: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": server["name"],
            "transport": server["transport"],
            "command": server.get("command"),
            "args": list(server.get("args") or []),
            "url": server.get("url"),
            "env": _open_map(server.get("env")),
            "headers": _open_map(server.get("headers")),
        }

    def _validate_channel_fields(provider_type: str | None, rotation_strategy: str | None, base_url: str | None) -> None:
        if provider_type is not None and provider_type not in provider_hub.PROVIDER_TYPES:
            raise HTTPException(status_code=400, detail=f"provider_type must be one of {list(provider_hub.PROVIDER_TYPES)}")
        if rotation_strategy is not None and rotation_strategy not in provider_hub.ALL_ROTATION_STRATEGIES:
            raise HTTPException(status_code=400, detail=f"rotation_strategy must be one of {list(provider_hub.ROTATION_STRATEGIES)}")
        if base_url:
            if not base_url.startswith(("http://", "https://")) or len(base_url) > 400:
                raise HTTPException(status_code=400, detail="base_url must be an http(s) URL")

    def _unified_key_payload(request: Request) -> dict[str, Any]:
        row = unified_gateway.ensure_unified_key(database, secret_box)
        root = str(request.base_url).rstrip("/")
        return {
            "masked": row.get("masked_key") or "",
            "key_preview": row.get("masked_key") or "",
            "require_auth_localhost": bool(row.get("require_auth_localhost")),
            "anthropic_aliases": row.get("anthropic_aliases") or {},
            "base_url": root,
            "openai_base_url": f"{root}/v1",
            "anthropic_base_url": f"{root}/anthropic",
            "models_url": f"{root}/v1/models",
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }

    def _cli_loopback(request: Request) -> bool:
        host = request.client.host if request.client else ""
        return host in {"127.0.0.1", "::1", "localhost", "testclient"}

    def _check_unified_auth(request: Request, *, anthropic: bool = False) -> dict[str, Any]:
        row = unified_gateway.ensure_unified_key(database, secret_box)
        plain = unified_gateway.reveal_unified_key(database, secret_box)[0]
        token = ""
        if anthropic:
            token = (request.headers.get("x-api-key") or "").strip()
        if not token:
            auth = request.headers.get("authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        if not token:
            token = (request.headers.get("x-api-key") or "").strip()
        if token:
            if not plain or not hmac.compare_digest(token, plain):
                raise HTTPException(status_code=401, detail="Invalid ORX unified API key")
            return row
        if _cli_loopback(request) and not row.get("require_auth_localhost"):
            return row
        raise HTTPException(status_code=401, detail="Missing ORX unified API key")

    def _track_agent(request: Request, model: str | None) -> str:
        headers = {key.lower(): value for key, value in request.headers.items()}
        slug = provider_catalog.detect_agent_slug(headers)
        try:
            database.record_agent_connection(slug, model)
        except Exception:  # noqa: BLE001 - tracking must not fail a request
            pass
        return slug

    def _provider_entry_by_slug(slug: str) -> dict[str, Any] | None:
        payload = provider_control.overview_payload(database, secret_box)
        target = provider_control.normalize_slug(slug)
        for entry in payload["providers"]:
            if entry["slug"] == target or entry.get("provider_type") == target:
                return entry
        return None

    def _sync_router_live() -> None:
        settings = _router_settings()
        if capability_router is not None:
            transport = getattr(capability_router, "transport", None)
            if transport is not None and hasattr(transport, "base_url"):
                transport.base_url = str(settings["freellmapi_base_url"]).rstrip("/")
            if transport is not None and hasattr(transport, "models"):
                transport.models = []  # type: ignore[attr-defined]
                transport._models_loaded = False  # type: ignore[attr-defined]
        for attr in ("fleet_cache", "models_cache"):
            if hasattr(app.state, attr):
                delattr(app.state, attr)

    def _task_detail(task_id: str) -> dict[str, Any]:
        try:
            task = database.get_task(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Task not found: {task_id}") from exc
        data = task_to_dict(task)
        data["depends_on"] = database.dependencies_of(task_id)
        data["runs"] = database.list_runs(task_id)
        return data

    def _settings() -> dict[str, Any]:
        result = dict(SETTINGS_DEFAULTS)
        for key, raw in database.get_settings().items():
            if key not in result:
                continue
            try:
                result[key] = json.loads(raw)
            except (TypeError, ValueError):
                result[key] = raw
        return result

    def _roles_payload() -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "display_name": role.display_name,
                "persona": role.persona,
                "preferred_harness": role.preferred_harness,
                "preferred_tier": role.preferred_tier,
                "allowed_harnesses": role.allowed_harnesses,
                "can_message": role.can_message,
                "ladder": [
                    {
                        "tier": entry.tier,
                        "harness": entry.harness,
                        "model": entry.model,
                        "provider": entry.provider,
                    }
                    for entry in role.ladder
                ],
            }
            for name, role in registry.roles.items()
        ]

    async def _fleet_payload(refresh: bool = False) -> dict[str, Any]:
        cached = getattr(app.state, "fleet_cache", None)
        loop = asyncio.get_running_loop()
        if cached and not refresh and loop.time() - cached[0] < 15.0:
            return cached[1]
        provider_task = (
            capability_router.provider_health()
            if capability_router is not None
            else asyncio.to_thread(probe_freellmapi)
        )
        provider, tools = await asyncio.gather(provider_task, asyncio.to_thread(detect_tools))
        payload = {
            "freellmapi": provider,
            "harnesses": [asdict(tool) for tool in tools],
            "cooldowns": _cooldown_rows(database),
            "voice": select_voice_stack(),
            "timestamp": iso(utcnow()),
        }
        app.state.fleet_cache = (loop.time(), payload)
        return payload

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "service": "forgecorp"}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        summary = _board_summary(database)
        summary.update({
            "version": __version__,
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
            "orchestrator": bool(orchestrator),
            "repo": str(repo) if repo else None,
            "timestamp": iso(utcnow()),
        })
        return summary

    @app.get("/api/tasks")
    async def list_tasks(status_filter: str | None = None) -> dict[str, Any]:
        tasks = database.list_tasks(status_filter)
        return {"tasks": [task_to_dict(task) | {"depends_on": database.dependencies_of(task.id)} for task in tasks]}

    @app.post("/api/tasks", status_code=201)
    async def create_task(payload: TaskCreate) -> dict[str, Any]:
        try:
            database.get_task(payload.id)
            raise HTTPException(status_code=409, detail=f"Task already exists: {payload.id}")
        except KeyError:
            pass
        database.add_task(
            payload.id, payload.title, payload.goal,
            role=payload.role, priority=payload.priority,
            acceptance_criteria=payload.acceptance_criteria,
            branch=payload.branch,
        )
        for dependency in payload.depends_on:
            try:
                database.get_task(dependency)
            except KeyError as exc:
                raise HTTPException(status_code=400, detail=f"Unknown dependency: {dependency}") from exc
            database.add_dependency(payload.id, dependency)
        database.audit("task.created", actor="pwa", target=payload.id, detail={"role": payload.role})
        await manager.broadcast({"type": "task.created", "task_id": payload.id})
        return _task_detail(payload.id)

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        return _task_detail(task_id)

    @app.post("/api/tasks/{task_id}/{action}")
    async def control_task(task_id: str, action: str) -> dict[str, Any]:
        if action not in {"pause", "retry", "cancel"}:
            raise HTTPException(status_code=404, detail=f"Unknown task action: {action}")
        try:
            task = database.control_task(task_id, action)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Task not found: {task_id}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        database.audit(f"task.{action}d" if action == "cancel" else f"task.{action}ed", actor="human",
                       target=task_id, detail={"status": task.status})
        await manager.broadcast({"type": "task.status", "task_id": task_id, "status": task.status})
        return _task_detail(task_id)

    @app.get("/api/diffs")
    async def diffs(task_id: str | None = None) -> dict[str, Any]:
        if repo is None or not (repo / ".git").exists():
            return {"repo": str(repo) if repo else None, "status": "", "diff": "", "task_id": task_id}
        status_proc = subprocess.run(
            ["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=False
        )
        diff_proc = subprocess.run(
            ["git", "diff", "--no-color"], cwd=repo, capture_output=True, text=True, check=False
        )
        return {
            "repo": str(repo),
            "task_id": task_id,
            "status": redact_secrets(status_proc.stdout.strip()),
            "diff": redact_secrets(diff_proc.stdout),
        }

    @app.get("/api/worktrees")
    async def worktrees() -> dict[str, Any]:
        items = await asyncio.to_thread(_worktree_rows, repo)
        for item in items:
            item["task_ids"] = [
                task.id for task in database.list_tasks() if task.branch and task.branch == item.get("branch")
            ]
        return {"repo": str(repo) if repo else None, "worktrees": items}

    @app.get("/api/roles")
    async def list_roles_endpoint() -> dict[str, Any]:
        return {"roles": _roles_payload()}

    # ------------------------------------------------ roles config & settings
    @app.get("/api/roles/config")
    async def get_roles_config() -> dict[str, Any]:
        return {
            "roles": _roles_payload(),
            "options": {
                "harnesses": list(HARNESS_NAMES),
                "tiers": list(registry.tiers),
            },
            "path": str(roles_file),
        }

    @app.put("/api/roles/config")
    async def put_roles_config(payload: RolesConfigUpdate) -> dict[str, Any]:
        nonlocal registry
        if not payload.roles:
            raise HTTPException(status_code=400, detail="no role updates provided")
        data = yaml.safe_load(roles_file.read_text(encoding="utf-8")) or {}
        raw_roles = data.setdefault("roles", {})
        updated: list[str] = []
        for name, patch in payload.roles.items():
            if name not in registry.roles or name not in raw_roles:
                raise HTTPException(status_code=400, detail=f"Unknown role: {name}")
            raw = raw_roles[name]
            harness = patch.preferred_harness
            if harness is not None:
                if harness not in HARNESS_NAMES:
                    raise HTTPException(status_code=400, detail=f"Unsupported harness: {harness}")
                raw["preferred_harness"] = harness
            tier = patch.preferred_tier
            if tier is not None:
                if tier not in registry.tiers:
                    raise HTTPException(status_code=400, detail=f"Unsupported tier: {tier}")
                raw["preferred_tier"] = tier
            if patch.model is not None:
                model = patch.model.strip()
                if not model or len(model) > 200 or any(ch.isspace() for ch in model):
                    raise HTTPException(status_code=400, detail="model must be a single non-empty id")
                effective_harness = raw.get("preferred_harness", "opencode")
                effective_tier = raw.get("preferred_tier", "strong")
                if model.startswith("freellmapi/") or effective_harness == "opencode":
                    provider = "freellmapi"
                    model_id = model if model.startswith("freellmapi/") else f"freellmapi/{model}"
                elif "/" in model:
                    provider = model.split("/", 1)[0]
                    model_id = model
                else:
                    provider = effective_harness
                    model_id = model
                ladder = raw.setdefault("ladder", [])
                entry = {"tier": effective_tier, "harness": effective_harness, "model": model_id, "provider": provider}
                if ladder:
                    ladder[0].update(entry)
                else:
                    ladder.append(entry)
                allowed = raw.setdefault("allowed_harnesses", [])
                if effective_harness not in allowed:
                    allowed.append(effective_harness)
            updated.append(name)
        tmp = roles_file.with_suffix(roles_file.suffix + ".tmp")
        tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        tmp.replace(roles_file)
        registry = load_roles(roles_file)
        app.state.roles = registry
        if capability_router is not None:
            capability_router.registry = registry
        database.audit("roles.config_updated", actor="human", target="roles.yaml",
                       detail={"roles": sorted(updated)})
        return {"roles": _roles_payload(), "updated": sorted(updated)}

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return {
            "settings": _settings(),
            "workspace": str(repo) if repo else str(Path.cwd()),
            "api_base": "/api",
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
        }

    @app.put("/api/settings")
    async def put_settings(payload: SettingsUpdate) -> dict[str, Any]:
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(status_code=400, detail="no settings provided")
        if "auto_launch" in changes:
            if not isinstance(changes["auto_launch"], bool):
                raise HTTPException(status_code=400, detail="auto_launch must be a boolean")
        if "default_mode" in changes and changes["default_mode"] not in THREAD_MODES:
            raise HTTPException(status_code=400, detail=f"default_mode must be one of {sorted(THREAD_MODES)}")
        if "default_role" in changes:
            if changes["default_role"] != "all" and changes["default_role"] not in registry.roles:
                raise HTTPException(status_code=400, detail="unknown default_role")
        if "workspace_label" in changes:
            label = str(changes["workspace_label"]).strip()
            if not label or len(label) > 60:
                raise HTTPException(status_code=400, detail="workspace_label must be 1-60 characters")
            changes["workspace_label"] = label
        database.set_settings(changes)
        database.audit("settings.updated", actor="human", target="app_settings", detail={"keys": sorted(changes)})
        return {"settings": _settings(), "updated": sorted(changes)}

    # ----------------------------------------------------------------- threads
    @app.get("/api/threads")
    async def list_threads() -> dict[str, Any]:
        rows = database.list_threads()
        return {
            "threads": [
                {key: value for key, value in item.items() if key != "messages"}
                for item in rows
            ]
        }

    @app.post("/api/threads", status_code=201)
    async def create_thread(payload: ThreadCreate) -> dict[str, Any]:
        kind = payload.kind if payload.kind in THREAD_KINDS else "chat"
        mode = payload.mode if payload.mode in THREAD_MODES else "direct"
        role = payload.role if payload.role == "all" or payload.role in registry.roles else "all"
        title = (payload.title or ("Boardroom meeting" if kind == "boardroom" else "New thread")).strip()[:80]
        thread_id = f"thr-{uuid.uuid4().hex[:10]}"
        thread = database.create_thread(thread_id, title, kind=kind, mode=mode, role=role)
        database.audit("thread.created", actor="human", target=thread_id, detail={"kind": kind})
        return thread

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str) -> dict[str, Any]:
        try:
            return database.get_thread(thread_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}") from exc

    @app.patch("/api/threads/{thread_id}")
    async def patch_thread(thread_id: str, payload: ThreadPatch) -> dict[str, Any]:
        if payload.kind is not None and payload.kind not in THREAD_KINDS:
            raise HTTPException(status_code=400, detail=f"kind must be one of {sorted(THREAD_KINDS)}")
        if payload.mode is not None and payload.mode not in THREAD_MODES:
            raise HTTPException(status_code=400, detail=f"mode must be one of {sorted(THREAD_MODES)}")
        if payload.role is not None and payload.role != "all" and payload.role not in registry.roles:
            raise HTTPException(status_code=400, detail="unknown role")
        if payload.title is not None and not payload.title.strip():
            raise HTTPException(status_code=400, detail="title must not be empty")
        try:
            return database.update_thread(
                thread_id,
                title=payload.title.strip()[:80] if payload.title is not None else None,
                messages=payload.messages,
                kind=payload.kind,
                mode=payload.mode,
                role=payload.role,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}") from exc

    @app.delete("/api/threads/{thread_id}")
    async def delete_thread(thread_id: str) -> dict[str, Any]:
        deleted = database.delete_thread(thread_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        database.audit("thread.deleted", actor="human", target=thread_id)
        return {"deleted": True, "thread_id": thread_id}

    # ---------------------------------------------------- system & telemetry
    def _meminfo_mb() -> dict[str, float] | None:
        try:
            info: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if ":" in line:
                    key, _, rest = line.partition(":")
                    info[key.strip()] = int(rest.strip().split()[0])
            total = info.get("MemTotal", 0) / 1024.0
            avail = info.get("MemAvailable", info.get("MemFree", 0)) / 1024.0
            if total <= 0:
                return None
            used = max(0.0, total - avail)
            return {
                "used_mb": round(used, 1),
                "total_mb": round(total, 1),
                "percent": round(used / total * 100.0, 1),
            }
        except (OSError, ValueError):
            return None

    def _host_uptime_seconds() -> float:
        try:
            return round(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]), 1)
        except (OSError, ValueError, IndexError):
            return round(time.monotonic(), 1)

    def _rss_mb() -> float:
        try:
            for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
        except (OSError, ValueError, IndexError):
            pass
        return 0.0

    @app.get("/api/system/telemetry")
    async def system_telemetry() -> dict[str, Any]:
        tasks = database.list_tasks()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task.status] = counts.get(task.status, 0) + 1
        active = counts.get("ready", 0) + counts.get("in_progress", 0) + counts.get("pending", 0)
        runs = database.list_runs()
        tokens_in = sum(int(run.get("tokens_in") or 0) for run in runs)
        tokens_out = sum(int(run.get("tokens_out") or 0) for run in runs)
        rates: list[float] = []
        for run in runs:
            total_tokens = int(run.get("tokens_in") or 0) + int(run.get("tokens_out") or 0)
            if total_tokens <= 0 or not run.get("finished_at") or not run.get("started_at"):
                continue
            try:
                seconds = (parse_iso(run["finished_at"]) - parse_iso(run["started_at"])).total_seconds()
            except (TypeError, ValueError):
                continue
            if seconds > 0:
                rates.append(total_tokens / seconds)
        tokens_per_second = round(sum(rates) / len(rates), 1) if rates else 0.0
        fleet = await _fleet_payload()
        provider = fleet.get("freellmapi") or {}
        harnesses = fleet.get("harnesses") or []
        trees = await asyncio.to_thread(_worktree_rows, repo)
        cooldowns = [row for row in _cooldown_rows(database) if row.get("active")]
        loop = asyncio.get_running_loop()
        history = list(getattr(app.state, "telemetry_history", []))
        history.append({"t": iso(utcnow()), "active": active})
        if len(history) > 24:
            history = history[-24:]
        app.state.telemetry_history = history
        mem = await asyncio.to_thread(_meminfo_mb)
        uptime = await asyncio.to_thread(_host_uptime_seconds)
        rss = await asyncio.to_thread(_rss_mb)
        services: list[dict[str, Any]] = [{
            "name": "FreeLLMAPI",
            "online": bool(provider.get("live")),
            "detail": (
                f"{provider.get('models_count', 0)} models"
                if provider.get("live")
                else str(provider.get("hint") or provider.get("error") or "offline")
            ),
        }]
        for tool in harnesses:
            services.append({
                "name": tool.get("name", "harness"),
                "online": bool(tool.get("installed")),
                "detail": tool.get("version") or tool.get("purpose") or "",
            })
        default_channel = None
        first_role = next(iter(registry.roles.values()), None)
        if first_role is not None and first_role.ladder:
            entry = first_role.ladder[0]
            default_channel = {"harness": entry.harness, "model": entry.model, "provider": entry.provider}
        online = sum(1 for item in services if item["online"])
        return {
            "active_tasks": active,
            "tasks_total": len(tasks),
            "tasks_by_status": counts,
            "tokens_per_second": tokens_per_second,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_source": "runs" if tokens_in + tokens_out > 0 else "none",
            "activity": history,
            "uptime_seconds": uptime,
            "ram": mem,
            "rss_mb": rss,
            "worktrees": len(trees),
            "models_count": int(provider.get("models_count") or 0) if provider.get("live") else 0,
            "cooldowns_active": len(cooldowns),
            "services_online": online,
            "services_total": len(services),
            "services": services,
            "default_channel": default_channel,
            "voice_mode": (fleet.get("voice") or {}).get("mode"),
            "profile": os.environ.get("FORGECORP_PROFILE", "minimal-vps"),
            "workspace": str(repo) if repo else str(Path.cwd()),
            "timestamp": iso(utcnow()),
        }

    @app.get("/api/models")
    async def list_models(refresh: bool = False) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        cached = getattr(app.state, "models_cache", None)
        if cached and not refresh and loop.time() - cached[0] < 60.0:
            return cached[1]
        fleet = await _fleet_payload(refresh=refresh)
        tools = {tool.get("name"): tool for tool in fleet.get("harnesses") or []}
        free_models: list[str] = []
        source = "config"
        if capability_router is not None:
            try:
                free_models = await capability_router.available_models(refresh=refresh)
            except Exception:  # noqa: BLE001 - keep configured channels available
                free_models = []
            if free_models:
                source = "freellmapi"
        channels: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        priority = {name: index for index, name in enumerate(("auto:coding-tested", "auto:coding-fast", "claude-sonnet-4-5"))}
        for model_name in sorted(free_models, key=lambda name: (priority.get(name, 99), name)):
            full = f"freellmapi/{model_name}"
            seen.add(("opencode", full))
            channels.append({
                "harness": "opencode",
                "model": full,
                "provider": "freellmapi",
                "label": model_name,
                "live": True,
            })
        for role in registry.roles.values():
            for entry in role.ladder:
                key = (entry.harness, entry.model)
                if key in seen:
                    continue
                seen.add(key)
                channels.append({
                    "harness": entry.harness,
                    "model": entry.model,
                    "provider": entry.provider,
                    "label": entry.model.split("/")[-1],
                    "live": entry.provider == "freellmapi" and bool(free_models),
                    "tier": entry.tier,
                })
        harnesses = [
            {
                "name": name,
                "installed": bool((tools.get(name) or {}).get("installed")),
                "version": (tools.get(name) or {}).get("version"),
                "path": (tools.get(name) or {}).get("path"),
            }
            for name in (*HARNESS_NAMES, "claude")
        ]
        # de-duplicate harness list while keeping order
        unique_harnesses: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for item in harnesses:
            if item["name"] in used_names:
                continue
            used_names.add(item["name"])
            unique_harnesses.append(item)
        payload = {
            "channels": channels,
            "models": [item["model"] for item in channels],
            "source": source,
            "models_count": len(free_models),
            "harnesses": unique_harnesses,
            "default_channel": channels[0] if channels else None,
            "timestamp": iso(utcnow()),
        }
        app.state.models_cache = (loop.time(), payload)
        return payload

    @app.get("/api/mcp")
    async def mcp_info() -> dict[str, Any]:
        mcp = InternalMCP(database)
        return {
            "endpoints": {"streamable_http": "/mcp", "sse": "/sse", "messages": "/messages"},
            "protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
            "server": mcp.server_info,
            "auth_required": bool(os.environ.get("FORGECORP_MCP_TOKEN")),
            "tools": [
                {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "fields": sorted((tool.get("inputSchema") or {}).get("properties", {}).keys()),
                }
                for tool in mcp.list_tools()
            ],
            "skills": BUILT_IN_SKILLS,
        }

    # ------------------------------------------------------ fleet & memory API
    @app.get("/api/cooldowns")
    async def cooldowns() -> dict[str, Any]:
        return {"cooldowns": _cooldown_rows(database)}

    @app.get("/api/audit")
    async def audit(limit: int = 70) -> dict[str, Any]:
        entries = database.list_audit(limit=max(1, min(limit, 250)))
        for entry in entries:
            entry["detail"] = redact_secrets(str(entry.get("detail") or ""))[:600]
        return {"entries": entries}

    @app.delete("/api/playbooks/roles/{role}/rules/{rule_id}")
    async def prune_playbook_rule(role: str, rule_id: int) -> dict[str, Any]:
        if role not in registry.roles:
            raise HTTPException(status_code=404, detail=f"Unknown role: {role}")
        ace = ACEMemory(database)
        removed = ace.deactivate_rule(rule_id, role=role)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Rule not found for role {role}: {rule_id}")
        return {"pruned": True, "role": role, "rule_id": rule_id}

    @app.get("/api/playbooks")
    async def playbooks() -> dict[str, Any]:
        ace = ACEMemory(database)
        items: list[dict[str, Any]] = []
        for name, role in registry.roles.items():
            rules = ace.list_rules(name, active_only=False)
            items.append({
                "name": name,
                "display_name": role.display_name,
                "persona": role.persona,
                "rules": [
                    {
                        "id": rule.id,
                        "rule": rule.rule,
                        "tag": rule.tag,
                        "score": rule.score,
                        "active": rule.active,
                    }
                    for rule in rules
                ],
                "helpful": sum(1 for rule in rules if rule.tag == "helpful" and rule.active),
                "harmful": sum(1 for rule in rules if rule.tag == "harmful"),
            })
        return {"roles": items}

    @app.get("/api/voice/stack")
    async def voice_stack() -> dict[str, Any]:
        stack = select_voice_stack()
        tts = build_tts_from_env()
        return {
            "stack": stack,
            "gemini_live": bool(os.environ.get("GEMINI_LIVE_API_KEY")),
            "groq_asr": bool(os.environ.get("GROQ_API_KEY")),
            "tts_engine": tts.engine,
            "personas": [
                {"name": name, "display_name": role.display_name, "persona": role.persona}
                for name, role in registry.roles.items()
            ],
        }

    # --------------------------------------------------- boardroom control plane
    BOARDROOM_SETTINGS_KEY = "boardroom_settings"
    BOARDROOM_BRIDGE_KEY = "boardroom_external_bridge"
    BOARDROOM_SETTINGS_DEFAULTS: dict[str, Any] = {
        "floor_coordinator_provider": "",
        "floor_coordinator_model": "",
        "floor_timeout_seconds": 8.0,
        "stt_language": "en-US",
        "tts_enabled": True,
        "captions_enabled": True,
    }

    def _boardroom_settings() -> dict[str, Any]:
        raw = database.get_settings().get(BOARDROOM_SETTINGS_KEY)
        stored: dict[str, Any] = {}
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    stored = parsed
            except json.JSONDecodeError:
                stored = {}
        merged = dict(BOARDROOM_SETTINGS_DEFAULTS)
        merged.update({k: v for k, v in stored.items() if k in BOARDROOM_SETTINGS_DEFAULTS})
        return merged

    def _boardroom_participants_payload() -> dict[str, Any]:
        active_room = getattr(app.state, "active_boardroom_room", None)
        states = getattr(active_room, "participant_states", {}) if active_room is not None else {}
        muted = getattr(active_room, "muted_roles", set()) if active_room is not None else set()
        last_route = getattr(active_room, "last_route", {}) if active_room is not None else {}
        decisions = list(getattr(active_room, "decisions", [])) if active_room is not None else []
        participants: list[dict[str, Any]] = [
            {
                "id": "founder",
                "name": "You",
                "display_name": "You",
                "handle": "@founder",
                "role": "Founder · Host",
                "is_human": True,
                "status": "idle",
                "provider_slug": "",
                "provider_name": "",
                "model_id": "",
                "latency_ms": 0,
                "routed_via": "",
                "muted": False,
            }
        ]
        emp_rows = database.list_employees()
        if emp_rows:
            core_order = list(registry.roles.keys())

            def _emp_sort_key(item: dict[str, Any]) -> tuple[int, str]:
                s = item["slug"]
                if s in core_order:
                    return (core_order.index(s), s)
                return (len(core_order) + 1, item.get("created_at") or s)

            for emp in sorted(emp_rows, key=_emp_sort_key):
                if emp.get("status") in {"paused", "budget_capped"}:
                    continue
                role_name = emp["slug"]
                runtime: dict[str, Any] = {
                    "provider_slug": emp.get("provider_slug") or "freellmapi",
                    "provider_name": (provider_catalog.catalog_entry(emp.get("provider_slug") or "freellmapi") or {}).get("name") or "ORX Gateway",
                    "model_id": emp.get("model_id") or "auto:coding-tested",
                    "latency_ms": 0,
                }
                if capability_router is not None and hasattr(capability_router, "resolve_role_runtime") and role_name in registry.roles:
                    try:
                        live_rt = capability_router.resolve_role_runtime(role_name)
                        if not emp.get("provider_slug") or emp.get("provider_slug") == "freellmapi":
                            runtime = live_rt
                        else:
                            runtime["latency_ms"] = int(live_rt.get("latency_ms") or 0)
                    except Exception:  # noqa: BLE001
                        pass
                role_status = states.get(role_name, "idle")
                if emp.get("status") == "working" and role_status == "idle":
                    role_status = "thinking"
                if role_name in muted:
                    role_status = "muted"
                disp = emp["name"] if emp["name"].startswith("@") else f"@{emp['name']}"
                participants.append({
                    "id": role_name,
                    "employee_id": emp["id"],
                    "name": role_name,
                    "display_name": disp,
                    "handle": f"@{role_name}",
                    "role": emp["title"],
                    "is_human": False,
                    "status": role_status,
                    "provider_slug": runtime.get("provider_slug") or "freellmapi",
                    "provider_name": runtime.get("provider_name") or "ORX Gateway",
                    "model_id": runtime.get("model_id") or emp.get("model_id") or "",
                    "latency_ms": int(runtime.get("latency_ms") or 0),
                    "routed_via": str(last_route.get("routed_via") or "") if role_name in (last_route.get("speakers") or []) else "",
                    "muted": role_name in muted,
                })
        else:
            for role_name, cfg in registry.roles.items():
                runtime = {
                    "provider_slug": "freellmapi",
                    "provider_name": "ORX Gateway",
                    "model_id": cfg.ladder[0].model if cfg.ladder else "auto:coding-tested",
                    "latency_ms": 0,
                }
                if capability_router is not None and hasattr(capability_router, "resolve_role_runtime"):
                    try:
                        runtime = capability_router.resolve_role_runtime(role_name)
                    except Exception:  # noqa: BLE001
                        pass
                role_status = states.get(role_name, "idle")
                if role_name in muted:
                    role_status = "muted"
                participants.append({
                    "id": role_name,
                    "name": role_name,
                    "display_name": cfg.display_name,
                    "handle": f"@{role_name}",
                    "role": cfg.persona,
                    "is_human": False,
                    "status": role_status,
                    "provider_slug": runtime.get("provider_slug") or "freellmapi",
                    "provider_name": runtime.get("provider_name") or "ORX Gateway",
                    "model_id": runtime.get("model_id") or "",
                    "latency_ms": int(runtime.get("latency_ms") or 0),
                    "routed_via": str(last_route.get("routed_via") or "") if role_name in (last_route.get("speakers") or []) else "",
                    "muted": role_name in muted,
                })
        coord_runtime: dict[str, Any] = {"provider_slug": "freellmapi", "provider_name": "ORX Gateway", "model_id": "", "latency_ms": 0}
        if capability_router is not None and hasattr(capability_router, "resolve_role_runtime"):
            try:
                coord_runtime = capability_router.resolve_role_runtime("floor_coordinator")
            except Exception:  # noqa: BLE001
                pass
        return {
            "participants": participants,
            "coordinator": {
                **coord_runtime,
                "routed_via": str(last_route.get("routed_via") or ""),
                "dispatch_ms": int(last_route.get("dispatch_ms") or 0),
                "timeout_seconds": _boardroom_settings().get("floor_timeout_seconds", 8.0),
            },
            "decisions": decisions,
            "updated_at": iso(utcnow()),
        }

    def _boardroom_bridge_state() -> dict[str, Any]:
        raw = database.get_settings().get(BOARDROOM_BRIDGE_KEY)
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        return {
            "provider": None,
            "url": "",
            "status": "disconnected",
            "title": "ORX Executive Boardroom",
            "updated_at": None,
        }

    def _validate_bridge_url(raw_url: str, requested_provider: str | None = None) -> tuple[str, str]:
        cleaned = str(raw_url or "").strip()
        if not cleaned:
            raise ValueError("Meeting URL is required when linking Google Meet or Zoom.")
        if not cleaned.startswith(("https://", "http://")):
            cleaned = f"https://{cleaned}"
        meet_match = re.match(r"^https?://meet\.google\.com/[^\s]+$", cleaned, flags=re.IGNORECASE)
        zoom_match = re.match(r"^https?://(?:[a-z0-9-]+\.)?zoom\.us/[^\s]+$", cleaned, flags=re.IGNORECASE)
        if meet_match:
            return "google-meet", cleaned
        if zoom_match:
            return "zoom", cleaned
        if requested_provider in {"google-meet", "zoom"}:
            raise ValueError(
                "Please enter a valid Google Meet (https://meet.google.com/...) or Zoom (https://zoom.us/j/...) URL."
            )
        raise ValueError("Only Google Meet (meet.google.com) and Zoom (zoom.us) URLs are supported.")

    def _build_bridge_exports(
        bridge: dict[str, Any],
        messages: list[dict[str, Any]],
        decisions: list[dict[str, Any]],
    ) -> tuple[str, str]:
        title = str(bridge.get("title") or "ORX Executive Boardroom")
        url = str(bridge.get("url") or "")
        provider_label = "Google Meet" if bridge.get("provider") == "google-meet" else ("Zoom" if bridge.get("provider") == "zoom" else "External Call")
        roster = ", ".join(f"@{name}" for name in registry.roles)
        agenda_lines = [
            f"# {title} — Pre-Meeting Agenda",
            f"- Bridge: {provider_label}" + (f" ({url})" if url else ""),
            f"- Participants: @founder, {roster}",
            "- Agenda:",
            "  1. Status check & blockers (5 min)",
            "  2. Architecture & scope decisions (10 min)",
            "  3. Action owners & sprint compile (5 min)",
        ]
        # Build bilingual minutes from supplied messages/decisions or active room history.
        active_room = getattr(app.state, "active_boardroom_room", None)
        eff_messages = list(messages or [])
        if not eff_messages and active_room is not None:
            eff_messages = [
                {"speaker": item.get("role", "human"), "text": item.get("text", "")}
                for item in active_room.history
            ]
        eff_decisions = list(decisions or [])
        if not eff_decisions and active_room is not None:
            eff_decisions = list(getattr(active_room, "decisions", []))
        if not eff_decisions:
            for msg in eff_messages:
                txt = str(msg.get("text") or "")
                speaker = str(msg.get("persona") or msg.get("speaker") or msg.get("role") or "cto")
                eff_decisions.extend(extract_decisions(txt, owner=speaker, limit=2))
        minutes_lines = [
            f"# {title} — Meeting Minutes & Decisions",
            f"- Date: {utcnow().strftime('%Y-%m-%d %H:%M UTC')}",
            f"- Bridge: {provider_label}" + (f" ({url})" if url else ""),
            "",
            "## Decisions",
        ]
        if eff_decisions:
            for dec in eff_decisions[:12]:
                owner = str(dec.get("owner") or "cto").lstrip("@")
                minutes_lines.append(f"- [x] **{dec.get('title', 'Decision')}** (@{owner}) — {dec.get('rationale', '')}")
        else:
            minutes_lines.append("- No explicit decisions recorded yet.")
        minutes_lines.extend(["", "## Key Transcript"])
        if eff_messages:
            for msg in eff_messages[-16:]:
                speaker = str(msg.get("persona") or msg.get("speaker") or msg.get("role") or "human").lstrip("@")
                text = " ".join(str(msg.get("text") or "").split())
                if text:
                    minutes_lines.append(f"- **@{speaker}**: {text[:240]}")
        else:
            minutes_lines.append("- No transcript recorded yet.")
        return "\n".join(agenda_lines), "\n".join(minutes_lines)

    @app.get("/api/boardroom/participants")
    async def boardroom_participants() -> dict[str, Any]:
        return _boardroom_participants_payload()

    @app.get("/api/boardroom/settings")
    async def get_boardroom_settings() -> dict[str, Any]:
        return {"settings": _boardroom_settings()}

    @app.patch("/api/boardroom/settings")
    async def patch_boardroom_settings(payload: BoardroomSettingsPatch) -> dict[str, Any]:
        current = _boardroom_settings()
        data = payload.model_dump(exclude_none=True)
        if "floor_timeout_seconds" in data:
            try:
                data["floor_timeout_seconds"] = max(1.0, min(float(data["floor_timeout_seconds"]), 20.0))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Invalid floor_timeout_seconds") from exc
        if "stt_language" in data:
            lang = str(data["stt_language"]).strip()
            if lang not in {"en-US", "ar-EG", "ar-SA", "en-GB"}:
                data["stt_language"] = "en-US"
        current.update(data)
        database.set_settings({BOARDROOM_SETTINGS_KEY: current})
        return {"settings": current}

    @app.post("/api/boardroom/compile-sprint")
    async def compile_boardroom_sprint(
        payload: BoardroomCompileRequest,
        background_tasks: BackgroundTasks,
    ) -> dict[str, Any]:
        lines: list[str] = []
        if payload.transcript and payload.transcript.strip():
            lines.append(payload.transcript.strip())
        elif payload.messages:
            for item in payload.messages:
                if item.get("pending") or item.get("card"):
                    continue
                speaker = str(item.get("persona") or item.get("role") or "human")
                text = " ".join(str(item.get("text") or "").split())
                if text:
                    lines.append(f"{speaker}: {text}")
        else:
            active_room = getattr(app.state, "active_boardroom_room", None)
            if active_room is not None:
                for item in active_room.history:
                    text = " ".join(str(item.get("text") or "").split())
                    if text:
                        lines.append(f"{item.get('role', 'human')}: {text}")
        collected_decisions = list(payload.decisions or [])
        if collected_decisions:
            for dec in collected_decisions:
                owner = str(dec.get("owner") or "cto").lstrip("@")
                title_txt = str(dec.get("title") or "").strip()
                if title_txt:
                    lines.append(f"Decision (@{owner}): {title_txt}")
        transcript_text = "\n".join(lines).strip()
        if not transcript_text:
            raise HTTPException(status_code=400, detail="No transcript or decisions to compile.")
        if not collected_decisions:
            collected_decisions = extract_decisions(transcript_text, owner="cto", limit=8)
        try:
            card = await submit_meeting_async(
                database,
                transcript_text,
                title=payload.title,
                roles=registry,
                router=capability_router,
                use_llm=payload.use_llm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        auto_launch = payload.auto_launch if payload.auto_launch is not None else bool(_settings().get("auto_launch"))
        auto_launched = False
        launched = False
        created_tasks: list[str] = []
        if auto_launch and card.get("status") == "pending":
            result = approve_meeting(database, card["card_id"], approver="auto-launch")
            created_tasks = list(result.get("created_tasks") or [])
            auto_launched = True
            if created_tasks and orchestrator is not None:
                background_tasks.add_task(orchestrator.run_ready_tasks)
                launched = True
            refreshed = database.get_approval_card(card["card_id"])
            if refreshed is not None:
                card = refreshed
            await manager.broadcast({"type": "meeting.approved", "card_id": card["card_id"], "tasks": created_tasks})
        await manager.broadcast({"type": "approval_card", "card_id": card["card_id"], "card": card})
        return {
            "card": card,
            "decisions": collected_decisions,
            "auto_launched": auto_launched,
            "launched": launched,
            "tasks": created_tasks,
            "language": detect_language_code(transcript_text),
        }

    @app.get("/api/boardroom/external-bridge")
    async def get_external_bridge() -> dict[str, Any]:
        bridge = _boardroom_bridge_state()
        agenda, minutes = _build_bridge_exports(bridge, [], [])
        return {
            "bridge": bridge,
            "pre_meeting_agenda": agenda,
            "post_meeting_minutes": minutes,
        }

    @app.post("/api/boardroom/external-bridge")
    async def save_external_bridge(payload: ExternalBridgeRequest) -> dict[str, Any]:
        current = _boardroom_bridge_state()
        if payload.status == "disconnected" or (payload.url is not None and not payload.url.strip() and not current.get("url")):
            bridge = {
                "provider": None,
                "url": "",
                "status": "disconnected",
                "title": (payload.title or current.get("title") or "ORX Executive Boardroom").strip()[:120],
                "updated_at": iso(utcnow()),
            }
        elif payload.url is not None and payload.url.strip():
            try:
                provider, normalized_url = _validate_bridge_url(payload.url, payload.provider)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            next_status = payload.status if payload.status in {"linked", "companion_active", "disconnected"} else "linked"
            bridge = {
                "provider": provider,
                "url": normalized_url,
                "status": next_status,
                "title": (payload.title or current.get("title") or "ORX Executive Boardroom").strip()[:120],
                "updated_at": iso(utcnow()),
            }
        else:
            bridge = dict(current)
            if payload.status in {"linked", "companion_active", "disconnected"}:
                bridge["status"] = payload.status
            if payload.title:
                bridge["title"] = payload.title.strip()[:120]
            bridge["updated_at"] = iso(utcnow())
        database.set_settings({BOARDROOM_BRIDGE_KEY: bridge})
        agenda, minutes = _build_bridge_exports(bridge, payload.messages, payload.decisions)
        return {
            "bridge": bridge,
            "pre_meeting_agenda": agenda,
            "post_meeting_minutes": minutes,
        }

    @app.get("/api/boardroom/external-bridge/audio-setup")
    async def external_bridge_audio_setup() -> dict[str, Any]:
        sys_name = platform.system().lower()
        detected = "linux" if "linux" in sys_name else ("macos" if "darwin" in sys_name else "windows")
        return {
            "detected_os": detected,
            "platforms": {
                "linux": {
                    "label": "Linux (PipeWire / PulseAudio)",
                    "summary": "Create a virtual sink & remap source so Google Meet / Zoom hears ORX voice cleanly.",
                    "commands": [
                        "pactl load-module module-null-sink sink_name=orx_virtual_sink sink_properties=device.description=ORX_Virtual_Sink",
                        "pactl load-module module-remap-source master=orx_virtual_sink.monitor source_name=orx_virtual_mic source_properties=device.description=ORX_Virtual_Mic",
                        "# In Meet / Zoom Settings -> Audio -> Microphone, select 'ORX_Virtual_Mic'",
                    ],
                    "teardown": "pactl unload-module module-remap-source && pactl unload-module module-null-sink",
                },
                "macos": {
                    "label": "macOS (BlackHole 2ch)",
                    "summary": "Route ORX audio output to BlackHole 2ch and pick BlackHole 2ch as your Meet/Zoom mic.",
                    "commands": [
                        "brew install blackhole-2ch",
                        "# Open Audio MIDI Setup -> Create Multi-Output Device (Speakers + BlackHole 2ch)",
                        "# In Meet / Zoom Settings -> Audio -> Microphone, select 'BlackHole 2ch'",
                    ],
                    "teardown": "brew uninstall blackhole-2ch",
                },
                "windows": {
                    "label": "Windows (VB-Cable)",
                    "summary": "Send browser audio to CABLE Input and select CABLE Output as your Meet/Zoom microphone.",
                    "commands": [
                        "winget install VB-Audio.Cable",
                        "# Windows Sound Settings -> App volume -> Browser Output: 'CABLE Input (VB-Audio Virtual Cable)'",
                        "# In Meet / Zoom Settings -> Audio -> Microphone, select 'CABLE Output'",
                    ],
                    "teardown": "winget uninstall VB-Audio.Cable",
                },
            },
        }

    # ---------------------------------------------------- AI Employees Hub (v6)
    _VALID_TOOL_PERMS = {"allow", "ask", "prohibit"}
    _VALID_EMP_STATUSES = {"active", "working", "idle", "paused", "budget_capped"}
    _VALID_CADENCES = {"on_demand", "15m", "hourly", "daily"}

    def _validate_tool_perms(perms: dict[str, str] | None) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for key, value in (perms or {}).items():
            k = str(key).strip()
            v = str(value).strip().lower()
            if not k:
                continue
            if v not in _VALID_TOOL_PERMS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid tool permission '{value}' for '{k}'. Must be one of: allow, ask, prohibit.",
                )
            cleaned[k] = v
        return cleaned

    def _normalize_emp_slug(raw: str) -> str:
        slug = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").strip().lstrip("@").lower()).strip("-_")
        if not slug:
            raise HTTPException(status_code=400, detail="Employee @handle slug is required.")
        return slug[:40]

    def _enrich_employee(
        emp: dict[str, Any],
        *,
        company_budget: dict[str, Any] | None = None,
        company_spend: tuple[float, int] | None = None,
    ) -> dict[str, Any]:
        budget_state = evaluate_employee_budget(
            database, emp, company_budget=company_budget, company_spend=company_spend
        )
        prov_slug = emp.get("provider_slug") or "freellmapi"
        prov_info = provider_catalog.catalog_entry(prov_slug)
        active_task = None
        if emp.get("active_task_id"):
            try:
                active_task = task_to_dict(database.get_task(emp["active_task_id"]))
            except KeyError:
                active_task = None
        return {
            **emp,
            "provider_name": (prov_info or {}).get("name") or prov_slug,
            "utilization_pct": budget_state["utilization_pct"],
            "usd_pct": budget_state["usd_pct"],
            "token_pct": budget_state["token_pct"],
            "hard_stopped": budget_state["hard_stopped"],
            "hard_stop_scope": budget_state["hard_stop_scope"],
            "active_task": active_task,
        }

    def _company_budget_payload() -> dict[str, Any]:
        comp = database.get_company_budget()
        spent_usd, used_tok = database.sum_company_spend_mtd()
        cap_usd = float(comp.get("monthly_cap_usd") or 0.0)
        cap_tok = int(comp.get("monthly_token_cap") or 0)
        usd_pct = (spent_usd / cap_usd * 100.0) if cap_usd > 0 else 0.0
        tok_pct = (used_tok / cap_tok * 100.0) if cap_tok > 0 else 0.0
        util_pct = round(max(usd_pct, tok_pct), 2)
        if util_pct >= 100.0:
            alert = "100"
        elif util_pct >= 90.0:
            alert = "90"
        elif util_pct >= 75.0:
            alert = "75"
        elif util_pct >= 50.0:
            alert = "50"
        else:
            alert = "ok"
        return {
            **comp,
            "spent_usd_mtd": round(spent_usd, 6),
            "tokens_used_mtd": used_tok,
            "utilization_pct": util_pct,
            "usd_pct": round(usd_pct, 2),
            "token_pct": round(tok_pct, 2),
            "alert_level": alert,
        }

    def _installed_skill_names() -> list[str]:
        names: list[str] = []
        try:
            for item in skills_store.list_skills(skills_root, skills_lock_path):
                name = str(item.get("name") or item.get("id") or "").strip()
                if name and name not in names:
                    names.append(name)
        except Exception:  # noqa: BLE001
            pass
        for builtin in BUILT_IN_SKILLS:
            if builtin["name"] not in names:
                names.append(builtin["name"])
        return names

    def _connected_app_scopes() -> list[dict[str, str]]:
        scopes: list[dict[str, str]] = [
            {"slug": "builtin:filesystem", "name": "Workspace Files", "kind": "builtin"},
            {"slug": "builtin:shell", "name": "Shell & Verification", "kind": "builtin"},
            {"slug": "builtin:git", "name": "Git & Worktrees", "kind": "builtin"},
            {"slug": "builtin:web", "name": "Web & Search", "kind": "builtin"},
        ]
        try:
            for conn in database.list_connections():
                if conn.get("enabled"):
                    scopes.append({
                        "slug": conn["slug"],
                        "name": conn.get("name") or conn["slug"],
                        "kind": conn.get("kind") or "mcp_stdio",
                    })
        except Exception:  # noqa: BLE001
            pass
        return scopes

    @app.get("/api/employees")
    async def list_employees_api() -> dict[str, Any]:
        seed_default_employees(database)
        comp = database.get_company_budget()
        comp_spend = database.sum_company_spend_mtd()
        raw_rows = database.list_employees()
        employees = [_enrich_employee(row, company_budget=comp, company_spend=comp_spend) for row in raw_rows]
        edges = [
            {"source": emp["reports_to_id"] or "founder", "target": emp["id"]}
            for emp in employees
        ]
        dept_counts: dict[str, int] = {dept: 0 for dept in EMPLOYEE_DEPARTMENTS}
        for emp in employees:
            dept_counts[emp["department"]] = dept_counts.get(emp["department"], 0) + 1
        summary = {
            "total": len(employees),
            "active": sum(1 for e in employees if e["status"] == "active"),
            "working": sum(1 for e in employees if e["status"] == "working"),
            "idle": sum(1 for e in employees if e["status"] == "idle"),
            "paused": sum(1 for e in employees if e["status"] == "paused"),
            "budget_capped": sum(1 for e in employees if e["status"] == "budget_capped"),
        }
        return {
            "employees": employees,
            "edges": edges,
            "company_budget": _company_budget_payload(),
            "summary": summary,
            "departments": list(EMPLOYEE_DEPARTMENTS),
            "department_counts": dept_counts,
            "installed_skills": _installed_skill_names(),
            "connected_apps": _connected_app_scopes(),
        }

    @app.get("/api/employees/role-packs")
    async def list_employee_role_packs() -> dict[str, Any]:
        return {
            "packs": EMPLOYEE_ROLE_PACKS,
            "departments": list(EMPLOYEE_DEPARTMENTS),
        }

    @app.patch("/api/employees/company-budget")
    async def patch_company_budget(payload: CompanyBudgetPatchRequest) -> dict[str, Any]:
        updated = database.update_company_budget(
            monthly_cap_usd=payload.monthly_cap_usd,
            monthly_token_cap=payload.monthly_token_cap,
            hard_stop_enabled=payload.hard_stop_enabled,
        )
        comp_spend = database.sum_company_spend_mtd()
        for emp in database.list_employees():
            state = evaluate_employee_budget(database, emp, company_budget=updated, company_spend=comp_spend)
            patch: dict[str, Any] = {}
            if state["alert_level"] != emp["budget_alert_level"]:
                patch["budget_alert_level"] = state["alert_level"]
            if emp["status"] == "budget_capped" and not state["hard_stopped"] and state["utilization_pct"] < 100.0:
                patch["status"] = "active"
            if patch:
                database.update_employee(emp["id"], **patch)
        database.audit("company.budget_updated", actor="human", target="company_budget", detail=updated)
        return {"company_budget": _company_budget_payload()}

    @app.post("/api/employees", status_code=201)
    async def create_employee_api(payload: EmployeeCreateRequest) -> dict[str, Any]:
        pack = get_role_pack(payload.pack_id) if payload.pack_id else None
        if payload.pack_id and pack is None:
            raise HTTPException(status_code=404, detail=f"Role pack not found: {payload.pack_id}")

        raw_slug = payload.slug or (pack["slug"] if pack else payload.name or "")
        slug = _normalize_emp_slug(raw_slug)
        if database.get_employee_by_slug(slug) is not None:
            raise HTTPException(status_code=409, detail=f"Employee handle @{slug} already exists.")

        name = (payload.name or (pack["name"] if pack else slug.title())).strip()
        title = (payload.title or (pack["title"] if pack else name)).strip()
        department = (payload.department or (pack["department"] if pack else "Engineering")).strip()
        if department not in EMPLOYEE_DEPARTMENTS:
            raise HTTPException(status_code=400, detail=f"Invalid department: {department}")
        cadence = (payload.heartbeat_cadence or (pack["heartbeat_cadence"] if pack else "on_demand")).strip()
        if cadence not in _VALID_CADENCES:
            raise HTTPException(status_code=400, detail=f"Invalid heartbeat cadence: {cadence}")
        status = (payload.status or "active").strip()
        if status not in _VALID_EMP_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

        perms = _validate_tool_perms(payload.tool_permissions)
        reports_to = payload.reports_to_id
        if reports_to is None and pack is not None and slug != "cto":
            cto_emp = database.get_employee_by_slug("cto")
            reports_to = cto_emp["id"] if cto_emp is not None else None

        employee_id = f"emp-{slug}-{uuid.uuid4().hex[:6]}"
        try:
            created = database.create_employee(
                employee_id=employee_id,
                slug=slug,
                name=name,
                title=title,
                department=department,
                reports_to_id=reports_to or None,
                status=status,
                provider_slug=(payload.provider_slug or (pack["provider_slug"] if pack else "freellmapi")).strip(),
                model_id=(payload.model_id or (pack["model_id"] if pack else "auto:coding-tested")).strip(),
                soul_md=payload.soul_md if payload.soul_md is not None else (pack["soul_md"] if pack else ""),
                heartbeat_md=payload.heartbeat_md if payload.heartbeat_md is not None else (pack["heartbeat_md"] if pack else ""),
                heartbeat_cadence=cadence,
                monthly_budget_usd=payload.monthly_budget_usd if payload.monthly_budget_usd is not None else (pack["monthly_budget_usd"] if pack else 0.0),
                monthly_token_cap=payload.monthly_token_cap if payload.monthly_token_cap is not None else (pack["monthly_token_cap"] if pack else 0),
                assigned_skills=list(payload.assigned_skills or []),
                tool_permissions=perms,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        database.audit("employee.hired", actor="human", target=created["id"], detail={"slug": created["slug"], "pack_id": payload.pack_id})
        await manager.broadcast({"type": "employees.updated", "employee_id": created["id"]})
        return {"employee": _enrich_employee(created)}

    @app.get("/api/employees/{employee_id}")
    async def get_employee_api(employee_id: str) -> dict[str, Any]:
        emp = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if emp is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        enriched = _enrich_employee(emp)
        return {
            "employee": enriched,
            "spend_events": database.list_employee_spend_events(emp["id"], limit=40),
            "active_task": enriched.get("active_task"),
        }

    @app.patch("/api/employees/{employee_id}")
    async def patch_employee_api(employee_id: str, payload: EmployeePatchRequest) -> dict[str, Any]:
        existing = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        fields = payload.model_dump(exclude_unset=True)
        if "slug" in fields and fields["slug"] is not None:
            norm = _normalize_emp_slug(fields["slug"])
            collision = database.get_employee_by_slug(norm)
            if collision is not None and collision["id"] != existing["id"]:
                raise HTTPException(status_code=409, detail=f"Employee handle @{norm} already exists.")
            fields["slug"] = norm
        if "department" in fields and fields["department"] is not None:
            if fields["department"] not in EMPLOYEE_DEPARTMENTS:
                raise HTTPException(status_code=400, detail=f"Invalid department: {fields['department']}")
        if "heartbeat_cadence" in fields and fields["heartbeat_cadence"] is not None:
            if fields["heartbeat_cadence"] not in _VALID_CADENCES:
                raise HTTPException(status_code=400, detail=f"Invalid heartbeat cadence: {fields['heartbeat_cadence']}")
        if "status" in fields and fields["status"] is not None:
            if fields["status"] not in _VALID_EMP_STATUSES:
                raise HTTPException(status_code=400, detail=f"Invalid status: {fields['status']}")
        if "tool_permissions" in fields and fields["tool_permissions"] is not None:
            fields["tool_permissions"] = _validate_tool_perms(fields["tool_permissions"])
        try:
            updated = database.update_employee(existing["id"], **fields)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        assert updated is not None
        # Recompute guardrail alert level and auto-resume if cap was raised below 100%.
        budget_state = evaluate_employee_budget(database, updated)
        reconcile: dict[str, Any] = {}
        if budget_state["alert_level"] != updated["budget_alert_level"]:
            reconcile["budget_alert_level"] = budget_state["alert_level"]
        if (
            updated["status"] == "budget_capped"
            and "status" not in fields
            and budget_state["utilization_pct"] < 100.0
            and not budget_state["hard_stopped"]
        ):
            reconcile["status"] = "active"
        if reconcile:
            updated = database.update_employee(updated["id"], **reconcile) or updated
        database.audit("employee.updated", actor="human", target=updated["id"], detail={"fields": sorted(fields.keys())})
        await manager.broadcast({"type": "employees.updated", "employee_id": updated["id"]})
        return {"employee": _enrich_employee(updated)}

    @app.delete("/api/employees/{employee_id}")
    async def delete_employee_api(employee_id: str) -> dict[str, Any]:
        existing = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        deleted = database.delete_employee(existing["id"])
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        database.audit("employee.archived", actor="human", target=existing["id"], detail={"slug": existing["slug"]})
        await manager.broadcast({"type": "employees.updated", "employee_id": existing["id"]})
        return {"deleted": True, "id": existing["id"], "slug": existing["slug"]}

    @app.post("/api/employees/{employee_id}/checkout-task")
    async def checkout_employee_task_api(employee_id: str, payload: EmployeeCheckoutRequest) -> dict[str, Any]:
        emp = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if emp is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        ok, reason, task_dict = database.checkout_task_for_employee(
            emp["id"], payload.task_id, lease_seconds=payload.lease_seconds
        )
        if not ok:
            if reason == "not_found":
                raise HTTPException(status_code=404, detail=f"Task not found: {payload.task_id}")
            if reason == "employee_inactive":
                raise HTTPException(
                    status_code=409,
                    detail=f"Employee @{emp['slug']} is {emp['status']} and cannot claim tasks.",
                )
            raise HTTPException(
                status_code=409,
                detail=f"Task {payload.task_id} is already checked out or ineligible.",
            )
        refreshed = database.get_employee(emp["id"])
        assert refreshed is not None
        database.audit("employee.task_checked_out", actor=emp["slug"], target=payload.task_id)
        return {"checked_out": True, "employee": _enrich_employee(refreshed), "task": task_dict}

    @app.post("/api/employees/{employee_id}/heartbeat")
    async def trigger_employee_heartbeat(employee_id: str) -> dict[str, Any]:
        emp = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if emp is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        checked_at = iso(utcnow())
        updated = database.update_employee(emp["id"], last_heartbeat_at=checked_at) or emp
        ready = [
            {"id": t.id, "title": t.title, "role": t.role, "status": t.status}
            for t in database.ready_tasks()
            if t.role == emp["slug"] or emp["department"] == "Executive"
        ][:8]
        checklist = [
            line.strip().lstrip("-* ").replace("[ ]", "").replace("[x]", "").strip()
            for line in (emp.get("heartbeat_md") or "").splitlines()
            if line.strip().startswith(("-", "*"))
        ]
        budget_state = evaluate_employee_budget(database, updated)
        summary = (
            f"@{emp['slug']} heartbeat ok — {len(ready)} ready task(s), "
            f"{len(checklist)} checklist item(s), budget {budget_state['utilization_pct']:.1f}% ({budget_state['alert_level']})."
        )
        database.audit(
            "employee.heartbeat",
            actor=emp["slug"],
            target=emp["id"],
            detail={"ready_tasks": len(ready), "checklist": len(checklist), "alert_level": budget_state["alert_level"]},
        )
        return {
            "ok": True,
            "employee": _enrich_employee(updated),
            "checked_at": checked_at,
            "ready_tasks": ready,
            "checklist_items": checklist,
            "budget_status": budget_state,
            "summary": summary,
        }

    @app.post("/api/employees/{employee_id}/steer")
    async def steer_employee_api(employee_id: str, payload: EmployeeSteerRequest) -> dict[str, Any]:
        emp = database.get_employee(employee_id) or database.get_employee_by_slug(employee_id)
        if emp is None:
            raise HTTPException(status_code=404, detail=f"Employee not found: {employee_id}")
        instruction = payload.instruction.strip()
        if not instruction:
            raise HTTPException(status_code=400, detail="Steering instruction must not be empty.")
        mail_id = database.send_mail(
            sender="human",
            recipient=emp["slug"],
            subject="Direct Steering",
            body=instruction,
            task_id=emp.get("active_task_id"),
        )
        database.audit("employee.steered", actor="human", target=emp["slug"], detail={"mail_id": mail_id})
        return {
            "ok": True,
            "employee_id": emp["id"],
            "slug": emp["slug"],
            "mail_id": mail_id,
            "instruction": instruction,
            "created_at": iso(utcnow()),
        }

    @app.get("/api/fleet")
    async def fleet(refresh: bool = False) -> dict[str, Any]:
        return await _fleet_payload(refresh=refresh)

    @app.post("/api/chat")
    async def chat(payload: ChatRequest) -> dict[str, Any]:
        text = payload.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="text must not be empty")
        emp = database.get_employee_by_slug(payload.role) or database.get_employee(payload.role)
        guardrail_target = emp["slug"] if emp is not None else payload.role
        try:
            check_spend_guardrails(database, guardrail_target)
        except BudgetExceededError as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from exc
        role_name = payload.role if payload.role in registry.roles else "cto"
        role_cfg = registry.roles[role_name]
        actor_slug = emp["slug"] if emp is not None else role_name
        display_name = (
            (emp["name"] if emp["name"].startswith("@") else f"@{emp['name']}")
            if emp is not None and payload.role not in registry.roles
            else role_cfg.display_name
        )
        system_persona = (
            f"{emp['title']}. {emp['soul_md'][:600]}"
            if emp is not None and payload.role not in registry.roles and emp.get("soul_md")
            else role_cfg.persona
        )
        started = time.monotonic()
        model = (payload.model or "").strip() or None
        harness = (payload.harness or "").strip() or None
        source = "fallback"
        used_channel: str | None = None
        used_model = model
        used_harness = harness
        error: str | None = None
        reply_text = ""
        if capability_router is not None:
            messages: list[dict[str, Any]] = [{
                "role": "system",
                "content": (
                    f"You are {display_name}, {system_persona} "
                    "Answer the human concisely and concretely."
                ),
            }]
            for item in payload.history[-8:]:
                content = str(item.get("text") or item.get("content") or "").strip()
                if not content:
                    continue
                kind = str(item.get("role", "user"))
                messages.append({
                    "role": "assistant" if kind in {"assistant", "agent", "persona"} else "user",
                    "content": content[:4000],
                })
            messages.append({"role": "user", "content": text[:8000]})
            try:
                timeout = float(os.environ.get("FORGECORP_CHAT_TIMEOUT", "60"))
                if model:
                    result = await asyncio.wait_for(
                        capability_router.complete_channel(
                            role_name, messages, model=model, harness=harness,
                            temperature=0.3, max_tokens=900,
                        ),
                        timeout=timeout,
                    )
                else:
                    result = await asyncio.wait_for(
                        capability_router.complete(role_name, messages, temperature=0.3, max_tokens=900),
                        timeout=timeout,
                    )
                content = result.content.strip()
                if content:
                    reply_text = content
                    source = "router"
                    used_channel = result.entry.channel_key
                    used_model = result.entry.model
                    used_harness = result.entry.harness
                else:
                    error = "empty model response"
            except BudgetExceededError as exc:
                raise HTTPException(status_code=402, detail=str(exc)) from exc
            except Exception as exc:  # noqa: BLE001 - chat always returns a visible reply
                error = f"{type(exc).__name__}: {exc}"[:240]
        else:
            error = "FreeLLMAPI router is not configured (set FREELLMAPI_API_KEY in .env)"
        if not reply_text:
            clip = " ".join(text.split())[:400]
            reply_text = (
                f"{display_name} could not reach a live model, so this is the "
                f"deterministic fallback reply: received \"{clip}\"."
            )
        latency_ms = int((time.monotonic() - started) * 1000)
        database.audit("chat.completed", actor=actor_slug, target=used_channel or "fallback",
                       detail={"source": source, "latency_ms": latency_ms, "error": error})
        return {
            "reply": {"persona": actor_slug, "display_name": display_name, "text": reply_text},
            "source": source,
            "channel": used_channel,
            "model": used_model,
            "harness": used_harness,
            "latency_ms": latency_ms,
            "error": error,
        }

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(request: Request) -> dict[str, Any]:
        asr = GroqWhisperASR()
        if not asr.api_key:
            raise HTTPException(status_code=503, detail="GROQ_API_KEY is not configured for ASR")
        audio = await request.body()
        if not audio:
            raise HTTPException(status_code=400, detail="empty audio body")
        content_type = request.headers.get("content-type", "audio/webm")
        try:
            text = await asr.transcribe_audio(audio, content_type=content_type)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"ASR failed: {exc}") from exc
        return {"text": text}

    # ------------------------------------------------------------- meetings
    @app.post("/api/meeting/compile")
    async def compile_meeting(payload: CompileRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
        try:
            card = await submit_meeting_async(
                database,
                payload.transcript,
                title=payload.title,
                acceptance_commands=payload.acceptance_commands,
                roles=registry,
                router=capability_router,
                use_llm=payload.use_llm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        text, buttons = format_approval_card(card)
        chat_id = payload.chat_id or "owner"
        telegram_receipt = await bot.send_message(chat_id, text, buttons)
        ntfy_receipt = await alerts.send(
            "New ForgeCorp Sprint Contract",
            f"{card['title']}: {len(card['plan']['tasks'])} tasks — open PWA to approve.",
            tags=["robot"],
        )
        await manager.broadcast({"type": "approval_card", "card_id": card["card_id"], "card": card})
        auto_launch = payload.auto_launch if payload.auto_launch is not None else bool(_settings().get("auto_launch"))
        auto_launched = False
        launched = False
        created_tasks: list[str] = []
        if auto_launch and card.get("status") == "pending":
            result = approve_meeting(database, card["card_id"], approver="auto-launch")
            created_tasks = list(result.get("created_tasks") or [])
            auto_launched = True
            if created_tasks and orchestrator is not None:
                background_tasks.add_task(orchestrator.run_ready_tasks)
                launched = True
            refreshed = database.get_approval_card(card["card_id"])
            if refreshed is not None:
                card = refreshed
            await alerts.send("Sprint auto-launched", f"{card['card_id']} launched with {len(created_tasks)} tasks", tags=["rocket"])
            await manager.broadcast({"type": "meeting.approved", "card_id": card["card_id"], "tasks": created_tasks})
        return {
            "card": card,
            "approval_text": text,
            "telegram": telegram_receipt,
            "ntfy": ntfy_receipt,
            "auto_launched": auto_launched,
            "launched": launched,
            "tasks": created_tasks,
        }

    @app.get("/api/approvals")
    async def list_approvals(status_filter: str | None = None) -> dict[str, Any]:
        return {"cards": database.list_approval_cards(status_filter)}

    @app.get("/api/approvals/{card_id}")
    async def get_approval(card_id: str) -> dict[str, Any]:
        card = database.get_approval_card(card_id)
        if card is None:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}")
        return card

    @app.post("/api/approvals/{card_id}/approve")
    async def approve(card_id: str, background_tasks: BackgroundTasks,
                      payload: DecisionRequest | None = None) -> dict[str, Any]:
        approver = payload.approver if payload else "human"
        try:
            result = approve_meeting(database, card_id, approver=approver)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}") from exc
        launched = False
        if not result.get("already_decided") and result["created_tasks"] and orchestrator is not None:
            background_tasks.add_task(orchestrator.run_ready_tasks)
            launched = True
        if not result.get("already_decided"):
            await alerts.send("Sprint approved", f"{card_id} launched with {len(result['created_tasks'])} tasks", tags=["white_check_mark"])
            await manager.broadcast({"type": "meeting.approved", "card_id": card_id, "tasks": result["created_tasks"]})
        return {
            "approved": result["status"] == "approved",
            "launched": launched,
            "tasks": result["created_tasks"],
            **result,
        }

    @app.post("/api/approvals/{card_id}/reject")
    async def reject(card_id: str, payload: DecisionRequest | None = None) -> dict[str, Any]:
        approver = payload.approver if payload else "human"
        try:
            result = reject_meeting(database, card_id, approver=approver)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Approval card not found: {card_id}") from exc
        await manager.broadcast({"type": "meeting.rejected", "card_id": card_id})
        return {"rejected": True, **result}

    # -------------------------------------------------- providers control plane
    async def _freellmapi_health() -> dict[str, Any]:
        try:
            fleet = await _fleet_payload()
            return dict(fleet.get("freellmapi") or {})
        except Exception:  # noqa: BLE001 - provider page still renders without fleet
            return {}

    def _apply_probe_result(key_row: dict[str, Any], channel: dict[str, Any], result: dict[str, Any]) -> None:
        key_id = int(key_row["id"])
        latency = int(result.get("latency_ms") or 0)
        status_code = result.get("status_code")
        if result.get("ok"):
            database.record_key_outcome(key_id, ok=True, status_code=status_code, latency_ms=latency)
        elif status_code in (429, 402):
            seconds = int(channel.get("cooldown_seconds") or 60)
            database.record_key_outcome(
                key_id, ok=False, status_code=status_code, latency_ms=latency, rate_limited=True,
                cooldown_until=utcnow() + timedelta(seconds=seconds), error=str(result.get("error") or f"http_{status_code}"),
            )
        else:
            database.record_key_outcome(
                key_id, ok=False, status_code=status_code, latency_ms=latency,
                error=str(result.get("error") or (f"http_{status_code}" if status_code else "probe_failed")),
            )

    @app.get("/api/providers")
    async def list_providers() -> dict[str, Any]:
        return _providers_payload(await _freellmapi_health())

    @app.post("/api/providers", status_code=201)
    async def create_provider(payload: ProviderChannelCreate) -> dict[str, Any]:
        provider_type = payload.provider_type.strip()
        _validate_channel_fields(provider_type, payload.rotation_strategy, payload.base_url.strip())
        preset = provider_hub.PROVIDER_PRESETS.get(provider_type, {})
        name = (payload.name or preset.get("name") or provider_type).strip()[:80]
        if not name:
            raise HTTPException(status_code=400, detail="name must not be empty")
        base_url = payload.base_url.strip() or str(preset.get("base_url") or "")
        if provider_type != "ollama" and not base_url:
            raise HTTPException(status_code=400, detail="base_url is required for this provider type")
        channel = database.create_provider_channel(
            name,
            provider_type,
            base_url=base_url,
            enabled=payload.enabled,
            priority=max(0, min(int(payload.priority), 10000)),
            weight=max(1, min(int(payload.weight), 100)),
            rotation_strategy=payload.rotation_strategy,
            model_mapping=payload.model_mapping,
            cooldown_seconds=max(0, min(int(payload.cooldown_seconds), 86400)),
        )
        if payload.api_key and payload.api_key.strip():
            database.create_provider_key(
                int(channel["id"]), (payload.key_label or "Primary key").strip()[:80],
                secret_box.encrypt(payload.api_key.strip()), enabled=True,
            )
        database.audit("providers.channel_created", actor="human", target=str(channel["id"]),
                       detail={"provider_type": provider_type, "name": name})
        _sync_router_live()
        return {"provider": provider_hub.public_channel(database, secret_box, channel)}

    @app.put("/api/providers/router")
    async def update_provider_router(payload: ProviderRouterUpdate) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        base_url = payload.base_url.strip() if payload.base_url is not None else None
        if base_url is not None:
            if not base_url.startswith(("http://", "https://")) or len(base_url) > 400:
                raise HTTPException(status_code=400, detail="base_url must be an http(s) URL")
            updates["freellmapi_base_url"] = base_url
        strategy = payload.default_rotation_strategy
        if strategy is not None:
            if strategy not in provider_hub.ROTATION_STRATEGIES:
                raise HTTPException(status_code=400, detail=f"default_rotation_strategy must be one of {list(provider_hub.ROTATION_STRATEGIES)}")
            updates["default_rotation_strategy"] = strategy
        if not updates:
            raise HTTPException(status_code=400, detail="no router settings provided")
        database.set_settings(updates)
        channel = database.find_provider_channel("freellmapi")
        if channel is None:
            channel = database.create_provider_channel(
                provider_hub.PROVIDER_PRESETS["freellmapi"]["name"], "freellmapi",
                base_url=updates.get("freellmapi_base_url") or provider_hub.PROVIDER_PRESETS["freellmapi"]["base_url"],
                rotation_strategy=updates.get("default_rotation_strategy") or "priority",
                priority=1,
            )
        else:
            database.update_provider_channel(
                int(channel["id"]),
                base_url=updates.get("freellmapi_base_url"),
                rotation_strategy=updates.get("default_rotation_strategy"),
            )
        database.audit("providers.router_updated", actor="human", target="freellmapi", detail={"keys": sorted(updates)})
        _sync_router_live()
        return {"router": _router_settings(), "provider": _providers_payload(await _freellmapi_health())}

    @app.put("/api/providers/{channel_id}")
    async def update_provider(channel_id: int, payload: ProviderChannelUpdate) -> dict[str, Any]:
        channel = database.get_provider_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail=f"Provider channel not found: {channel_id}")
        _validate_channel_fields(payload.provider_type, payload.rotation_strategy, payload.base_url.strip() if payload.base_url else None)
        fields: dict[str, Any] = {}
        if payload.name is not None:
            name = payload.name.strip()
            if not name:
                raise HTTPException(status_code=400, detail="name must not be empty")
            fields["name"] = name[:80]
        if payload.provider_type is not None:
            fields["provider_type"] = payload.provider_type
        if payload.base_url is not None:
            fields["base_url"] = payload.base_url.strip()
        if payload.enabled is not None:
            fields["enabled"] = payload.enabled
        if payload.priority is not None:
            fields["priority"] = max(0, min(int(payload.priority), 10000))
        if payload.weight is not None:
            fields["weight"] = max(1, min(int(payload.weight), 100))
        if payload.rotation_strategy is not None:
            fields["rotation_strategy"] = payload.rotation_strategy
        if payload.model_mapping is not None:
            fields["model_mapping"] = payload.model_mapping
        if payload.cooldown_seconds is not None:
            fields["cooldown_seconds"] = max(0, min(int(payload.cooldown_seconds), 86400))
        updated = database.update_provider_channel(channel_id, **fields)
        database.audit("providers.channel_updated", actor="human", target=str(channel_id), detail={"fields": sorted(fields)})
        _sync_router_live()
        return {"provider": provider_hub.public_channel(database, secret_box, updated)}  # type: ignore[arg-type]

    @app.delete("/api/providers/{channel_id}")
    async def delete_provider(channel_id: int) -> dict[str, Any]:
        if not database.delete_provider_channel(channel_id):
            raise HTTPException(status_code=404, detail=f"Provider channel not found: {channel_id}")
        database.audit("providers.channel_deleted", actor="human", target=str(channel_id))
        _sync_router_live()
        return {"deleted": True, "id": channel_id}

    @app.post("/api/providers/{channel_id}/keys", status_code=201)
    async def add_provider_key(channel_id: int, payload: ProviderKeyCreate) -> dict[str, Any]:
        channel = database.get_provider_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail=f"Provider channel not found: {channel_id}")
        secret = payload.secret.strip()
        if not secret:
            raise HTTPException(status_code=400, detail="secret must not be empty")
        if len(secret) > 4000:
            raise HTTPException(status_code=400, detail="secret is too long")
        existing = database.list_provider_keys(channel_id)
        label = (payload.label or f"Key {len(existing) + 1}").strip()[:80] or f"Key {len(existing) + 1}"
        key = database.create_provider_key(
            channel_id, label, secret_box.encrypt(secret), enabled=payload.enabled
        )
        database.audit("providers.key_added", actor="human", target=str(channel_id),
                       detail={"key_id": key["id"], "label": label})
        return {"key": provider_hub.public_key(secret_box, key)}  # type: ignore[arg-type]

    @app.patch("/api/providers/keys/{key_id}")
    async def update_provider_key(key_id: int, payload: ProviderKeyUpdate) -> dict[str, Any]:
        key_row = database.get_provider_key(key_id)
        if key_row is None:
            raise HTTPException(status_code=404, detail=f"Provider key not found: {key_id}")
        fields: dict[str, Any] = {}
        if payload.label is not None:
            label = payload.label.strip()
            if not label:
                raise HTTPException(status_code=400, detail="label must not be empty")
            fields["label"] = label[:80]
        if payload.secret is not None:
            secret = payload.secret.strip()
            if not secret:
                raise HTTPException(status_code=400, detail="secret must not be empty")
            fields["secret_ref"] = secret_box.encrypt(secret)
        if payload.enabled is not None:
            fields["enabled"] = payload.enabled
            if payload.enabled:
                if str(key_row.get("status") or "") == "disabled":
                    fields["status"] = "untested"
                    fields["health_status"] = "unknown"
                    fields["last_error"] = None
                    fields["cooldown_until"] = None
            else:
                fields["status"] = "disabled"
        if payload.priority is not None:
            fields["priority"] = max(0, min(int(payload.priority), 10000))
        if payload.weight is not None:
            fields["weight"] = max(1, min(int(payload.weight), 100))
        if payload.rotation_strategy is not None:
            if payload.rotation_strategy not in provider_hub.ALL_ROTATION_STRATEGIES:
                raise HTTPException(status_code=400, detail=f"rotation_strategy must be one of {list(provider_hub.ROTATION_STRATEGIES)}")
            fields["rotation_strategy"] = payload.rotation_strategy
        if payload.reset_health:
            fields.update({
                "health_status": "unknown", "status": "untested" if key_row.get("enabled") else "disabled",
                "last_error": None, "cooldown_until": None,
            })
        updated = database.update_provider_key(key_id, **fields)
        database.audit("providers.key_updated", actor="human", target=str(key_id), detail={"fields": sorted(fields)})
        return {"key": provider_hub.public_key(secret_box, updated)}  # type: ignore[arg-type]

    @app.delete("/api/providers/keys/{key_id}")
    async def delete_provider_key(key_id: int) -> dict[str, Any]:
        if not database.delete_provider_key(key_id):
            raise HTTPException(status_code=404, detail=f"Provider key not found: {key_id}")
        database.audit("providers.key_deleted", actor="human", target=str(key_id))
        return {"deleted": True, "id": key_id}

    @app.post("/api/providers/keys/{key_id}/test")
    async def test_provider_key(key_id: int) -> dict[str, Any]:
        key_row = database.get_provider_key(key_id)
        if key_row is None:
            raise HTTPException(status_code=404, detail=f"Provider key not found: {key_id}")
        channel = database.get_provider_channel(int(key_row["channel_id"]))
        if channel is None:
            raise HTTPException(status_code=404, detail="Provider channel not found")
        secret = provider_hub.channel_secret(secret_box, key_row)
        result = await provider_hub.probe_key(channel, secret)
        provider_control.apply_probe_result(database, key_row, channel, result)
        database.audit("providers.key_tested", actor="human", target=str(key_id),
                       detail={"ok": result.get("ok"), "status_code": result.get("status_code")})
        refreshed = database.get_provider_key(key_id)
        return {
            "key_id": key_id,
            "key": provider_hub.public_key(secret_box, refreshed),  # type: ignore[arg-type]
            "ok": bool(result.get("ok")),
            "latency_ms": int(result.get("latency_ms") or 0),
            "status_code": result.get("status_code"),
            "error": result.get("error"),
        }

    @app.post("/api/providers/{channel_id}/test-all")
    async def test_all_provider_keys(channel_id: int, payload: ProviderTestAll | None = None) -> dict[str, Any]:
        channel = database.get_provider_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail=f"Provider channel not found: {channel_id}")
        auto_disable = bool(payload.auto_disable_failed) if payload else False
        keys = [key for key in database.list_provider_keys(channel_id) if key.get("enabled")]

        async def run(key_row: dict[str, Any]) -> dict[str, Any]:
            secret = provider_hub.channel_secret(secret_box, key_row)
            result = await provider_hub.probe_key(channel, secret)
            provider_control.apply_probe_result(database, key_row, channel, result)
            disabled = False
            if auto_disable and not result.get("ok"):
                database.update_provider_key(int(key_row["id"]), enabled=False, status="disabled")
                disabled = True
            return {
                "key_id": key_row["id"],
                "label": key_row["label"],
                "masked": provider_hub.key_preview(secret_box, key_row),
                "ok": bool(result.get("ok")),
                "latency_ms": int(result.get("latency_ms") or 0),
                "status_code": result.get("status_code"),
                "error": result.get("error"),
                "auto_disabled": disabled,
            }

        results = await asyncio.gather(*(run(key_row) for key_row in keys)) if keys else []
        disabled_count = sum(1 for item in results if item["auto_disabled"])
        database.audit("providers.keys_tested", actor="human", target=str(channel_id), detail={
            "tested": len(results), "passed": sum(1 for item in results if item["ok"]),
            "auto_disabled": disabled_count,
        })
        refreshed = database.get_provider_channel(channel_id)
        return {
            "channel_id": channel_id,
            "tested": len(results),
            "passed": sum(1 for item in results if item["ok"]),
            "failed": sum(1 for item in results if not item["ok"]),
            "auto_disabled": disabled_count,
            "results": results,
            "provider": provider_hub.public_channel(database, secret_box, refreshed),  # type: ignore[arg-type]
        }

    @app.post("/api/providers/{channel_id}/sync-models")
    async def sync_provider_models(channel_id: int) -> dict[str, Any]:
        channel = database.get_provider_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail=f"Provider channel not found: {channel_id}")
        keys = [key for key in database.list_provider_keys(channel_id) if key.get("enabled")]
        secret = provider_hub.channel_secret(secret_box, keys[0]) if keys else ""
        if not secret:
            env_name = provider_hub.ENV_KEY_BY_TYPE.get(channel["provider_type"], "")
            secret = os.environ.get(env_name, "") if env_name else ""
        result = await provider_hub.sync_channel_models(channel, secret=secret)
        if result.get("ok") and channel["provider_type"] == "freellmapi" and capability_router is not None:
            transport = getattr(capability_router, "transport", None)
            if transport is not None and hasattr(transport, "models"):
                transport.models = list(result.get("models") or [])  # type: ignore[attr-defined]
                transport._models_loaded = True  # type: ignore[attr-defined]
        database.audit("providers.models_synced", actor="human", target=str(channel_id), detail={
            "ok": bool(result.get("ok")), "count": int(result.get("count") or 0),
        })
        return {"channel_id": channel_id, **result}

    # ------------------------------------------ ORX unified gateway (/v1)
    @app.get("/v1/models")
    async def unified_models(request: Request) -> dict[str, Any]:
        _check_unified_auth(request)
        _track_agent(request, None)
        transport = getattr(capability_router, "transport", None) if capability_router is not None else None
        models = await unified_gateway.list_models(database, transport=transport)
        return {"object": "list", "data": models}

    async def _read_json_body(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001 - invalid JSON is a client error
            raise HTTPException(status_code=400, detail=f"Invalid JSON body: {exc}") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object")
        return body

    @app.post("/v1/chat/completions")
    async def unified_chat_completions(request: Request) -> JSONResponse:
        _check_unified_auth(request)
        body = await _read_json_body(request)
        model = str(body.get("model") or "auto")
        _track_agent(request, model)
        result = await unified_gateway.complete(
            database, secret_box, request_format="openai", body=body, model=model
        )
        content = result["body"] if isinstance(result["body"], dict) else {"error": {"message": str(result["body"])}}
        if result["ok"]:
            return JSONResponse(status_code=200, content=content)
        status = int(result["status_code"] or 502)
        if not 400 <= status < 600:
            status = 502
        return JSONResponse(status_code=status, content=content)

    async def _unified_messages(request: Request) -> JSONResponse:
        row = _check_unified_auth(request, anthropic=True)
        body = await _read_json_body(request)
        raw_model = str(body.get("model") or "auto")
        model = unified_gateway.resolve_anthropic_alias(row, raw_model)
        body = {**body, "model": model}
        _track_agent(request, model)
        result = await unified_gateway.complete(
            database, secret_box, request_format="anthropic", body=body, model=model
        )
        content = result["body"] if isinstance(result["body"], dict) else {"error": {"message": str(result["body"])}}
        if result["ok"]:
            return JSONResponse(status_code=200, content=content)
        status = int(result["status_code"] or 502)
        if not 400 <= status < 600:
            status = 502
        return JSONResponse(status_code=status, content=content)

    @app.post("/v1/messages")
    async def unified_messages(request: Request) -> JSONResponse:
        return await _unified_messages(request)

    @app.post("/anthropic/v1/messages")
    async def unified_anthropic_messages(request: Request) -> JSONResponse:
        return await _unified_messages(request)

    # ------------------------------------- providers control plane (v4)
    @app.get("/api/providers/overview")
    async def providers_overview() -> dict[str, Any]:
        return provider_control.overview_payload(database, secret_box)

    @app.post("/api/providers/keys", status_code=201)
    async def add_provider_accounts(payload: ProviderKeyBulkCreate) -> dict[str, Any]:
        raw_slug = payload.provider_slug.strip().lower()
        if raw_slug in {"custom-openai", "custom-anthropic"} and not (payload.custom_base_url or "").strip():
            raise HTTPException(status_code=400, detail="Use the Custom endpoint form to add a custom base URL")
        slug = raw_slug if raw_slug.startswith("custom:") else provider_control.normalize_slug(raw_slug)
        if provider_catalog.catalog_entry(slug) is None and not slug.startswith("custom:"):
            raise HTTPException(status_code=400, detail=f"Unknown provider: {payload.provider_slug}")
        channel = provider_control.find_channel_by_slug(database, slug)
        if channel is None:
            if slug.startswith("custom:"):
                raise HTTPException(status_code=404, detail=f"Custom endpoint not found: {slug}")
            try:
                channel = provider_control.ensure_channel_for_slug(
                    database, slug, base_url=(payload.custom_base_url or "").strip()
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        entry = provider_catalog.catalog_entry(str(channel["provider_type"]))
        auth_mode = (entry or {}).get("auth_mode", "api_key")
        secrets_list = [str(item).strip() for item in payload.keys if str(item).strip()]
        if not secrets_list and payload.secret and payload.secret.strip():
            secrets_list = [payload.secret.strip()]
        if not secrets_list and auth_mode == "no_key":
            database.update_provider_channel(int(channel["id"]), enabled=True)
            database.audit("providers.no_key_enabled", actor="human", target=slug)
            return {"added": [], "key": None, "enabled_no_key": True, "provider": _provider_entry_by_slug(slug)}
        if not secrets_list:
            raise HTTPException(status_code=400, detail="secret or keys must not be empty")
        if any(len(secret) > 4000 for secret in secrets_list):
            raise HTTPException(status_code=400, detail="secret is too long")
        protocol = (payload.protocol or "").strip()
        if protocol and protocol not in provider_catalog.PROTOCOLS:
            raise HTTPException(status_code=400, detail="protocol must be openai, anthropic, gemini, or search")
        if not protocol:
            protocol = provider_catalog.protocol_for(str(channel["provider_type"]))
        existing = database.list_provider_keys(int(channel["id"]))
        added: list[dict[str, Any]] = []
        for index, secret in enumerate(secrets_list, start=1):
            base_label = (payload.label or "").strip()
            if base_label:
                label = base_label if len(secrets_list) == 1 else f"{base_label} {index}"
            else:
                label = f"Key {len(existing) + index}"
            key = database.create_provider_key(
                int(channel["id"]), label[:80], secret_box.encrypt(secret),
                enabled=payload.enabled,
                provider_slug=str(channel["provider_type"]),
                custom_base_url=(payload.custom_base_url or "").strip(),
                protocol=protocol,
                priority=max(0, min(int(payload.priority), 10000)),
                weight=max(1, min(int(payload.weight), 100)),
            )
            if key is not None:
                added.append(provider_hub.public_key(secret_box, key))
        database.update_provider_channel(int(channel["id"]), enabled=True)
        database.audit(
            "providers.accounts_added", actor="human", target=str(channel["id"]),
            detail={"provider_slug": slug, "count": len(added)},
        )
        _sync_router_live()
        return {
            "added": added,
            "key": added[0] if added else None,
            "provider": _provider_entry_by_slug(str(channel["provider_type"]).split(":", 1)[-1] if str(channel["provider_type"]).startswith("custom:") else str(channel["provider_type"])),
        }

    @app.post("/api/providers/keys/import")
    async def import_provider_keys(payload: ProviderImportRequest) -> dict[str, Any]:
        content = payload.content or ""
        if payload.content_base64:
            try:
                content = base64.b64decode(payload.content_base64, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as exc:
                raise HTTPException(status_code=400, detail="content_base64 is not valid UTF-8 base64") from exc
        if len(content) > 512_000:
            raise HTTPException(status_code=400, detail="import file is too large")
        parsed = provider_control.parse_key_bundle(content, payload.filename or "")
        preview = provider_control.preview_entries(parsed)
        if payload.dry_run:
            return {
                "dry_run": True,
                "format": parsed["format"],
                "detected": len(preview),
                "entries": preview,
                "skipped": parsed["skipped"],
            }
        imported = 0
        duplicates = 0
        created_entries: list[dict[str, Any]] = []
        for entry in parsed["entries"]:
            slug = entry["provider_slug"]
            try:
                channel = provider_control.ensure_channel_for_slug(database, slug)
            except ValueError:
                continue
            existing_secrets: set[str] = set()
            for existing_key in database.list_provider_keys(int(channel["id"])):
                try:
                    existing_secrets.add(secret_box.decrypt(str(existing_key.get("secret_ref") or "")))
                except ValueError:
                    continue
            if entry["secret"] in existing_secrets:
                duplicates += 1
                continue
            database.create_provider_key(
                int(channel["id"]), (entry["label"] or f"Key {imported + 1}")[:80],
                secret_box.encrypt(entry["secret"]),
                provider_slug=str(channel["provider_type"]),
                protocol=provider_catalog.protocol_for(str(channel["provider_type"])),
            )
            database.update_provider_channel(int(channel["id"]), enabled=True)
            imported += 1
            created_entries.append({
                "provider_slug": entry["provider_slug"],
                "provider_name": entry["provider_name"],
                "label": entry["label"],
                "masked": mask_secret(entry["secret"]),
            })
        database.audit("providers.keys_imported", actor="human", target="import", detail={"imported": imported, "duplicates": duplicates})
        if imported:
            _sync_router_live()
        return {
            "dry_run": False,
            "format": parsed["format"],
            "imported": imported,
            "duplicates": duplicates,
            "entries": created_entries,
            "skipped": parsed["skipped"],
        }

    @app.post("/api/providers/custom", status_code=201)
    async def create_custom_endpoint(payload: ProviderCustomCreate) -> dict[str, Any]:
        name = payload.name.strip()[:80]
        base_url = payload.base_url.strip()
        if not name:
            raise HTTPException(status_code=400, detail="name must not be empty")
        if not base_url.startswith(("http://", "https://")) or len(base_url) > 400:
            raise HTTPException(status_code=400, detail="base_url must be an http(s) URL")
        if payload.protocol not in {"openai", "anthropic"}:
            raise HTTPException(status_code=400, detail="protocol must be openai or anthropic")
        raw_models = payload.models
        if isinstance(raw_models, str):
            model_items = [part.strip() for part in raw_models.replace("\n", ",").split(",") if part.strip()]
        else:
            model_items = []
            for item in raw_models:
                for part in str(item).replace("\n", ",").split(","):
                    if part.strip():
                        model_items.append(part.strip())
        base_slug = provider_control.custom_slug_from_name(name)
        slug = base_slug
        counter = 2
        while provider_control.find_channel_by_slug(database, slug) is not None:
            slug = f"{base_slug}-{counter}"
            counter += 1
        provider_type = f"custom:{slug}"
        channel = database.create_provider_channel(
            name, provider_type, base_url=base_url, enabled=True,
            priority=max(0, min(int(payload.priority), 10000)),
            rotation_strategy="priority",
        )
        api_key = (payload.api_key or "").strip()
        database.create_provider_key(
            int(channel["id"]),
            (payload.label or "Primary key").strip()[:80],
            secret_box.encrypt(api_key) if api_key else "",
            enabled=True,
            provider_slug=provider_type,
            custom_base_url=base_url,
            protocol=payload.protocol,
            custom_models=model_items,
            weight=max(1, min(int(payload.weight), 100)),
        )
        database.audit("providers.custom_endpoint_created", actor="human", target=provider_type,
                       detail={"name": name, "protocol": payload.protocol, "models": len(model_items)})
        _sync_router_live()
        return {
            "provider": _provider_entry_by_slug(provider_type),
            "endpoint": {"slug": slug, "name": name, "base_url": base_url, "protocol": payload.protocol, "models": model_items},
        }

    @app.post("/api/providers/enable-no-key")
    async def enable_no_key_providers() -> dict[str, Any]:
        enabled_slugs: list[str] = []
        for entry in provider_catalog.PROVIDER_CATALOG:
            if entry["auth_mode"] != "no_key":
                continue
            channel = provider_control.find_channel_by_slug(database, entry["slug"])
            if channel is None:
                channel = provider_control.ensure_channel_for_slug(database, entry["slug"])
            if not channel.get("enabled"):
                database.update_provider_channel(int(channel["id"]), enabled=True)
            enabled_slugs.append(entry["slug"])
        database.audit("providers.no_key_enabled_all", actor="human", target="catalog", detail={"count": len(enabled_slugs)})
        _sync_router_live()
        return {
            "enabled": len(enabled_slugs),
            "slugs": enabled_slugs,
            "overview": provider_control.overview_payload(database, secret_box),
        }

    @app.post("/api/providers/check-all")
    async def check_all_provider_keys(payload: ProviderCheckAll | None = None) -> dict[str, Any]:
        auto_disable = bool(payload.auto_disable_failed) if payload else False
        tasks: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for channel in database.list_provider_channels():
            if not channel.get("enabled"):
                continue
            if provider_catalog.is_search_provider(str(channel.get("provider_type") or "")):
                continue
            for key in database.list_provider_keys(int(channel["id"])):
                if key.get("enabled"):
                    tasks.append((channel, key))
        semaphore = asyncio.Semaphore(6)

        async def run(channel: dict[str, Any], key_row: dict[str, Any]) -> dict[str, Any]:
            async with semaphore:
                secret = provider_hub.channel_secret(secret_box, key_row)
                result = await provider_hub.probe_key(channel, secret)
                provider_control.apply_probe_result(database, key_row, channel, result)
                disabled = False
                if auto_disable and not result.get("ok"):
                    database.update_provider_key(int(key_row["id"]), enabled=False, status="disabled")
                    disabled = True
                return {
                    "key_id": key_row["id"],
                    "channel_id": key_row["channel_id"],
                    "provider_slug": key_row.get("provider_slug") or channel.get("provider_type"),
                    "label": key_row.get("label"),
                    "masked": provider_hub.key_preview(secret_box, key_row),
                    "ok": bool(result.get("ok")),
                    "latency_ms": int(result.get("latency_ms") or 0),
                    "status_code": result.get("status_code"),
                    "error": result.get("error"),
                    "auto_disabled": disabled,
                }

        results = await asyncio.gather(*(run(channel, key_row) for channel, key_row in tasks)) if tasks else []
        summary = {
            "tested": len(results),
            "passed": sum(1 for item in results if item["ok"]),
            "failed": sum(1 for item in results if not item["ok"]),
            "auto_disabled": sum(1 for item in results if item["auto_disabled"]),
        }
        database.audit("providers.checked_all", actor="human", target="all", detail=summary)
        return {"channel_id": 0, **summary, "results": results}

    @app.patch("/api/providers/quotas/settings")
    async def patch_quota_settings(payload: QuotaSettingsPatch) -> dict[str, Any]:
        database.set_settings({"auto_disable_dead": bool(payload.auto_disable_dead)})
        database.audit("providers.quota_settings_updated", actor="human", target="quota",
                       detail={"auto_disable_dead": bool(payload.auto_disable_dead)})
        return {"auto_disable_dead": bool(payload.auto_disable_dead)}

    @app.post("/api/providers/keys/{key_id}/clear-cooldown")
    async def clear_key_cooldown(key_id: int) -> dict[str, Any]:
        key_row = database.get_provider_key(key_id)
        if key_row is None:
            raise HTTPException(status_code=404, detail=f"Provider key not found: {key_id}")
        updated = database.update_provider_key(
            key_id, cooldown_until=None, last_error=None, health_status="ok",
            status="healthy" if key_row.get("enabled") else "disabled",
        )
        database.audit("providers.cooldown_cleared", actor="human", target=str(key_id))
        return {"cleared": True, "key": provider_hub.public_key(secret_box, updated)}  # type: ignore[arg-type]

    @app.get("/api/providers/quota-signals")
    async def provider_quota_signals() -> dict[str, Any]:
        return provider_control.quota_signals_payload(database, secret_box)

    @app.get("/api/providers/export")
    async def export_providers() -> JSONResponse:
        payload = provider_control.export_payload(database, secret_box)
        database.audit("providers.exported", actor="human", target="export")
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": 'attachment; filename="orx-providers-export.json"'},
        )

    @app.get("/api/providers/unified-key")
    async def get_unified_key(request: Request) -> dict[str, Any]:
        return _unified_key_payload(request)

    @app.post("/api/providers/unified-key/reveal")
    async def reveal_orx_unified_key(request: Request) -> dict[str, Any]:
        raw, row = unified_gateway.reveal_unified_key(database, secret_box)
        database.audit("providers.unified_key_revealed", actor="human", target="unified")
        return {"key": raw, "unified_key": _unified_key_payload(request), "masked": row.get("masked_key") or ""}

    @app.post("/api/providers/unified-key/regenerate")
    async def regenerate_orx_unified_key(request: Request) -> dict[str, Any]:
        raw, row = unified_gateway.rotate_unified_key(database, secret_box)
        database.audit("providers.unified_key_regenerated", actor="human", target="unified")
        return {"key": raw, "unified_key": _unified_key_payload(request), "masked": row.get("masked_key") or ""}

    @app.patch("/api/providers/unified-key")
    async def patch_orx_unified_key(request: Request, payload: UnifiedKeyPatch) -> dict[str, Any]:
        unified_gateway.ensure_unified_key(database, secret_box)
        if payload.require_auth_localhost is not None:
            database.patch_unified_key_row(require_auth_localhost=bool(payload.require_auth_localhost))
            database.audit("providers.unified_key_updated", actor="human", target="unified",
                           detail={"require_auth_localhost": bool(payload.require_auth_localhost)})
        return _unified_key_payload(request)

    @app.patch("/api/providers/anthropic-config")
    async def patch_anthropic_config(request: Request, payload: AnthropicConfigPatch) -> dict[str, Any]:
        unified_gateway.ensure_unified_key(database, secret_box)
        if payload.aliases is not None:
            aliases = {str(key)[:60]: str(value)[:120] for key, value in payload.aliases.items()}
            database.patch_unified_key_row(anthropic_aliases=aliases)
        if payload.require_auth_localhost is not None:
            database.patch_unified_key_row(require_auth_localhost=bool(payload.require_auth_localhost))
        database.audit("providers.anthropic_config_updated", actor="human", target="anthropic",
                       detail={"aliases": sorted((payload.aliases or {}).keys())})
        return _unified_key_payload(request)

    @app.get("/api/providers/agents")
    async def provider_agents(request: Request, reveal: bool = False) -> dict[str, Any]:
        default_model = "auto"
        for channel in database.list_provider_channels():
            if not channel.get("enabled"):
                continue
            for key in database.list_provider_keys(int(channel["id"])):
                models = key.get("custom_models") or []
                if key.get("enabled") and models:
                    default_model = str(models[0])
                    break
            if default_model != "auto":
                break
        payload = provider_control.agents_payload(
            database, secret_box, str(request.base_url).rstrip("/"),
            reveal=bool(reveal), default_model=default_model,
        )
        payload["overview"] = {
            "secret_storage": secret_box.status(),
        }
        return payload

    @app.patch("/api/providers/{slug}")
    async def patch_provider_by_slug(slug: str, payload: ProviderSlugPatch) -> dict[str, Any]:
        clean = slug.strip().lower()
        if clean.startswith("custom:"):
            target = clean
        else:
            target = provider_control.normalize_slug(clean)
        if payload.rotation_strategy is not None and payload.rotation_strategy not in provider_hub.ALL_ROTATION_STRATEGIES:
            raise HTTPException(status_code=400, detail=f"rotation_strategy must be one of {list(provider_hub.ROTATION_STRATEGIES)}")
        if payload.base_url is not None:
            base_url = payload.base_url.strip()
            if base_url and (not base_url.startswith(("http://", "https://")) or len(base_url) > 400):
                raise HTTPException(status_code=400, detail="base_url must be an http(s) URL")
        channel = provider_control.find_channel_by_slug(database, target)
        if channel is None:
            if provider_catalog.catalog_entry(target) is None and not target.startswith("custom:"):
                raise HTTPException(status_code=404, detail=f"Unknown provider: {slug}")
            if payload.enabled:
                try:
                    channel = provider_control.ensure_channel_for_slug(database, target)
                except ValueError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
            else:
                raise HTTPException(status_code=404, detail=f"Provider not configured: {slug}")
        fields: dict[str, Any] = {}
        if payload.enabled is not None:
            fields["enabled"] = payload.enabled
        if payload.rotation_strategy is not None:
            fields["rotation_strategy"] = payload.rotation_strategy
        if payload.base_url is not None and payload.base_url.strip():
            fields["base_url"] = payload.base_url.strip()
        if payload.name is not None and payload.name.strip():
            fields["name"] = payload.name.strip()[:80]
        if payload.priority is not None:
            fields["priority"] = max(0, min(int(payload.priority), 10000))
        if payload.weight is not None:
            fields["weight"] = max(1, min(int(payload.weight), 100))
        if fields:
            database.update_provider_channel(int(channel["id"]), **fields)
        database.audit("providers.provider_updated", actor="human", target=target, detail={"fields": sorted(fields)})
        _sync_router_live()
        return {"provider": _provider_entry_by_slug(str(channel["provider_type"]).split(":", 1)[-1] if str(channel["provider_type"]).startswith("custom:") else target)}

    # ---------------------------------------------------- integrations hub API
    def _skills_payload() -> dict[str, Any]:
        skills = skills_store.list_skills(skills_root, skills_lock_path)
        return {
            "skills": skills,
            "count": len(skills),
            "skills_dir": ".agents/skills",
            "lock_file": "skills-lock.json",
            "lock_present": skills_lock_path.is_file(),
        }

    def _installed_apps() -> list[dict[str, Any]]:
        apps: list[dict[str, Any]] = []
        catalog = {item["id"]: item for item in connector_hub.connector_catalog(database)}
        for current in database.list_app_connectors():
            base = catalog.get(current["connector_id"], {})
            config = _open_map(current.get("config"))
            apps.append({
                "id": current["connector_id"],
                "name": current.get("name") or base.get("name") or current["connector_id"],
                "category": current.get("category") or base.get("category") or "Custom",
                "auth_type": current.get("auth_type") or base.get("auth_type") or "API Key",
                "description": base.get("description") or "Custom app connector stored locally.",
                "transport": base.get("transport") or "stdio",
                "enabled": bool(current.get("enabled")),
                "status": current.get("status") or "connected",
                "config": connector_hub.mask_config(config),
                "config_fields": sorted(config.keys()),
                "connected_at": current.get("created_at"),
                "updated_at": current.get("updated_at"),
            })
        return apps

    def _integrations_summary() -> dict[str, Any]:
        servers = [_public_mcp_server(item) for item in database.list_mcp_servers()]
        skills = skills_store.list_skills(skills_root, skills_lock_path)
        legacy_apps = _installed_apps()
        connections = [_public_connection(item) for item in database.list_connections()]
        seen_conn = {item["slug"] for item in connections}
        apps = connections + [item for item in legacy_apps if item["id"] not in seen_conn]
        extensions = connector_hub.scan_extensions(repo)
        internal = InternalMCP(database)
        internal_tools = internal.list_tools()
        mcp_healthy = sum(1 for item in servers if item["health_status"] == "ok")
        mcp_attention = sum(1 for item in servers if item["health_status"] in {"error", "unknown"})
        return {
            "mcp_servers": servers,
            "skills": skills,
            "apps": apps,
            "connections": connections,
            "extensions": extensions,
            "roles": [
                {"name": name, "display_name": role.display_name} for name, role in registry.roles.items()
            ],
            "internal": {
                "server": internal.server_info,
                "tools": internal_tools,
                "tool_count": len(internal_tools),
                "endpoints": {"streamable_http": "/mcp", "sse": "/sse", "messages": "/messages"},
                "protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
                "auth_required": bool(os.environ.get("FORGECORP_MCP_TOKEN")),
            },
            "stats": {
                "mcp_servers": len(servers),
                "mcp_tools": sum(item["tool_count"] for item in servers) + len(internal_tools),
                "mcp_healthy": mcp_healthy,
                "mcp_attention": mcp_attention,
                "skills": len(skills),
                "apps": len(apps),
                "extensions": len(extensions),
                "connections": len(connections),
                "connected_tools": sum(item["tool_count"] for item in connections),
                "catalog_total": database.count_catalog(),
                "installed_total": len(servers) + len(skills) + len(apps),
            },
            "timestamp": iso(utcnow()),
        }

    @app.get("/api/integrations/summary")
    async def integrations_summary() -> dict[str, Any]:
        return _integrations_summary()

    @app.get("/api/integrations/mcp")
    async def list_mcp_servers() -> dict[str, Any]:
        return {
            "servers": [_public_mcp_server(item) for item in database.list_mcp_servers()],
            "transports": list(connector_hub.TRANSPORTS),
            "roles": [{"name": name, "display_name": role.display_name} for name, role in registry.roles.items()],
            "extensions": connector_hub.scan_extensions(repo),
        }

    @app.post("/api/integrations/mcp/test")
    async def test_mcp_config(payload: McpProbeRequest) -> dict[str, Any]:
        if payload.transport not in connector_hub.TRANSPORTS:
            raise HTTPException(status_code=400, detail=f"transport must be one of {list(connector_hub.TRANSPORTS)}")
        if payload.transport == "stdio" and not (payload.command or "").strip():
            raise HTTPException(status_code=400, detail="command is required for stdio transport")
        if payload.transport in {"http", "sse"} and not (payload.url or "").startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="http(s) url is required for this transport")
        config = {
            "name": payload.name,
            "transport": payload.transport,
            "command": (payload.command or "").strip(),
            "args": [str(arg) for arg in payload.args],
            "url": (payload.url or "").strip(),
            "env": dict(payload.env),
            "headers": dict(payload.headers),
        }
        return await connector_hub.probe_mcp(config)

    @app.post("/api/integrations/mcp", status_code=201)
    async def create_mcp_server(payload: McpServerCreate) -> dict[str, Any]:
        name = payload.name.strip()[:80]
        if not name:
            raise HTTPException(status_code=400, detail="name must not be empty")
        if payload.transport not in connector_hub.TRANSPORTS:
            raise HTTPException(status_code=400, detail=f"transport must be one of {list(connector_hub.TRANSPORTS)}")
        if payload.transport == "stdio" and not (payload.command or "").strip():
            raise HTTPException(status_code=400, detail="command is required for stdio transport")
        if payload.transport in {"http", "sse"} and not (payload.url or "").startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="http(s) url is required for this transport")
        if any(item["name"].lower() == name.lower() for item in database.list_mcp_servers()):
            raise HTTPException(status_code=409, detail=f"MCP server already exists: {name}")
        server = database.create_mcp_server(
            name, payload.transport,
            command=(payload.command or "").strip() or None,
            args=[str(arg) for arg in payload.args],
            url=(payload.url or "").strip() or None,
            env=_seal_map(payload.env),
            headers=_seal_map(payload.headers),
            enabled=payload.enabled,
        )
        database.audit("integrations.mcp_created", actor="human", target=str(server["id"]),
                       detail={"name": name, "transport": payload.transport})
        return {"server": _public_mcp_server(server)}

    @app.put("/api/integrations/mcp/{server_id}")
    async def update_mcp_server(server_id: int, payload: McpServerUpdate) -> dict[str, Any]:
        server = database.get_mcp_server(server_id)
        if server is None:
            raise HTTPException(status_code=404, detail=f"MCP server not found: {server_id}")
        fields: dict[str, Any] = {}
        if payload.name is not None:
            name = payload.name.strip()[:80]
            if not name:
                raise HTTPException(status_code=400, detail="name must not be empty")
            if any(item["id"] != server_id and item["name"].lower() == name.lower() for item in database.list_mcp_servers()):
                raise HTTPException(status_code=409, detail=f"MCP server already exists: {name}")
            fields["name"] = name
        transport = payload.transport if payload.transport is not None else server["transport"]
        if transport not in connector_hub.TRANSPORTS:
            raise HTTPException(status_code=400, detail=f"transport must be one of {list(connector_hub.TRANSPORTS)}")
        if payload.transport is not None:
            fields["transport"] = transport
        if payload.command is not None:
            fields["command"] = payload.command.strip() or None
        if payload.args is not None:
            fields["args"] = [str(arg) for arg in payload.args]
        if payload.url is not None:
            url = payload.url.strip()
            if transport in {"http", "sse"} and not url.startswith(("http://", "https://")):
                raise HTTPException(status_code=400, detail="http(s) url is required for this transport")
            fields["url"] = url or None
        if payload.env is not None:
            fields["env"] = _seal_map(payload.env)
        if payload.headers is not None:
            fields["headers"] = _seal_map(payload.headers)
        if payload.enabled is not None:
            fields["enabled"] = payload.enabled
        updated = database.update_mcp_server(server_id, **fields)
        database.audit("integrations.mcp_updated", actor="human", target=str(server_id), detail={"fields": sorted(fields)})
        return {"server": _public_mcp_server(updated)}  # type: ignore[arg-type]

    @app.delete("/api/integrations/mcp/{server_id}")
    async def delete_mcp_server(server_id: int) -> dict[str, Any]:
        if not database.delete_mcp_server(server_id):
            raise HTTPException(status_code=404, detail=f"MCP server not found: {server_id}")
        database.audit("integrations.mcp_deleted", actor="human", target=str(server_id))
        return {"deleted": True, "id": server_id}

    @app.post("/api/integrations/mcp/{server_id}/test")
    async def test_mcp_server(server_id: int) -> dict[str, Any]:
        server = database.get_mcp_server(server_id)
        if server is None:
            raise HTTPException(status_code=404, detail=f"MCP server not found: {server_id}")
        probe = await connector_hub.probe_mcp(_mcp_probe_config(server))
        fields: dict[str, Any] = {
            "health_status": "ok" if probe.get("ok") else "error",
            "last_error": probe.get("error"),
            "last_tested_at": iso(utcnow()),
        }
        if probe.get("ok"):
            fields["tools"] = probe.get("tools") or []
        updated = database.update_mcp_server(server_id, **fields)
        database.audit("integrations.mcp_tested", actor="human", target=str(server_id),
                       detail={"ok": bool(probe.get("ok")), "tools": len(probe.get("tools") or [])})
        return {"server": _public_mcp_server(updated), "probe": probe}  # type: ignore[arg-type]

    @app.put("/api/integrations/mcp/{server_id}/permissions")
    async def update_mcp_permissions(server_id: int, payload: McpPermissionsUpdate) -> dict[str, Any]:
        server = database.get_mcp_server(server_id)
        if server is None:
            raise HTTPException(status_code=404, detail=f"MCP server not found: {server_id}")
        for role, access in payload.permissions.items():
            if role not in registry.roles:
                raise HTTPException(status_code=400, detail=f"Unknown role: {role}")
            if access not in {"none", "read", "write"}:
                raise HTTPException(status_code=400, detail=f"access must be none, read, or write (got {access})")
        if not payload.permissions:
            raise HTTPException(status_code=400, detail="no permissions provided")
        saved = database.set_mcp_permissions(server_id, payload.permissions)
        database.audit("integrations.mcp_permissions_updated", actor="human", target=str(server_id),
                       detail={"roles": sorted(payload.permissions)})
        merged = {name: "read" for name in registry.roles}
        merged.update({role: access for role, access in saved.items() if role in registry.roles})
        return {"server_id": server_id, "permissions": merged}

    @app.get("/api/integrations/mcp/tools/search")
    async def search_mcp_tools(q: str = "", server_id: int | None = None, limit: int = 8) -> dict[str, Any]:
        servers = list(database.list_mcp_servers())
        internal = InternalMCP(database)
        servers.append({
            "id": 0,
            "name": "forgecorp-internal",
            "transport": "http",
            "enabled": True,
            "tools": internal.list_tools(),
        })
        return connector_hub.search_tools(servers, q, server_id=server_id, limit=limit)

    @app.get("/api/integrations/skills")
    async def list_skills_endpoint() -> dict[str, Any]:
        return _skills_payload()

    @app.post("/api/integrations/skills/upload", status_code=201)
    async def upload_skill(payload: SkillUploadRequest) -> dict[str, Any]:
        try:
            data = base64.b64decode(payload.content_base64 or "", validate=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="content_base64 is not valid base64") from exc
        if len(data) > skills_store.MAX_ZIP_BYTES:
            raise HTTPException(status_code=400, detail="upload is too large")
        try:
            markdown = skills_store.skill_upload_from_bytes(payload.filename or "SKILL.md", data)
            skill = skills_store.install_skill(
                skills_root, skills_lock_path, markdown, source=f"upload:{payload.filename or 'SKILL.md'}"
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        database.audit("integrations.skill_uploaded", actor="human", target=skill["slug"],
                       detail={"sha256": skill["sha256"][:16]})
        return {"skill": {key: value for key, value in skill.items() if key != "directory"}}

    @app.post("/api/integrations/skills/install", status_code=201)
    async def install_skill_endpoint(payload: SkillInstallRequest) -> dict[str, Any]:
        try:
            markdown, origin = await asyncio.to_thread(skills_store.fetch_skill_markdown, payload.source.strip())
            skill = skills_store.install_skill(
                skills_root, skills_lock_path, markdown, source=origin, agents=payload.agents,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - network failures become 502
            raise HTTPException(status_code=502, detail=f"Skill fetch failed: {exc}") from exc
        database.audit("integrations.skill_installed", actor="human", target=skill["slug"],
                       detail={"sha256": skill["sha256"][:16], "source": origin[:120]})
        return {"skill": {key: value for key, value in skill.items() if key != "directory"}, "origin": origin}

    @app.post("/api/integrations/skills/{name}/update")
    async def update_skill_endpoint(name: str) -> dict[str, Any]:
        try:
            slug = skills_store._safe_slug(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        lock = skills_store.load_lock(skills_lock_path)
        entry = (lock.get("skills") or {}).get(slug)
        if not entry:
            raise HTTPException(status_code=404, detail=f"Skill not tracked in lock file: {slug}")
        source = str(entry.get("source") or "")
        if not source.startswith(("http://", "https://", "git@")) and "/" not in source:
            raise HTTPException(status_code=400, detail="Skill has no remote source to update from")
        try:
            markdown, origin = await asyncio.to_thread(skills_store.fetch_skill_markdown, source)
            skill = skills_store.install_skill(
                skills_root, skills_lock_path, markdown, source=origin, agents=entry.get("installed_agents"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"Skill update failed: {exc}") from exc
        database.audit("integrations.skill_updated", actor="human", target=skill["slug"],
                       detail={"sha256": skill["sha256"][:16]})
        return {"skill": {key: value for key, value in skill.items() if key != "directory"}, "origin": origin}

    @app.delete("/api/integrations/skills/{name}")
    async def delete_skill_endpoint(name: str) -> dict[str, Any]:
        try:
            removed = skills_store.remove_skill(skills_root, skills_lock_path, name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail=f"Skill not found: {name}")
        database.audit("integrations.skill_removed", actor="human", target=name)
        return {"deleted": True, "name": name}


    def _public_connection(connection: dict[str, Any]) -> dict[str, Any]:
        entry = database.get_catalog_item(connection["slug"])
        logo_slug = (entry or {}).get("logo_slug") or connection["slug"]
        tools = connection.get("discovered_tools") or []
        preview = connection.get("credential_preview") or {}
        perms = {name: "read" for name in registry.roles}
        perms.update({role: access for role, access in (connection.get("role_permissions") or {}).items() if role in registry.roles})
        return {
            "slug": connection["slug"],
            "id": connection["slug"],
            "name": connection.get("name") or (entry or {}).get("name") or connection["slug"],
            "category": connection.get("category") or (entry or {}).get("category") or "General",
            "description": (entry or {}).get("description") or "",
            "kind": connection.get("kind") or (entry or {}).get("kind") or "mcp_stdio",
            "auth_type": connection.get("auth_type") or (entry or {}).get("auth_type") or "none",
            "logo_slug": logo_slug,
            "enabled": bool(connection.get("enabled")),
            "status": connection.get("status") or "connected",
            "last_tested_at": connection.get("last_tested_at"),
            "last_error": connection.get("last_error"),
            "tools": tools,
            "tool_count": len(tools),
            "config": preview,
            "config_fields": sorted(preview.keys()),
            "role_permissions": perms,
            "permissions": perms,
            "connected_at": connection.get("created_at"),
            "updated_at": connection.get("updated_at"),
        }

    def _gateway() -> mcp_gateway.UnifiedMCPGateway:
        return mcp_gateway.UnifiedMCPGateway(database, secret_box, registry.roles)

    @app.get("/api/integrations/catalog")
    async def integrations_catalog(
        q: str = "",
        category: str = "",
        kind: str = "",
        auth_type: str = "",
        connected_only: bool = False,
        page: int = 1,
        page_size: int = 24,
    ) -> dict[str, Any]:
        payload = integration_catalog.query_catalog(
            database, q=q, category=category, kind=kind, auth_type=auth_type,
            connected_only=connected_only, page=page, page_size=page_size,
        )
        return {
            "connectors": connector_hub.connector_catalog(database),
            "extensions": connector_hub.scan_extensions(repo),
            "auth_types": ["API Key", "OAuth", "Local stdio", "None"],
            "transports": list(connector_hub.TRANSPORTS),
            **payload,
        }

    @app.post("/api/integrations/catalog/sync")
    async def sync_integrations_catalog() -> dict[str, Any]:
        result = await asyncio.to_thread(catalog_sync.sync_catalog, database)
        database.audit("integrations.catalog_synced", actor="human", target="catalog",
                       detail={"mode": result.get("mode"), "synced": result.get("synced"), "total": result.get("total")})
        return result

    @app.get("/api/integrations/gateway-info")
    async def integrations_gateway_info(request: Request, reveal: bool = False) -> dict[str, Any]:
        row = unified_gateway.ensure_unified_key(database, secret_box)
        masked = row.get("masked_key") or ""
        display_key = unified_gateway.reveal_unified_key(database, secret_box)[0] if reveal else masked
        root = str(request.base_url).rstrip("/")
        return mcp_gateway.gateway_info_payload(
            database, secret_box, root, masked, registry.roles, display_key=display_key,
        )

    @app.post("/api/integrations/connect/{slug}", status_code=201)
    async def connect_catalog_app(slug: str, payload: AppConnectRequest) -> dict[str, Any]:
        clean = slug.strip().lower()
        if not clean or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in clean):
            raise HTTPException(status_code=400, detail="invalid app slug")
        entry = database.get_catalog_item(clean)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Unknown catalog app: {clean}")
        existing_connection = database.get_connection(clean)
        existing_creds = (
            integration_executor.open_credentials(secret_box, str(existing_connection.get("encrypted_credentials") or ""))
            if existing_connection else {}
        )
        incoming = {
            **{str(k): str(v) for k, v in payload.config.items() if str(v).strip()},
            **{str(k): str(v) for k, v in payload.credentials.items() if str(v).strip()},
            **{str(k): str(v) for k, v in payload.env.items() if str(v).strip()},
        }
        credentials = {**existing_creds, **incoming}
        missing = integration_executor.validate_credentials(entry, credentials)
        if missing:
            raise HTTPException(status_code=400, detail=f"Missing required credentials: {', '.join(missing)}")
        discovery = await integration_executor.discover_tools(entry, credentials, live=False)
        tools = discovery.get("tools") or []
        now = iso(utcnow())
        role_permissions = (
            existing_connection.get("role_permissions")
            if existing_connection and existing_connection.get("role_permissions")
            else {name: "read" for name in registry.roles}
        )
        saved = database.upsert_connection(
            clean,
            str(entry.get("name") or clean),
            category=str(entry.get("category") or "General"),
            kind=str(entry.get("kind") or "mcp_stdio"),
            auth_type=str(entry.get("auth_type") or "none"),
            encrypted_credentials=integration_executor.seal_credentials(secret_box, credentials),
            credential_preview=integration_executor.mask_credentials(credentials),
            transport_override={},
            enabled=payload.enabled,
            status="connected" if discovery.get("ok") else "error",
            last_tested_at=now,
            last_error=discovery.get("error"),
            discovered_tools=tools,
            role_permissions=role_permissions,
        )
        database.audit("integrations.app_connected", actor="human", target=clean,
                       detail={"kind": entry.get("kind"), "tools": len(tools), "fields": sorted(credentials.keys())})
        public = _public_connection(saved)  # type: ignore[arg-type]
        return {"connection": public, "connector": public, "discovered_tools": len(tools), "discovery_mode": discovery.get("mode")}

    @app.patch("/api/integrations/connect/{slug}")
    async def patch_catalog_connection(slug: str, payload: AppConnectionPatch) -> dict[str, Any]:
        current = database.get_connection(slug)
        if current is None:
            raise HTTPException(status_code=404, detail=f"App not connected: {slug}")
        fields: dict[str, Any] = {}
        if payload.enabled is not None:
            fields["enabled"] = bool(payload.enabled)
            fields["status"] = "connected" if payload.enabled else "disabled"
        if payload.role_permissions is not None:
            if not payload.role_permissions:
                raise HTTPException(status_code=400, detail="no permissions provided")
            merged = dict(current.get("role_permissions") or {})
            for role, access in payload.role_permissions.items():
                if registry.roles and role not in registry.roles:
                    raise HTTPException(status_code=400, detail=f"Unknown role: {role}")
                if access not in {"none", "read", "write"}:
                    raise HTTPException(status_code=400, detail="access must be none, read, or write")
                merged[role] = access
            fields["role_permissions"] = merged
        saved = database.patch_connection(slug, **fields)
        if saved is None:
            raise HTTPException(status_code=404, detail=f"App not connected: {slug}")
        database.audit("integrations.app_updated", actor="human", target=slug,
                       detail={"fields": sorted(fields.keys())})
        return {"connection": _public_connection(saved), "connector": _public_connection(saved)}

    @app.delete("/api/integrations/connect/{slug}")
    async def disconnect_catalog_connection(slug: str) -> dict[str, Any]:
        if not database.delete_connection(slug):
            raise HTTPException(status_code=404, detail=f"App not connected: {slug}")
        database.audit("integrations.app_disconnected", actor="human", target=slug)
        return {"deleted": True, "slug": slug, "id": slug}

    @app.post("/api/integrations/connect/{slug}/test")
    async def test_catalog_connection(slug: str) -> dict[str, Any]:
        current = database.get_connection(slug)
        if current is None:
            raise HTTPException(status_code=404, detail=f"App not connected: {slug}")
        entry = database.get_catalog_item(slug) or {
            "slug": slug, "name": current.get("name"), "kind": current.get("kind"),
            "auth_type": current.get("auth_type"), "transport_config": {}, "tools_preview": current.get("discovered_tools") or [],
        }
        credentials = integration_executor.open_credentials(secret_box, str(current.get("encrypted_credentials") or ""))
        discovery = await integration_executor.discover_tools(entry, credentials, live=False)
        tools = discovery.get("tools") or current.get("discovered_tools") or []
        now = iso(utcnow())
        saved = database.patch_connection(
            slug, status="connected" if discovery.get("ok") else "error",
            last_tested_at=now, last_error=discovery.get("error"), discovered_tools=tools,
        )
        database.audit("integrations.app_tested", actor="human", target=slug,
                       detail={"ok": bool(discovery.get("ok")), "tools": len(tools)})
        return {
            "ok": bool(discovery.get("ok")),
            "tools": tools,
            "mode": discovery.get("mode"),
            "error": discovery.get("error"),
            "connection": _public_connection(saved or current),
        }

    @app.post("/api/integrations/connect/{slug}/tools/call")
    async def call_catalog_connection_tool(slug: str, payload: ConnectionToolCall) -> dict[str, Any]:
        current = database.get_connection(slug)
        if current is None:
            raise HTTPException(status_code=404, detail=f"App not connected: {slug}")
        gateway = _gateway()
        role = payload.role if payload.role in registry.roles else gateway.default_role(payload.role)
        result = await gateway.call_tool(slug, payload.tool_name, payload.arguments, role=role, agent_name="orx-control-plane")
        return {"slug": slug, "role": role, **result}

    @app.post("/api/integrations/connect/{slug}/permissions")
    async def set_catalog_connection_permissions(slug: str, payload: McpPermissionsUpdate) -> dict[str, Any]:
        return await patch_catalog_connection(slug, AppConnectionPatch(role_permissions=payload.permissions))


    @app.post("/api/integrations/catalog/{connector_id}/connect")
    async def connect_app(connector_id: str, payload: ConnectorConnect) -> dict[str, Any]:
        clean_id = "".join(ch for ch in connector_id if ch.isalnum() or ch in "-_")
        if not clean_id or clean_id != connector_id:
            raise HTTPException(status_code=400, detail="invalid connector id")
        preset = next((item for item in connector_hub.CONNECTOR_CATALOG if item["id"] == clean_id), None)
        if preset is None:
            raise HTTPException(status_code=404, detail=f"Unknown connector: {clean_id}")
        config = {str(key): str(value) for key, value in payload.config.items() if str(value).strip()}
        sealed = _seal_map(config)
        saved = database.upsert_app_connector(
            clean_id, preset["name"], category=preset["category"], auth_type=preset["auth_type"],
            status="connected", enabled=payload.enabled, config=sealed,
        )
        database.audit("integrations.app_connected", actor="human", target=clean_id,
                       detail={"keys": sorted(config.keys())})
        return {
            "connector": {
                "id": saved["connector_id"],
                "name": saved["name"],
                "enabled": saved["enabled"],
                "status": saved["status"],
                "config": connector_hub.mask_config(config),
                "config_fields": sorted(config.keys()),
            }
        }

    @app.patch("/api/integrations/catalog/{connector_id}")
    async def patch_app(connector_id: str, payload: ConnectorPatch) -> dict[str, Any]:
        current = database.get_app_connector(connector_id)
        if current is None:
            raise HTTPException(status_code=404, detail=f"Connector not installed: {connector_id}")
        saved = database.upsert_app_connector(
            connector_id, current["name"], category=current.get("category", "general"),
            auth_type=current.get("auth_type", "none"), status=current.get("status", "connected"),
            enabled=payload.enabled, config=current.get("config") or {},
        )
        database.audit("integrations.app_updated", actor="human", target=connector_id,
                       detail={"enabled": payload.enabled})
        return {"connector": {"id": saved["connector_id"], "name": saved["name"], "enabled": saved["enabled"], "status": saved["status"]}}

    @app.delete("/api/integrations/catalog/{connector_id}")
    async def disconnect_app(connector_id: str) -> dict[str, Any]:
        if not database.delete_app_connector(connector_id):
            raise HTTPException(status_code=404, detail=f"Connector not installed: {connector_id}")
        database.audit("integrations.app_disconnected", actor="human", target=connector_id)
        return {"deleted": True, "id": connector_id}

    # ------------------------------------------------------------ WebSockets
    @app.websocket("/ws/events")
    async def events_websocket(websocket: WebSocket) -> None:
        await manager.connect(websocket)
        pump_task: asyncio.Task[None] | None = None
        try:
            await websocket.send_json({
                "type": "hello",
                "version": __version__,
                "board": _board_summary(database),
            })

            async def pump_audit() -> None:
                known = {row["id"] for row in database.list_audit(limit=100)}
                while True:
                    await asyncio.sleep(1.5)
                    rows = database.list_audit(limit=100)
                    fresh = [row for row in rows if row["id"] not in known]
                    if not fresh:
                        continue
                    known.update(row["id"] for row in fresh)
                    for row in fresh:
                        await websocket.send_json({
                            "type": "audit",
                            "action": row["action"],
                            "actor": row["actor"],
                            "target": row["target"],
                            "detail": redact_secrets(str(row.get("detail") or ""))[:300],
                            "ts": row["ts"],
                        })

            pump_task = asyncio.create_task(pump_audit())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:  # noqa: BLE001 - closed socket
            manager.disconnect(websocket)
        finally:
            if pump_task is not None:
                pump_task.cancel()

    @app.websocket("/ws/boardroom")
    async def boardroom_websocket(websocket: WebSocket) -> None:
        await websocket.accept()
        send_lock = asyncio.Lock()

        async def send_json(payload: dict[str, Any]) -> None:
            async with send_lock:
                try:
                    await websocket.send_json(payload)
                except Exception:  # noqa: BLE001 - client may have disconnected
                    pass

        overrides = app.state.voice_overrides
        stack = select_voice_stack()
        gemini: GeminiLiveClient | None = None
        pcm_buffer = bytearray()

        async def on_room_event(event: Any) -> None:
            await send_json({"type": "boardroom.event", "kind": event.kind, "data": event.data})

        async def on_audio_out(persona: str, output: dict[str, Any]) -> None:
            if output.get("audio"):
                await send_json({
                    "type": "tts.audio",
                    "persona": persona,
                    "audio": output["audio"],
                    "mime": output.get("mime", "audio/pcm"),
                    "sample_rate": output.get("sample_rate", 22050),
                    "engine": output.get("engine"),
                    "audio_bytes": output.get("audio_bytes", 0),
                })

        room = VoiceRoom.from_env(
            roles=registry,
            router=capability_router,
            asr=overrides.get("asr"),
            tts=overrides.get("tts"),
            coordinator=overrides.get("coordinator"),
            settings_getter=_boardroom_settings,
            on_audio=on_audio_out,
            on_event=on_room_event,
        )
        app.state.active_boardroom_room = room
        await send_json({
            "type": "boardroom.hello",
            "stack": stack,
            "personas": [
                {"name": name, "display_name": role.display_name, "persona": role.persona}
                for name, role in registry.roles.items()
            ],
            "participants": _boardroom_participants_payload()["participants"],
            "decisions": list(room.decisions),
            "mode": stack["mode"],
        })

        if stack.get("mode") == "gemini-live" and overrides.get("gemini") is None:
            async def on_transcript(speaker: str, text: str) -> None:
                room.history.append({"role": speaker, "text": text})
                await send_json({"type": "boardroom.transcript", "speaker": speaker, "text": text})

            async def on_gemini_audio(pcm: bytes, rate: int) -> None:
                await send_json({
                    "type": "tts.audio",
                    "persona": "cto",
                    "audio": base64.b64encode(pcm).decode("ascii"),
                    "mime": "audio/pcm",
                    "sample_rate": rate,
                    "engine": "gemini-live",
                    "audio_bytes": len(pcm),
                })

            gemini = GeminiLiveClient(
                on_transcript=on_transcript,
                on_audio=on_gemini_audio,
                on_event=lambda kind, data: send_json({"type": "boardroom.event", "kind": kind, "data": data}),
            )
            try:
                await gemini.connect()
            except Exception as exc:  # noqa: BLE001 - fall back to text/PTT when Live fails
                await send_json({"type": "boardroom.error", "error": f"gemini-live unavailable: {exc}"})
                gemini = None

        try:
            while True:
                message = await websocket.receive()
                msg_type = message.get("type")
                if msg_type == "websocket.disconnect":
                    break
                text_payload = message.get("text")
                bytes_payload = message.get("bytes")
                if bytes_payload:
                    pcm_buffer.extend(bytes_payload)
                    if gemini is not None:
                        await gemini.send_audio(bytes(pcm_buffer))
                        pcm_buffer.clear()
                    continue
                if not text_payload:
                    continue
                try:
                    data = json.loads(text_payload)
                except json.JSONDecodeError:
                    data = {"type": "text", "text": text_payload}
                kind = str(data.get("type", "text"))
                if kind == "ping":
                    await send_json({"type": "pong"})
                elif kind == "reset":
                    room.history.clear()
                    pcm_buffer.clear()
                    await send_json({"type": "boardroom.event", "kind": "room.reset", "data": {}})
                elif kind == "text":
                    text = str(data.get("text", "")).strip()
                    if not text:
                        continue
                    if gemini is not None:
                        await gemini.send_text(text)
                        room.history.append({"role": "human", "text": text})
                        await send_json({"type": "boardroom.event", "kind": "ingress.transcript", "data": {"text": text}})
                    else:
                        await room.ingest_audio(text)
                elif kind == "audio":
                    sample_rate = int(data.get("sample_rate", 16000))
                    if gemini is not None and data.get("data"):
                        pcm = base64.b64decode(data["data"])
                        await gemini.send_audio(pcm, sample_rate=sample_rate)
                        continue
                    if data.get("data"):
                        pcm_buffer.extend(base64.b64decode(data["data"]))
                    if data.get("final") or data.get("data"):
                        pcm = bytes(pcm_buffer)
                        pcm_buffer.clear()
                        if not pcm:
                            continue
                        try:
                            await room.transcribe_and_ingest(pcm, sample_rate=sample_rate)
                        except ASRUnavailable as exc:
                            await send_json({"type": "boardroom.error", "error": str(exc)})
                        except Exception as exc:  # noqa: BLE001 - ASR failures are user-visible
                            await send_json({"type": "boardroom.error", "error": f"ASR failed: {exc}"})
                elif kind == "audio.end":
                    pcm = bytes(pcm_buffer)
                    pcm_buffer.clear()
                    if pcm:
                        try:
                            await room.transcribe_and_ingest(pcm, sample_rate=16000)
                        except Exception as exc:  # noqa: BLE001
                            await send_json({"type": "boardroom.error", "error": f"ASR failed: {exc}"})
                elif kind == "barge_in":
                    await room.barge_in()
                elif kind == "mute_participant":
                    role_name = str(data.get("persona") or "").strip().lower().lstrip("@")
                    room.set_role_muted(role_name, True)
                    await send_json({"type": "boardroom.event", "kind": "participant.state", "data": {"persona": role_name, "status": "muted", "muted": True}})
                elif kind == "unmute_participant":
                    role_name = str(data.get("persona") or "").strip().lower().lstrip("@")
                    room.set_role_muted(role_name, False)
                    await send_json({"type": "boardroom.event", "kind": "participant.state", "data": {"persona": role_name, "status": "idle", "muted": False}})
                elif kind == "end_meeting":
                    transcript = "\n".join(
                        f"Human: {item['text']}" for item in room.history if item.get("role") == "human"
                    ).strip()
                    if not transcript:
                        await send_json({"type": "boardroom.error", "error": "No transcript yet. Speak or type first."})
                        continue
                    try:
                        card = await submit_meeting_async(
                            database,
                            transcript,
                            title=data.get("title"),
                            roles=registry,
                            router=capability_router,
                            use_llm=data.get("use_llm"),
                        )
                    except ValueError as exc:
                        await send_json({"type": "boardroom.error", "error": str(exc)})
                        continue
                    auto_launched = False
                    if _settings().get("auto_launch") and card.get("status") == "pending":
                        result = approve_meeting(database, card["card_id"], approver="auto-launch")
                        auto_launched = True
                        if result.get("created_tasks") and orchestrator is not None:
                            asyncio.create_task(orchestrator.run_ready_tasks())
                        refreshed = database.get_approval_card(card["card_id"])
                        if refreshed is not None:
                            card = refreshed
                        await manager.broadcast({"type": "meeting.approved", "card_id": card["card_id"], "tasks": result.get("created_tasks") or []})
                    await send_json({"type": "boardroom.sprint", "card": card, "auto_launched": auto_launched})
                    await manager.broadcast({"type": "approval_card", "card_id": card["card_id"], "card": card})
                    await alerts.send(
                        "Boardroom sprint compiled",
                        f"{card['title']}: {len(card['plan']['tasks'])} tasks ready for approval.",
                        tags=["robot"],
                    )
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001 - keep the server healthy
            await send_json({"type": "boardroom.error", "error": str(exc)[:200]})
        finally:
            if getattr(app.state, "active_boardroom_room", None) is room:
                app.state.active_boardroom_room = None
            if gemini is not None:
                await gemini.close()
            await room.close()

    # ------------------------------------------- ORX unified MCP gateway (/mcp)
    async def _mcp_sse_stream() -> Any:
        yield f"event: endpoint\ndata: /mcp\n\n"
        while True:
            await asyncio.sleep(15.0)
            yield ": ping\n\n"

    def _mcp_identity(request: Request) -> tuple[str, str, str, list[str]]:
        mode = (request.query_params.get("mode") or "progressive").strip().lower()
        if mode not in {"progressive", "direct"}:
            mode = "progressive"
        apps = [part.strip().lower() for part in (request.query_params.get("apps") or "").split(",") if part.strip()]
        role = (request.headers.get("x-orx-role") or request.query_params.get("role") or "").strip() or None
        explicit = (request.headers.get("x-orx-agent") or "").strip()
        if explicit:
            agent_name = explicit[:80]
        else:
            headers = {key.lower(): value for key, value in request.headers.items()}
            agent_name = provider_catalog.detect_agent_slug(headers)
        return mode, role or "", agent_name, apps

    async def _mcp_post(request: Request) -> Response:
        _check_unified_auth(request)
        mode, role, agent_name, apps = _mcp_identity(request)
        try:
            database.record_agent_connection(agent_name, "mcp")
        except Exception:  # noqa: BLE001 - tracking must not fail an MCP request
            pass
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001 - malformed JSON body
            return JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )
        gateway = _gateway()
        result = await gateway.handle_payload(
            payload, role=role or None, agent_name=agent_name, mode=mode, apps=apps,
        )
        if result is None or result == []:
            return Response(status_code=202)
        accept = request.headers.get("accept", "")
        if "text/event-stream" in accept and "application/json" not in accept:
            body = json.dumps(result, ensure_ascii=False)
            return StreamingResponse(
                iter([f"event: message\ndata: {body}\n\n"]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Mcp-Session-Id": uuid.uuid4().hex},
            )
        return JSONResponse(result, headers={"Mcp-Session-Id": uuid.uuid4().hex})

    @app.post("/mcp")
    async def unified_mcp_post(request: Request) -> Response:
        return await _mcp_post(request)

    @app.post("/messages")
    async def unified_mcp_messages(request: Request) -> Response:
        return await _mcp_post(request)

    @app.get("/mcp")
    async def unified_mcp_get(request: Request) -> Response:
        _check_unified_auth(request)
        return StreamingResponse(
            _mcp_sse_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Mcp-Session-Id": uuid.uuid4().hex},
        )

    # ------------------------------------------------------------------- PWA
    # Serve the built Vite bundle from web/dist with an SPA fallback so client
    # routes and deep links work without any Node runtime on the VPS.
    static_dir = (Path(web_dir) if web_dir else REPO_ROOT / "web" / "dist").resolve()
    if static_dir.exists():
        assets_dir = static_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith(("api/", "ws/", "v1/", "anthropic/", "mcp", "sse", "messages")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (static_dir / full_path).resolve()
            if full_path and candidate.is_relative_to(static_dir) and candidate.is_file():
                return FileResponse(candidate)
            index_file = static_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file)
            raise HTTPException(status_code=404, detail="PWA bundle index.html is missing")
    return app


def main() -> int:  # pragma: no cover - exercised by forgecorp up
    import uvicorn

    load_dotenv()
    host = os.environ.get("FORGECORP_API_HOST", "127.0.0.1")
    port = int(os.environ.get("FORGECORP_API_PORT", "8787"))
    uvicorn.run("forgecorp.interfaces.api:create_app", factory=True, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
