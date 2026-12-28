"""SQLite (WAL) storage layer for ForgeCorp.

The database is the single source of truth for tasks, dependencies, leases,
agent mail, runs, provider cooldowns, and the audit log. Every mutation opens a
short-lived connection with WAL enabled so concurrent workers in separate
threads or processes see a consistent state.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

SCHEMA_VERSION = 6

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    goal_ancestry TEXT NOT NULL DEFAULT '[]',
    parent_id TEXT,
    role TEXT NOT NULL DEFAULT 'backend',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'ready', 'in_progress', 'blocked',
                          'done', 'failed', 'needs_human', 'paused', 'cancelled')),
    priority INTEGER NOT NULL DEFAULT 0,
    acceptance_criteria TEXT NOT NULL DEFAULT '[]',
    branch TEXT,
    base_commit TEXT,
    owner_agent TEXT,
    attempt INTEGER NOT NULL DEFAULT 0,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dependencies (
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, depends_on)
);

CREATE TABLE IF NOT EXISTS file_leases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path_glob TEXT NOT NULL,
    owner_agent TEXT NOT NULL,
    task_id TEXT,
    branch TEXT,
    ttl_seconds INTEGER NOT NULL DEFAULT 1800,
    granted_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'expired', 'released'))
);
CREATE INDEX IF NOT EXISTS idx_file_leases_status ON file_leases(status, expires_at);

CREATE TABLE IF NOT EXISTS agent_mail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    thread_id TEXT,
    task_id TEXT,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_mail_recipient ON agent_mail(recipient, read_at);

CREATE VIRTUAL TABLE IF NOT EXISTS agent_mail_fts USING fts5(
    subject, body, content='agent_mail', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS agent_mail_ai AFTER INSERT ON agent_mail BEGIN
    INSERT INTO agent_mail_fts(rowid, subject, body) VALUES (new.id, new.subject, new.body);
END;
CREATE TRIGGER IF NOT EXISTS agent_mail_ad AFTER DELETE ON agent_mail BEGIN
    INSERT INTO agent_mail_fts(agent_mail_fts, rowid, subject, body)
    VALUES ('delete', old.id, old.subject, old.body);
END;
CREATE TRIGGER IF NOT EXISTS agent_mail_au AFTER UPDATE ON agent_mail BEGIN
    INSERT INTO agent_mail_fts(agent_mail_fts, rowid, subject, body)
    VALUES ('delete', old.id, old.subject, old.body);
    INSERT INTO agent_mail_fts(rowid, subject, body) VALUES (new.id, new.subject, new.body);
END;

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    agent TEXT,
    harness TEXT,
    model TEXT,
    provider TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    exit_code INTEGER,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    contract TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id, started_at);

CREATE TABLE IF NOT EXISTS provider_cooldowns (
    provider_key TEXT PRIMARY KEY,
    channel TEXT,
    provider TEXT,
    model TEXT,
    reason TEXT,
    retry_after_seconds INTEGER,
    cooldown_until TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT,
    action TEXT NOT NULL,
    target TEXT,
    detail TEXT,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playbook_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    rule TEXT NOT NULL,
    tag TEXT NOT NULL DEFAULT 'neutral'
        CHECK (tag IN ('helpful', 'harmful', 'neutral')),
    score INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    source TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (role, rule)
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    task_id TEXT,
    role TEXT,
    harness TEXT,
    log_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events(session_id, id);

CREATE TABLE IF NOT EXISTS approval_cards (
    card_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'chat',
    mode TEXT NOT NULL DEFAULT 'direct',
    role TEXT NOT NULL DEFAULT 'all',
    messages TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Schema v3: provider control plane, MCP hub, connectors.
CREATE TABLE IF NOT EXISTS provider_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    provider_type TEXT NOT NULL DEFAULT 'custom',
    base_url TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 100,
    weight INTEGER NOT NULL DEFAULT 1,
    rotation_strategy TEXT NOT NULL DEFAULT 'priority'
        CHECK (rotation_strategy IN ('round_robin', 'priority', 'random', 'weighted', 'least_latency')),
    model_mapping_json TEXT NOT NULL DEFAULT '{}',
    cooldown_seconds INTEGER NOT NULL DEFAULT 60,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL REFERENCES provider_channels(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    secret_ref TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    health_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (health_status IN ('unknown', 'ok', 'rate_limited', 'error')),
    last_latency_ms INTEGER,
    last_error TEXT,
    cooldown_until TEXT,
    requests_ok INTEGER NOT NULL DEFAULT 0,
    requests_429 INTEGER NOT NULL DEFAULT 0,
    requests_err INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    provider_slug TEXT NOT NULL DEFAULT '',
    custom_base_url TEXT NOT NULL DEFAULT '',
    protocol TEXT NOT NULL DEFAULT '',
    custom_models_json TEXT NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 100,
    weight INTEGER NOT NULL DEFAULT 1,
    rotation_strategy TEXT NOT NULL DEFAULT 'priority',
    status TEXT NOT NULL DEFAULT 'untested',
    last_checked_at TEXT,
    quota_remaining_requests INTEGER,
    quota_remaining_tokens INTEGER,
    quota_reset_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_provider_keys_channel ON provider_keys(channel_id, enabled);

CREATE TABLE IF NOT EXISTS mcp_servers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'stdio'
        CHECK (transport IN ('stdio', 'http', 'sse')),
    command TEXT,
    args_json TEXT NOT NULL DEFAULT '[]',
    url TEXT,
    env_json TEXT NOT NULL DEFAULT '{}',
    headers_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    health_status TEXT NOT NULL DEFAULT 'unknown',
    last_error TEXT,
    tools_json TEXT NOT NULL DEFAULT '[]',
    last_tested_at TEXT,
    created_by TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_role_permissions (
    server_id INTEGER NOT NULL REFERENCES mcp_servers(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    access TEXT NOT NULL DEFAULT 'read'
        CHECK (access IN ('none', 'read', 'write')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (server_id, role)
);

CREATE TABLE IF NOT EXISTS app_connectors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    connector_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general',
    auth_type TEXT NOT NULL DEFAULT 'none',
    status TEXT NOT NULL DEFAULT 'connected',
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Schema v4: ORX unified gateway key and coding-agent connections.
CREATE TABLE IF NOT EXISTS orx_unified_keys (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    encrypted_key TEXT NOT NULL DEFAULT '',
    masked_key TEXT NOT NULL DEFAULT '',
    require_auth_localhost INTEGER NOT NULL DEFAULT 0,
    anthropic_model_aliases_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_connections (
    agent_slug TEXT PRIMARY KEY,
    last_seen_at TEXT,
    request_count INTEGER NOT NULL DEFAULT 0,
    last_model TEXT,
    updated_at TEXT NOT NULL
);

-- Schema v5: deduplicated open-source app/MCP catalog, FTS5 search, MCP connections.
CREATE TABLE IF NOT EXISTS integration_catalog (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Productivity',
    kind TEXT NOT NULL DEFAULT 'mcp_stdio'
        CHECK (kind IN ('mcp_stdio', 'mcp_http', 'rest_spec')),
    auth_type TEXT NOT NULL DEFAULT 'none'
        CHECK (auth_type IN ('none', 'api_key', 'bearer', 'oauth2', 'env_vars')),
    auth_fields_json TEXT NOT NULL DEFAULT '[]',
    transport_config_json TEXT NOT NULL DEFAULT '{}',
    tools_preview_json TEXT NOT NULL DEFAULT '[]',
    source_tags_json TEXT NOT NULL DEFAULT '[]',
    logo_slug TEXT NOT NULL DEFAULT '',
    logo_url TEXT NOT NULL DEFAULT '',
    homepage_url TEXT NOT NULL DEFAULT '',
    docs_url TEXT NOT NULL DEFAULT '',
    featured INTEGER NOT NULL DEFAULT 0,
    popularity_rank INTEGER NOT NULL DEFAULT 9999,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_integration_catalog_category ON integration_catalog(category, kind, featured, popularity_rank);

CREATE VIRTUAL TABLE IF NOT EXISTS integration_catalog_fts USING fts5(
    slug UNINDEXED,
    name,
    description,
    category,
    tools_preview_json,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS integration_connections (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    kind TEXT NOT NULL DEFAULT 'mcp_stdio',
    auth_type TEXT NOT NULL DEFAULT 'none',
    encrypted_credentials TEXT NOT NULL DEFAULT '',
    credential_preview_json TEXT NOT NULL DEFAULT '{}',
    transport_override_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'connected'
        CHECK (status IN ('connected', 'error', 'disabled')),
    last_tested_at TEXT,
    last_error TEXT,
    discovered_tools_json TEXT NOT NULL DEFAULT '[]',
    role_permissions_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_integration_connections_enabled ON integration_connections(enabled, status);

-- Schema v6: AI Employees Hub, org hierarchy, heartbeats, permissions, spend guardrails.
CREATE TABLE IF NOT EXISTS employees (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    department TEXT NOT NULL DEFAULT 'Engineering'
        CHECK (department IN ('Executive', 'Engineering', 'Quality & Security', 'Product & Research', 'Operations')),
    reports_to_id TEXT REFERENCES employees(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'working', 'idle', 'paused', 'budget_capped')),
    provider_slug TEXT NOT NULL DEFAULT 'freellmapi',
    model_id TEXT NOT NULL DEFAULT 'auto:coding-tested',
    soul_md TEXT NOT NULL DEFAULT '',
    heartbeat_md TEXT NOT NULL DEFAULT '',
    heartbeat_cadence TEXT NOT NULL DEFAULT 'on_demand'
        CHECK (heartbeat_cadence IN ('on_demand', '15m', 'hourly', 'daily')),
    last_heartbeat_at TEXT,
    monthly_budget_usd REAL NOT NULL DEFAULT 0.0,
    monthly_token_cap INTEGER NOT NULL DEFAULT 0,
    spent_usd_mtd REAL NOT NULL DEFAULT 0.0,
    tokens_used_mtd INTEGER NOT NULL DEFAULT 0,
    budget_alert_level TEXT NOT NULL DEFAULT 'ok'
        CHECK (budget_alert_level IN ('ok', '50', '75', '90', '100')),
    assigned_skills_json TEXT NOT NULL DEFAULT '[]',
    tool_permissions_json TEXT NOT NULL DEFAULT '{}',
    active_task_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_employees_status ON employees(status, department);
CREATE INDEX IF NOT EXISTS idx_employees_reports_to ON employees(reports_to_id);

CREATE TABLE IF NOT EXISTS employee_spend_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id TEXT NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    provider_slug TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_employee_spend_emp ON employee_spend_events(employee_id, created_at DESC);

CREATE TABLE IF NOT EXISTS company_budget_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    monthly_cap_usd REAL NOT NULL DEFAULT 100.0,
    monthly_token_cap INTEGER NOT NULL DEFAULT 50000000,
    hard_stop_enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@dataclass(slots=True)
class Task:
    id: str
    title: str
    goal: str
    goal_ancestry: list[str]
    parent_id: str | None
    role: str
    status: str
    priority: int
    acceptance_criteria: list[dict[str, Any]]
    branch: str | None
    base_commit: str | None
    owner_agent: str | None
    attempt: int
    lease_expires_at: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Task":
        return cls(
            id=row["id"],
            title=row["title"],
            goal=row["goal"],
            goal_ancestry=json.loads(row["goal_ancestry"]),
            parent_id=row["parent_id"],
            role=row["role"],
            status=row["status"],
            priority=row["priority"],
            acceptance_criteria=json.loads(row["acceptance_criteria"]),
            branch=row["branch"],
            base_commit=row["base_commit"],
            owner_agent=row["owner_agent"],
            attempt=row["attempt"],
            lease_expires_at=row["lease_expires_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


def _glob_to_regex(pattern: str) -> str:
    """Translate a POSIX path glob where '*' does not cross '/'."""
    import re

    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern[index : index + 2] == "**":
                out.append(".*")
                index += 2
                if pattern[index : index + 1] == "/":
                    index += 1
                    out.append("(?:.*/)?")
                continue
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(char))
        index += 1
    return "^" + "".join(out) + "$"


def _path_matches(path: str, pattern: str) -> bool:
    import re

    return re.match(_glob_to_regex(pattern.lstrip("./")), path.lstrip("./")) is not None


def globs_overlap(first: str, second: str) -> bool:
    """Return True when two file globs can match a common path.

    This is intentionally conservative: false positives block a lease and ask
    for a human-safe retry, while false negatives would risk file collisions.
    """
    first_clean, second_clean = first.lstrip("./"), second.lstrip("./")
    if first_clean == second_clean or first_clean in ("*", "**", "**/*") or second_clean in ("*", "**", "**/*"):
        return True

    def wildcard_free(pattern: str) -> str:
        return (
            pattern.replace("**/", "x/")
            .replace("**", "x")
            .replace("*", "x")
            .replace("?", "x")
        )

    # Compare wildcard-free samples with segment-aware glob matching, then
    # compare fixed directory prefixes. Top-level '*.py' must not overlap
    # 'src/main.py' because '*' does not cross '/'.
    a_sample, b_sample = wildcard_free(first_clean), wildcard_free(second_clean)
    if _path_matches(a_sample, second_clean) or _path_matches(b_sample, first_clean):
        return True
    a_prefix = first_clean.split("*")[0].rstrip("/")
    b_prefix = second_clean.split("*")[0].rstrip("/")
    if a_prefix and b_prefix and (a_prefix == b_prefix or a_prefix.startswith(b_prefix + "/") or b_prefix.startswith(a_prefix + "/")):
        return True
    return False


class Database:
    """Thin, thread-safe SQLite wrapper with WAL semantics."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")

    def init_schema(self) -> None:
        with self._lock, self.connect() as conn:
            self._migrate_feature_tables(conn)
            conn.executescript(_SCHEMA)
            self._migrate_task_statuses(conn)
            self._migrate_v4_feature_columns(conn)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _migrate_v4_feature_columns(self, conn: sqlite3.Connection) -> None:
        """Upgrade v3 provider tables in place to schema v4 without data loss."""
        channel_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='provider_channels'"
        ).fetchone()
        channel_sql = (channel_sql_row["sql"] if channel_sql_row else "") or ""
        if channel_sql_row is not None and "'weighted'" not in channel_sql:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """CREATE TABLE provider_channels_v4 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        provider_type TEXT NOT NULL DEFAULT 'custom',
                        base_url TEXT NOT NULL DEFAULT '',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        priority INTEGER NOT NULL DEFAULT 100,
                        weight INTEGER NOT NULL DEFAULT 1,
                        rotation_strategy TEXT NOT NULL DEFAULT 'priority'
                            CHECK (rotation_strategy IN ('round_robin', 'priority', 'random', 'weighted', 'least_latency')),
                        model_mapping_json TEXT NOT NULL DEFAULT '{}',
                        cooldown_seconds INTEGER NOT NULL DEFAULT 60,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )"""
                )
                columns = (
                    "id, name, provider_type, base_url, enabled, priority, weight, "
                    "rotation_strategy, model_mapping_json, cooldown_seconds, created_at, updated_at"
                )
                conn.execute(
                    f"INSERT INTO provider_channels_v4 ({columns}) SELECT {columns} FROM provider_channels"
                )
                conn.execute("DROP TABLE provider_channels")
                conn.execute("ALTER TABLE provider_channels_v4 RENAME TO provider_channels")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.execute("PRAGMA foreign_keys=ON")
        key_columns = {item["name"] for item in conn.execute("PRAGMA table_info(provider_keys)")}
        additions = {
            "provider_slug": "TEXT NOT NULL DEFAULT ''",
            "custom_base_url": "TEXT NOT NULL DEFAULT ''",
            "protocol": "TEXT NOT NULL DEFAULT ''",
            "custom_models_json": "TEXT NOT NULL DEFAULT '[]'",
            "priority": "INTEGER NOT NULL DEFAULT 100",
            "weight": "INTEGER NOT NULL DEFAULT 1",
            "rotation_strategy": "TEXT NOT NULL DEFAULT 'priority'",
            "status": "TEXT NOT NULL DEFAULT 'untested'",
            "last_checked_at": "TEXT",
            "quota_remaining_requests": "INTEGER",
            "quota_remaining_tokens": "INTEGER",
            "quota_reset_at": "TEXT",
        }
        for column, ddl in additions.items():
            if column in key_columns:
                continue
            conn.execute(f"ALTER TABLE provider_keys ADD COLUMN {column} {ddl}")
        conn.execute(
            """UPDATE provider_keys SET provider_slug = (
                   SELECT provider_type FROM provider_channels c WHERE c.id = provider_keys.channel_id
               ) WHERE provider_slug = ''"""
        )
        conn.execute(
            """UPDATE provider_keys SET status = CASE
                   WHEN enabled = 0 THEN 'disabled'
                   WHEN health_status = 'ok' THEN 'healthy'
                   WHEN health_status = 'rate_limited' THEN 'cooling'
                   WHEN health_status = 'error' THEN 'error'
                   ELSE 'untested' END
               WHERE status = 'untested' AND health_status != 'unknown'"""
        )
        conn.execute(
            "UPDATE provider_channels SET name = 'Local Model Pool' WHERE provider_type = 'freellmapi' AND name = 'FreeLLMAPI Gateway'"
        )
    def _migrate_feature_tables(self, conn: sqlite3.Connection) -> None:
        """Rebuild v3 feature tables when an incompatible pre-release shape exists.

        Older development builds created these tables with TEXT ids and different
        columns. Drop them child-first so the v3 schema can be created cleanly.
        """
        expected = {
            "provider_channels": {
                "id", "name", "provider_type", "base_url", "enabled", "priority", "weight",
                "rotation_strategy", "model_mapping_json", "cooldown_seconds", "created_at", "updated_at",
            },
            "provider_keys": {
                "id", "channel_id", "label", "secret_ref", "enabled", "health_status", "last_latency_ms",
                "last_error", "cooldown_until", "requests_ok", "requests_429", "requests_err", "last_used_at",
                "created_at", "updated_at",
            },
            "mcp_servers": {
                "id", "name", "transport", "command", "args_json", "url", "env_json", "headers_json",
                "enabled", "health_status", "last_error", "tools_json", "last_tested_at", "created_by",
                "created_at", "updated_at",
            },
            "mcp_role_permissions": {"server_id", "role", "access", "updated_at"},
            "app_connectors": {
                "id", "connector_id", "name", "category", "auth_type", "status", "enabled",
                "config_json", "created_at", "updated_at",
            },
        }
        for table in ("mcp_role_permissions", "mcp_servers", "app_connectors", "provider_keys", "provider_channels"):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            if row is None:
                continue
            columns = {item["name"]: item["type"].upper() for item in conn.execute(f"PRAGMA table_info({table})")}
            incompatible = bool(expected[table] - set(columns))
            if "id" in columns and columns.get("id") != "INTEGER":
                incompatible = True
            if column_type := columns.get("channel_id"):
                if column_type != "INTEGER":
                    incompatible = True
            if column_type := columns.get("server_id"):
                if column_type != "INTEGER":
                    incompatible = True
            if incompatible:
                conn.execute(f"DROP TABLE IF EXISTS {table}")

    def _migrate_task_statuses(self, conn: sqlite3.Connection) -> None:
        """Expand the legacy tasks.status CHECK constraint in place (v1 -> v2)."""
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone()
        if row is None or "'paused'" in (row["sql"] or ""):
            return
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """CREATE TABLE tasks_v2 (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    goal_ancestry TEXT NOT NULL DEFAULT '[]',
                    parent_id TEXT,
                    role TEXT NOT NULL DEFAULT 'backend',
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'ready', 'in_progress', 'blocked',
                                          'done', 'failed', 'needs_human', 'paused', 'cancelled')),
                    priority INTEGER NOT NULL DEFAULT 0,
                    acceptance_criteria TEXT NOT NULL DEFAULT '[]',
                    branch TEXT,
                    base_commit TEXT,
                    owner_agent TEXT,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    lease_expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            columns = (
                "id, title, goal, goal_ancestry, parent_id, role, status, priority, "
                "acceptance_criteria, branch, base_commit, owner_agent, attempt, "
                "lease_expires_at, created_at, updated_at"
            )
            conn.execute(f"INSERT INTO tasks_v2 ({columns}) SELECT {columns} FROM tasks")
            conn.execute("DROP TABLE tasks")
            conn.execute("ALTER TABLE tasks_v2 RENAME TO tasks")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")

    # ------------------------------------------------------------------ tasks
    def add_task(
        self,
        task_id: str,
        title: str,
        goal: str,
        *,
        role: str = "backend",
        goal_ancestry: Sequence[str] | None = None,
        parent_id: str | None = None,
        priority: int = 0,
        acceptance_criteria: Sequence[dict[str, Any]] | None = None,
        branch: str | None = None,
        base_commit: str | None = None,
        status: str = "ready",
    ) -> Task:
        now = iso(utcnow())
        ancestry = list(goal_ancestry or ([parent_id] if parent_id else []))
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO tasks (id, title, goal, goal_ancestry, parent_id, role,
                       status, priority, acceptance_criteria, branch, base_commit,
                       created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    title,
                    goal,
                    json.dumps(ancestry, ensure_ascii=False),
                    parent_id,
                    role,
                    status,
                    priority,
                    json.dumps(list(acceptance_criteria or []), ensure_ascii=False),
                    branch,
                    base_commit,
                    now,
                    now,
                ),
            )
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> Task:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return Task.from_row(row)

    def list_tasks(self, status: str | None = None) -> list[Task]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY priority DESC, created_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY priority DESC, created_at ASC"
                ).fetchall()
        return [Task.from_row(row) for row in rows]

    def add_dependency(self, task_id: str, depends_on: str) -> None:
        with self.transaction() as conn:
            self._assert_no_cycle(conn, task_id, depends_on)
            conn.execute(
                "INSERT OR IGNORE INTO dependencies (task_id, depends_on) VALUES (?, ?)",
                (task_id, depends_on),
            )
            pending = conn.execute(
                """SELECT COUNT(*) AS c FROM dependencies d
                   JOIN tasks t ON t.id = d.depends_on
                   WHERE d.task_id = ? AND t.status != 'done'""",
                (task_id,),
            ).fetchone()["c"]
            if pending:
                conn.execute(
                    "UPDATE tasks SET status = 'blocked', updated_at = ? WHERE id = ? AND status = 'ready'",
                    (iso(utcnow()), task_id),
                )

    def _assert_no_cycle(self, conn: sqlite3.Connection, task_id: str, depends_on: str) -> None:
        if task_id == depends_on:
            raise ValueError("A task cannot depend on itself")
        # Adding task -> depends_on creates a cycle if task is reachable from depends_on.
        seen: set[str] = set()
        stack = [depends_on]
        while stack:
            current = stack.pop()
            if current == task_id:
                raise ValueError(f"Dependency cycle detected: {task_id} -> {depends_on}")
            if current in seen:
                continue
            seen.add(current)
            stack.extend(
                row["depends_on"]
                for row in conn.execute(
                    "SELECT depends_on FROM dependencies WHERE task_id = ?", (current,)
                ).fetchall()
            )

    def dependencies_of(self, task_id: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT depends_on FROM dependencies WHERE task_id = ? ORDER BY depends_on",
                (task_id,),
            ).fetchall()
        return [row["depends_on"] for row in rows]

    def ready_tasks(self) -> list[Task]:
        """Unblocked leaf tasks ordered by priority (beads-style ready queue)."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT t.* FROM tasks t
                   WHERE t.status IN ('ready', 'pending')
                     AND NOT EXISTS (
                         SELECT 1 FROM dependencies d
                         JOIN tasks dep ON dep.id = d.depends_on
                         WHERE d.task_id = t.id AND dep.status != 'done'
                     )
                   ORDER BY t.priority DESC, t.created_at ASC"""
            ).fetchall()
        return [Task.from_row(row) for row in rows]

    def refresh_blocked_tasks(self) -> list[str]:
        """Promote blocked tasks whose dependencies are all done."""
        now = iso(utcnow())
        promoted: list[str] = []
        with self.transaction() as conn:
            rows = conn.execute(
                """SELECT t.id FROM tasks t
                   WHERE t.status = 'blocked'
                     AND NOT EXISTS (
                         SELECT 1 FROM dependencies d
                         JOIN tasks dep ON dep.id = d.depends_on
                         WHERE d.task_id = t.id AND dep.status != 'done'
                     )"""
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE tasks SET status = 'ready', updated_at = ? WHERE id = ?",
                    (now, row["id"]),
                )
                promoted.append(row["id"])
        return promoted

    def claim_task(self, task_id: str, agent: str, lease_seconds: int = 1800) -> bool:
        """Atomically check out a task. Only one caller can win."""
        now = utcnow()
        expires = iso(now + timedelta(seconds=lease_seconds))
        with self.transaction() as conn:
            cursor = conn.execute(
                """UPDATE tasks
                   SET status = 'in_progress', owner_agent = ?, attempt = attempt + 1,
                       lease_expires_at = ?, updated_at = ?
                   WHERE id = ? AND status IN ('ready', 'pending')
                     AND NOT EXISTS (
                         SELECT 1 FROM dependencies d
                         JOIN tasks dep ON dep.id = d.depends_on
                         WHERE d.task_id = tasks.id AND dep.status != 'done'
                     )""",
                (agent, expires, iso(now), task_id),
            )
            return cursor.rowcount == 1

    def finish_task(self, task_id: str, status: str = "done") -> None:
        if status not in {"done", "failed", "needs_human", "ready", "blocked", "paused", "cancelled"}:
            raise ValueError(f"Unsupported task status: {status}")
        with self.transaction() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, iso(utcnow()), task_id),
            )
        self.refresh_blocked_tasks()

    def control_task(self, task_id: str, action: str) -> Task:
        """Apply a human task control: pause, resume/retry, or cancel."""
        if action not in {"pause", "retry", "cancel"}:
            raise ValueError(f"Unsupported task action: {action}")
        with self.transaction() as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            current = row["status"]
            if action == "pause":
                if current not in {"pending", "ready", "blocked"}:
                    raise ValueError(f"Cannot pause a task in status '{current}'")
                target = "paused"
            elif action == "cancel":
                if current in {"done", "cancelled"}:
                    raise ValueError(f"Cannot cancel a task in status '{current}'")
                target = "cancelled"
            else:
                if current not in {"paused", "cancelled", "failed", "needs_human", "blocked"}:
                    raise ValueError(f"Cannot retry a task in status '{current}'")
                target = "ready"
            conn.execute(
                """UPDATE tasks SET status = ?, owner_agent = NULL, lease_expires_at = NULL,
                       updated_at = ? WHERE id = ?""",
                (target, iso(utcnow()), task_id),
            )
        if action == "retry":
            self.refresh_blocked_tasks()
        return self.get_task(task_id)

    # ------------------------------------------------------------ file leases
    def acquire_lease(
        self,
        path_glob: str,
        owner_agent: str,
        *,
        task_id: str | None = None,
        branch: str | None = None,
        ttl_seconds: int = 1800,
        now: datetime | None = None,
    ) -> int | None:
        """Grant an advisory lease or return None when another agent holds it."""
        current = now or utcnow()
        expires_dt = current + timedelta(seconds=ttl_seconds)
        with self.transaction() as conn:
            conn.execute(
                "UPDATE file_leases SET status = 'expired' WHERE status = 'active' AND expires_at <= ?",
                (iso(current),),
            )
            active = conn.execute(
                "SELECT * FROM file_leases WHERE status = 'active' AND owner_agent != ?",
                (owner_agent,),
            ).fetchall()
            for row in active:
                if globs_overlap(path_glob, row["path_glob"]):
                    return None
            # Re-acquiring the same glob renews the existing lease instead of
            # creating a duplicate row for the same owner.
            own = conn.execute(
                "SELECT * FROM file_leases WHERE status = 'active' AND owner_agent = ? AND path_glob = ?",
                (owner_agent, path_glob),
            ).fetchone()
            if own is not None:
                conn.execute(
                    """UPDATE file_leases SET ttl_seconds = ?, granted_at = ?, expires_at = ?,
                           task_id = COALESCE(?, task_id), branch = COALESCE(?, branch)
                       WHERE id = ?""",
                    (ttl_seconds, iso(current), iso(expires_dt), task_id, branch, own["id"]),
                )
                return int(own["id"])
            cursor = conn.execute(
                """INSERT INTO file_leases
                   (path_glob, owner_agent, task_id, branch, ttl_seconds,
                    granted_at, expires_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
                (
                    path_glob,
                    owner_agent,
                    task_id,
                    branch,
                    ttl_seconds,
                    iso(current),
                    iso(expires_dt),
                ),
            )
            return int(cursor.lastrowid)

    def active_leases(self, *, owner_agent: str | None = None, task_id: str | None = None,
                      now: datetime | None = None) -> list[dict[str, Any]]:
        current = now or utcnow()
        query = "SELECT * FROM file_leases WHERE status = 'active' AND expires_at > ?"
        params: list[Any] = [iso(current)]
        if owner_agent:
            query += " AND owner_agent = ?"
            params.append(owner_agent)
        if task_id:
            query += " AND task_id = ?"
            params.append(task_id)
        query += " ORDER BY id"
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def expire_leases(self, now: datetime | None = None) -> int:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE file_leases SET status = 'expired' WHERE status = 'active' AND expires_at <= ?",
                (iso(now or utcnow()),),
            )
            return cursor.rowcount

    def release_lease(self, lease_id: int) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute(
                "UPDATE file_leases SET status = 'released' WHERE id = ? AND status = 'active'",
                (lease_id,),
            )
            return cursor.rowcount == 1

    def check_lease_conflict(self, path: str, owner_agent: str, now: datetime | None = None) -> list[dict[str, Any]]:
        """Pre-commit guard: return active leases by others that cover a path."""
        current = now or utcnow()
        conflicts: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute(
                "UPDATE file_leases SET status = 'expired' WHERE status = 'active' AND expires_at <= ?",
                (iso(current),),
            )
            rows = conn.execute(
                "SELECT * FROM file_leases WHERE status = 'active' AND owner_agent != ?",
                (owner_agent,),
            ).fetchall()
        clean_path = path.lstrip("./")
        for row in rows:
            if globs_overlap(row["path_glob"], clean_path) and fnmatch.fnmatch(clean_path, row["path_glob"]):
                conflicts.append(dict(row))
        return conflicts

    # -------------------------------------------------------------- agent mail
    @staticmethod
    def _address(value: str) -> str:
        """Canonical mailbox address: role names are case-insensitive and @-free."""
        return value.strip().lstrip("@").strip().lower()

    def send_mail(
        self,
        sender: str,
        recipient: str,
        subject: str,
        body: str,
        *,
        thread_id: str | None = None,
        task_id: str | None = None,
    ) -> int:
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO agent_mail (sender, recipient, subject, body, thread_id, task_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (sender, self._address(recipient), subject, body, thread_id, task_id, iso(utcnow())),
            )
            return int(cursor.lastrowid)

    def fetch_inbox(self, recipient: str, *, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM agent_mail WHERE recipient = ?"
        params: list[Any] = [self._address(recipient)]
        if unread_only:
            query += " AND read_at IS NULL"
        query += " ORDER BY id ASC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def mark_mail_read(self, mail_id: int) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE agent_mail SET read_at = ? WHERE id = ? AND read_at IS NULL",
                (iso(utcnow()), mail_id),
            )

    def search_mail(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT m.* FROM agent_mail_fts f
                   JOIN agent_mail m ON m.id = f.rowid
                   WHERE agent_mail_fts MATCH ?
                   ORDER BY bm25(agent_mail_fts) LIMIT ?""",
                (query, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------- runs
    def record_run(self, task_id: str, *, agent: str | None = None, harness: str | None = None,
                   model: str | None = None, provider: str | None = None,
                   contract: dict[str, Any] | None = None) -> int:
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO runs (task_id, agent, harness, model, provider, status, started_at, contract)
                   VALUES (?, ?, ?, ?, ?, 'running', ?, ?)""",
                (
                    task_id,
                    agent,
                    harness,
                    model,
                    provider,
                    iso(utcnow()),
                    json.dumps(contract, ensure_ascii=False) if contract is not None else None,
                ),
            )
            return int(cursor.lastrowid)

    def finish_run(self, run_id: int, *, status: str, exit_code: int | None = None,
                   error: str | None = None, tokens_in: int = 0, tokens_out: int = 0) -> None:
        with self.transaction() as conn:
            conn.execute(
                """UPDATE runs SET status = ?, finished_at = ?, exit_code = ?, error = ?,
                       tokens_in = ?, tokens_out = ? WHERE id = ?""",
                (status, iso(utcnow()), exit_code, error, tokens_in, tokens_out, run_id),
            )

    def list_runs(self, task_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if task_id:
                rows = conn.execute("SELECT * FROM runs WHERE task_id = ? ORDER BY id", (task_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM runs ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------- cooldowns
    def get_cooldown(self, provider_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM provider_cooldowns WHERE provider_key = ?", (provider_key,)
            ).fetchone()
        return dict(row) if row else None

    def set_cooldown(
        self,
        provider_key: str,
        *,
        cooldown_until: datetime,
        retry_after_seconds: int | None = None,
        channel: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        reason: str | None = None,
    ) -> datetime:
        """Store a cooldown without ever shortening an authoritative one."""
        until = parse_iso(iso(cooldown_until.astimezone(timezone.utc)))
        now = iso(utcnow())
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM provider_cooldowns WHERE provider_key = ?", (provider_key,)
            ).fetchone()
            if existing is not None:
                existing_until = parse_iso(existing["cooldown_until"])
                if existing_until >= until:
                    return existing_until
            conn.execute(
                """INSERT INTO provider_cooldowns
                   (provider_key, channel, provider, model, reason, retry_after_seconds,
                    cooldown_until, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(provider_key) DO UPDATE SET
                       channel=excluded.channel, provider=excluded.provider, model=excluded.model,
                       reason=excluded.reason, retry_after_seconds=excluded.retry_after_seconds,
                       cooldown_until=excluded.cooldown_until, updated_at=excluded.updated_at""",
                (
                    provider_key,
                    channel,
                    provider,
                    model,
                    reason,
                    retry_after_seconds,
                    iso(until),
                    now,
                ),
            )
            return until

    def is_cooled_down(self, provider_key: str, now: datetime | None = None) -> bool:
        row = self.get_cooldown(provider_key)
        if not row:
            return False
        return parse_iso(row["cooldown_until"]) > (now or utcnow())

    # -------------------------------------------------------------- audit log
    def audit(self, action: str, *, actor: str | None = None, target: str | None = None,
              detail: dict[str, Any] | str | None = None) -> int:
        ts = iso(utcnow())
        detail_text = detail if isinstance(detail, str) or detail is None else json.dumps(detail, ensure_ascii=False, sort_keys=True)
        with self.transaction() as conn:
            last = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = last["hash"] if last else "GENESIS"
            payload = json.dumps(
                {"ts": ts, "actor": actor, "action": action, "target": target, "detail": detail_text, "prev": prev_hash},
                ensure_ascii=False,
                sort_keys=True,
            )
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            cursor = conn.execute(
                """INSERT INTO audit_log (ts, actor, action, target, detail, prev_hash, hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (ts, actor, action, target, detail_text, prev_hash, digest),
            )
            return int(cursor.lastrowid)

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def verify_audit_chain(self) -> bool:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY id ASC").fetchall()
        prev = "GENESIS"
        for row in rows:
            payload = json.dumps(
                {"ts": row["ts"], "actor": row["actor"], "action": row["action"],
                 "target": row["target"], "detail": row["detail"], "prev": prev},
                ensure_ascii=False,
                sort_keys=True,
            )
            expected = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if row["prev_hash"] != prev or row["hash"] != expected:
                return False
            prev = row["hash"]
        return True

    # ---------------------------------------------------- sessions (Layer 3)
    def create_session(self, session_id: str, *, task_id: str | None = None, role: str | None = None,
                       harness: str | None = None, log_path: str | None = None) -> None:
        now = iso(utcnow())
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO sessions (session_id, task_id, role, harness, log_path, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (session_id, task_id, role, harness, log_path, now, now),
            )

    def append_session_event(self, session_id: str, kind: str, payload: dict[str, Any] | str) -> int:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        with self.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO session_events (session_id, ts, kind, payload) VALUES (?, ?, ?, ?)",
                (session_id, iso(utcnow()), kind, text),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE session_id = ?", (iso(utcnow()), session_id)
            )
            return int(cursor.lastrowid)

    def session_events(self, session_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM session_events WHERE session_id = ? ORDER BY id ASC", (session_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------- approval cards
    def save_approval_card(self, card_id: str, title: str, payload: dict[str, Any],
                           status: str = "pending") -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO approval_cards (card_id, title, payload, status, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (card_id, title, json.dumps(payload, ensure_ascii=False), status, iso(utcnow())),
            )

    @staticmethod
    def _card_row(row: sqlite3.Row) -> dict[str, Any]:
        card = dict(row)
        card["payload"] = json.loads(card["payload"])
        card["plan"] = card["payload"]
        return card

    def get_approval_card(self, card_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM approval_cards WHERE card_id = ?", (card_id,)).fetchone()
        return self._card_row(row) if row else None

    def list_approval_cards(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM approval_cards WHERE status = ? ORDER BY created_at ASC", (status,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM approval_cards ORDER BY created_at ASC").fetchall()
        return [self._card_row(row) for row in rows]

    def decide_approval_card(self, card_id: str, status: str, decided_by: str) -> bool:
        if status not in {"approved", "rejected"}:
            raise ValueError(f"Unsupported card decision: {status}")
        with self.transaction() as conn:
            cursor = conn.execute(
                """UPDATE approval_cards SET status = ?, decided_at = ?, decided_by = ?
                   WHERE card_id = ? AND status = 'pending'""",
                (status, iso(utcnow()), decided_by, card_id),
            )
            return cursor.rowcount == 1

    # ---------------------------------------------------------------- threads
    @staticmethod
    def _thread_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["messages"] = json.loads(item.get("messages") or "[]")
        item["message_count"] = len(item["messages"])
        return item

    def create_thread(self, thread_id: str, title: str, *, kind: str = "chat",
                      mode: str = "direct", role: str = "all") -> dict[str, Any]:
        now = iso(utcnow())
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO threads (id, title, kind, mode, role, messages, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, '[]', ?, ?)""",
                (thread_id, title, kind, mode, role, now, now),
            )
        return self.get_thread(thread_id)

    def list_threads(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM threads ORDER BY updated_at DESC").fetchall()
        return [self._thread_row(row) for row in rows]

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
        if row is None:
            raise KeyError(thread_id)
        return self._thread_row(row)

    def update_thread(self, thread_id: str, *, title: str | None = None,
                      messages: list[dict[str, Any]] | None = None,
                      kind: str | None = None, mode: str | None = None,
                      role: str | None = None) -> dict[str, Any]:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
            if row is None:
                raise KeyError(thread_id)
            conn.execute(
                """UPDATE threads SET title = ?, kind = ?, mode = ?, role = ?, messages = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    title if title is not None else row["title"],
                    kind if kind is not None else row["kind"],
                    mode if mode is not None else row["mode"],
                    role if role is not None else row["role"],
                    json.dumps(messages, ensure_ascii=False) if messages is not None else row["messages"],
                    iso(utcnow()),
                    thread_id,
                ),
            )
        return self.get_thread(thread_id)

    def delete_thread(self, thread_id: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
            return cursor.rowcount == 1

    # --------------------------------------------------------------- settings
    def get_settings(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def set_settings(self, values: dict[str, Any]) -> dict[str, str]:
        now = iso(utcnow())
        with self.transaction() as conn:
            for key, value in values.items():
                conn.execute(
                    """INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )
        return self.get_settings()

    # ------------------------------------------------------- provider channels
    @staticmethod
    def _channel_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        try:
            item["model_mapping"] = json.loads(item.get("model_mapping_json") or "{}")
        except (TypeError, ValueError):
            item["model_mapping"] = {}
        return item

    def list_provider_channels(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM provider_channels ORDER BY priority ASC, id ASC"
            ).fetchall()
        return [self._channel_row(row) for row in rows]

    def get_provider_channel(self, channel_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM provider_channels WHERE id = ?", (channel_id,)).fetchone()
        return self._channel_row(row) if row else None

    def find_provider_channel(self, provider_type: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM provider_channels WHERE provider_type = ? AND enabled = 1 "
                "ORDER BY priority ASC, id ASC LIMIT 1",
                (provider_type,),
            ).fetchone()
        return self._channel_row(row) if row else None

    def create_provider_channel(
        self,
        name: str,
        provider_type: str,
        *,
        base_url: str = "",
        enabled: bool = True,
        priority: int = 100,
        weight: int = 1,
        rotation_strategy: str = "priority",
        model_mapping: dict[str, str] | None = None,
        cooldown_seconds: int = 60,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO provider_channels
                   (name, provider_type, base_url, enabled, priority, weight, rotation_strategy,
                    model_mapping_json, cooldown_seconds, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    name, provider_type, base_url, int(bool(enabled)), priority, weight,
                    rotation_strategy, json.dumps(model_mapping or {}, ensure_ascii=False),
                    cooldown_seconds, now, now,
                ),
            )
            channel_id = int(cursor.lastrowid)
        return self.get_provider_channel(channel_id)  # type: ignore[return-value]

    def update_provider_channel(self, channel_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "name", "provider_type", "base_url", "enabled", "priority", "weight",
            "rotation_strategy", "model_mapping", "cooldown_seconds",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed or value is None:
                continue
            if key == "enabled":
                value = int(bool(value))
            elif key == "model_mapping":
                key, value = "model_mapping_json", json.dumps(value, ensure_ascii=False)
            updates[key] = value
        if not updates:
            return self.get_provider_channel(channel_id)
        updates["updated_at"] = iso(utcnow())
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE provider_channels SET {columns} WHERE id = ?",
                (*updates.values(), channel_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_provider_channel(channel_id)

    def delete_provider_channel(self, channel_id: int) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM provider_channels WHERE id = ?", (channel_id,))
            return cursor.rowcount == 1

    # ----------------------------------------------------------- provider keys
    @staticmethod
    def _key_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        try:
            item["custom_models"] = json.loads(item.get("custom_models_json") or "[]")
        except (TypeError, ValueError):
            item["custom_models"] = []
        if not item.get("provider_slug"):
            item["provider_slug"] = ""
        return item

    def list_provider_keys(self, channel_id: int | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if channel_id is None:
                rows = conn.execute("SELECT * FROM provider_keys ORDER BY id ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM provider_keys WHERE channel_id = ? ORDER BY id ASC", (channel_id,)
                ).fetchall()
        return [self._key_row(row) for row in rows]

    def get_provider_key(self, key_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM provider_keys WHERE id = ?", (key_id,)).fetchone()
        return self._key_row(row) if row else None

    def create_provider_key(
        self,
        channel_id: int,
        label: str,
        secret_ref: str,
        *,
        enabled: bool = True,
        provider_slug: str = "",
        custom_base_url: str = "",
        protocol: str = "",
        custom_models: Sequence[str] | None = None,
        priority: int = 100,
        weight: int = 1,
        rotation_strategy: str = "priority",
        status: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            channel = conn.execute(
                "SELECT id, provider_type FROM provider_channels WHERE id = ?", (channel_id,)
            ).fetchone()
            if channel is None:
                return None
            if not provider_slug:
                provider_slug = str(channel["provider_type"])
        now = iso(utcnow())
        initial_status = status or ("untested" if enabled else "disabled")
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO provider_keys
                   (channel_id, label, secret_ref, enabled, created_at, updated_at,
                    provider_slug, custom_base_url, protocol, custom_models_json,
                    priority, weight, rotation_strategy, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    channel_id, label, secret_ref, int(bool(enabled)), now, now,
                    provider_slug, custom_base_url, protocol,
                    json.dumps(list(custom_models or []), ensure_ascii=False),
                    priority, max(1, weight), rotation_strategy, initial_status,
                ),
            )
            key_id = int(cursor.lastrowid)
        return self.get_provider_key(key_id)

    def update_provider_key(self, key_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "label", "secret_ref", "enabled", "health_status", "last_latency_ms",
            "last_error", "cooldown_until", "last_used_at", "provider_slug",
            "custom_base_url", "protocol", "custom_models_json", "priority",
            "weight", "rotation_strategy", "status", "last_checked_at",
            "quota_remaining_requests", "quota_remaining_tokens", "quota_reset_at",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "enabled" and value is not None:
                value = int(bool(value))
            elif key == "custom_models" and value is not None:
                key, value = "custom_models_json", json.dumps(list(value), ensure_ascii=False)
            elif key == "custom_models_json" and not isinstance(value, str):
                value = json.dumps(list(value or []), ensure_ascii=False)
            updates[key] = value
        if not updates:
            return self.get_provider_key(key_id)
        updates["updated_at"] = iso(utcnow())
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE provider_keys SET {columns} WHERE id = ?",
                (*updates.values(), key_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_provider_key(key_id)

    def record_key_outcome(
        self,
        key_id: int,
        *,
        ok: bool,
        status_code: int | None = None,
        latency_ms: int | None = None,
        error: str | None = None,
        cooldown_until: datetime | None = None,
        rate_limited: bool = False,
        quota: dict[str, Any] | None = None,
    ) -> None:
        now = utcnow()
        quota = quota or {}
        quota_sql = ""
        quota_values: list[Any] = []
        if "remaining_requests" in quota:
            quota_sql += ", quota_remaining_requests = ?"
            quota_values.append(quota.get("remaining_requests"))
        if "remaining_tokens" in quota:
            quota_sql += ", quota_remaining_tokens = ?"
            quota_values.append(quota.get("remaining_tokens"))
        if "reset_at" in quota:
            quota_sql += ", quota_reset_at = ?"
            quota_values.append(quota.get("reset_at"))
        with self.transaction() as conn:
            if ok:
                conn.execute(
                    """UPDATE provider_keys
                       SET health_status = 'ok', status = 'healthy', last_latency_ms = ?, last_error = NULL,
                           cooldown_until = NULL, requests_ok = requests_ok + 1,
                           last_used_at = ?, last_checked_at = ?, updated_at = ?"""
                    + quota_sql
                    + " WHERE id = ?",
                    (latency_ms, iso(now), iso(now), iso(now), *quota_values, key_id),
                )
            elif rate_limited:
                conn.execute(
                    """UPDATE provider_keys
                       SET health_status = 'rate_limited', status = 'cooling', last_latency_ms = ?, last_error = ?,
                           cooldown_until = ?, requests_429 = requests_429 + 1,
                           last_used_at = ?, last_checked_at = ?, updated_at = ?"""
                    + quota_sql
                    + " WHERE id = ?",
                    (
                        latency_ms,
                        error or f"http_{status_code}",
                        iso(cooldown_until) if cooldown_until else None,
                        iso(now),
                        iso(now),
                        iso(now),
                        *quota_values,
                        key_id,
                    ),
                )
            else:
                conn.execute(
                    """UPDATE provider_keys
                       SET health_status = 'error', status = 'error', last_latency_ms = ?, last_error = ?,
                           requests_err = requests_err + 1, last_used_at = ?, last_checked_at = ?, updated_at = ?"""
                    + quota_sql
                    + " WHERE id = ?",
                    (latency_ms, (error or f"http_{status_code}")[:300], iso(now), iso(now), iso(now), *quota_values, key_id),
                )

    def delete_provider_key(self, key_id: int) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM provider_keys WHERE id = ?", (key_id,))
            return cursor.rowcount == 1

    # --------------------------------------------------------------- MCP hub
    @staticmethod
    def _mcp_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        for key in ("args_json", "env_json", "headers_json", "tools_json"):
            fallback = "[]" if key in {"args_json", "tools_json"} else "{}"
            try:
                item[key.removesuffix("_json")] = json.loads(item.get(key) or fallback)
            except (TypeError, ValueError):
                item[key.removesuffix("_json")] = [] if fallback == "[]" else {}
        return item

    def list_mcp_servers(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM mcp_servers ORDER BY id ASC").fetchall()
            items = [self._mcp_row(row) for row in rows]
            for item in items:
                perms = conn.execute(
                    "SELECT role, access FROM mcp_role_permissions WHERE server_id = ?", (item["id"],)
                ).fetchall()
                item["permissions"] = {row["role"]: row["access"] for row in perms}
        return items

    def get_mcp_server(self, server_id: int) -> dict[str, Any] | None:
        item = next((srv for srv in self.list_mcp_servers() if srv["id"] == server_id), None)
        return item

    def create_mcp_server(
        self,
        name: str,
        transport: str,
        *,
        command: str | None = None,
        args: list[str] | None = None,
        url: str | None = None,
        env: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        enabled: bool = True,
        tools: list[dict[str, Any]] | None = None,
        health_status: str = "unknown",
        last_error: str | None = None,
        created_by: str = "local",
    ) -> dict[str, Any]:
        now = iso(utcnow())
        with self.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO mcp_servers
                   (name, transport, command, args_json, url, env_json, headers_json, enabled,
                    health_status, last_error, tools_json, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    name, transport, command, json.dumps(args or [], ensure_ascii=False), url,
                    json.dumps(env or {}, ensure_ascii=False),
                    json.dumps(headers or {}, ensure_ascii=False), int(bool(enabled)),
                    health_status, last_error, json.dumps(tools or [], ensure_ascii=False),
                    created_by, now, now,
                ),
            )
            server_id = int(cursor.lastrowid)
        return self.get_mcp_server(server_id)  # type: ignore[return-value]

    def update_mcp_server(self, server_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "name", "transport", "command", "args", "url", "env", "headers", "enabled",
            "health_status", "last_error", "tools", "last_tested_at",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "enabled" and value is not None:
                value = int(bool(value))
            elif key in {"args", "env", "headers", "tools"} and value is not None:
                key, value = f"{key}_json", json.dumps(value, ensure_ascii=False)
            updates[key] = value
        if not updates:
            return self.get_mcp_server(server_id)
        updates["updated_at"] = iso(utcnow())
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE mcp_servers SET {columns} WHERE id = ?", (*updates.values(), server_id)
            )
            if cursor.rowcount == 0:
                return None
        return self.get_mcp_server(server_id)

    def delete_mcp_server(self, server_id: int) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,))
            return cursor.rowcount == 1

    def set_mcp_permissions(self, server_id: int, permissions: dict[str, str]) -> dict[str, str]:
        now = iso(utcnow())
        with self.transaction() as conn:
            for role, access in permissions.items():
                conn.execute(
                    """INSERT INTO mcp_role_permissions (server_id, role, access, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(server_id, role) DO UPDATE SET
                           access = excluded.access, updated_at = excluded.updated_at""",
                    (server_id, role, access, now),
                )
            rows = conn.execute(
                "SELECT role, access FROM mcp_role_permissions WHERE server_id = ?", (server_id,)
            ).fetchall()
        return {row["role"]: row["access"] for row in rows}

    # -------------------------------------------------------- app connectors
    @staticmethod
    def _connector_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        try:
            item["config"] = json.loads(item.get("config_json") or "{}")
        except (TypeError, ValueError):
            item["config"] = {}
        return item

    def list_app_connectors(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM app_connectors ORDER BY id ASC").fetchall()
        return [self._connector_row(row) for row in rows]

    def get_app_connector(self, connector_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM app_connectors WHERE connector_id = ?", (connector_id,)
            ).fetchone()
        return self._connector_row(row) if row else None

    def upsert_app_connector(
        self,
        connector_id: str,
        name: str,
        *,
        category: str = "general",
        auth_type: str = "none",
        status: str = "connected",
        enabled: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO app_connectors
                   (connector_id, name, category, auth_type, status, enabled, config_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(connector_id) DO UPDATE SET
                       name = excluded.name, category = excluded.category, auth_type = excluded.auth_type,
                       status = excluded.status, enabled = excluded.enabled,
                       config_json = excluded.config_json, updated_at = excluded.updated_at""",
                (
                    connector_id, name, category, auth_type, status, int(bool(enabled)),
                    json.dumps(config or {}, ensure_ascii=False), now, now,
                ),
            )
        return self.get_app_connector(connector_id)  # type: ignore[return-value]

    def delete_app_connector(self, connector_id: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM app_connectors WHERE connector_id = ?", (connector_id,))
            return cursor.rowcount == 1

    # ------------------------------------------------- ORX unified gateway key
    def get_unified_key_row(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM orx_unified_keys WHERE id = 1").fetchone()
        if row is None:
            return None
        item = dict(row)
        item["require_auth_localhost"] = bool(item.get("require_auth_localhost"))
        try:
            item["anthropic_aliases"] = json.loads(item.get("anthropic_model_aliases_json") or "{}")
        except (TypeError, ValueError):
            item["anthropic_aliases"] = {}
        return item

    def save_unified_key_row(
        self,
        *,
        encrypted_key: str,
        masked_key: str,
        require_auth_localhost: bool = False,
        anthropic_aliases: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        existing = self.get_unified_key_row()
        aliases = anthropic_aliases if anthropic_aliases is not None else (existing or {}).get("anthropic_aliases") or {}
        created = (existing or {}).get("created_at") or now
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO orx_unified_keys
                   (id, encrypted_key, masked_key, require_auth_localhost,
                    anthropic_model_aliases_json, created_at, updated_at)
                   VALUES (1, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       encrypted_key = excluded.encrypted_key,
                       masked_key = excluded.masked_key,
                       require_auth_localhost = excluded.require_auth_localhost,
                       anthropic_model_aliases_json = excluded.anthropic_model_aliases_json,
                       updated_at = excluded.updated_at""",
                (
                    encrypted_key,
                    masked_key,
                    int(bool(require_auth_localhost)),
                    json.dumps(aliases, ensure_ascii=False),
                    created,
                    now,
                ),
            )
        return self.get_unified_key_row()  # type: ignore[return-value]

    def patch_unified_key_row(
        self,
        *,
        require_auth_localhost: bool | None = None,
        anthropic_aliases: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_unified_key_row()
        if existing is None:
            return None
        updates: dict[str, Any] = {"updated_at": iso(utcnow())}
        if require_auth_localhost is not None:
            updates["require_auth_localhost"] = int(bool(require_auth_localhost))
        if anthropic_aliases is not None:
            updates["anthropic_model_aliases_json"] = json.dumps(anthropic_aliases, ensure_ascii=False)
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE orx_unified_keys SET {columns} WHERE id = 1",
                (*updates.values(),),
            )
        return self.get_unified_key_row()

    # --------------------------------------------------- agent connections
    def record_agent_connection(self, agent_slug: str, model: str | None = None) -> None:
        slug = (agent_slug or "generic-openai").strip()[:60] or "generic-openai"
        now = iso(utcnow())
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO agent_connections (agent_slug, last_seen_at, request_count, last_model, updated_at)
                   VALUES (?, ?, 1, ?, ?)
                   ON CONFLICT(agent_slug) DO UPDATE SET
                       last_seen_at = excluded.last_seen_at,
                       request_count = agent_connections.request_count + 1,
                       last_model = COALESCE(excluded.last_model, agent_connections.last_model),
                       updated_at = excluded.updated_at""",
                (slug, now, model, now),
            )

    def list_agent_connections(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM agent_connections ORDER BY last_seen_at DESC").fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------ app catalog (v5, FTS5)
    @staticmethod
    def _catalog_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for column, fallback in (
            ("auth_fields", "[]"), ("transport_config", "{}"), ("tools_preview", "[]"), ("source_tags", "[]"),
        ):
            raw = item.get(f"{column}_json")
            try:
                item[column] = json.loads(raw) if raw else json.loads(fallback)
            except (TypeError, ValueError):
                item[column] = json.loads(fallback)
        item["featured"] = bool(item.get("featured"))
        item["popularity_rank"] = int(item.get("popularity_rank") or 9999)
        return item

    def count_catalog(self) -> int:
        with self.connect() as conn:
            return int(conn.execute("SELECT COUNT(*) AS c FROM integration_catalog").fetchone()["c"])

    def get_catalog_item(self, slug: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM integration_catalog WHERE slug = ?", (slug,)).fetchone()
        return self._catalog_row(row) if row else None

    def upsert_catalog_items(self, items: list[dict[str, Any]]) -> int:
        """Insert or update catalog rows and keep the FTS5 index in sync."""
        now = iso(utcnow())
        saved = 0
        with self.transaction() as conn:
            for item in items:
                slug = str(item.get("slug") or "").strip().lower()
                if not slug:
                    continue
                name = str(item.get("name") or slug)[:160]
                description = str(item.get("description") or "")[:900]
                category = str(item.get("category") or "Productivity")[:60]
                kind = str(item.get("kind") or "mcp_stdio")
                if kind not in {"mcp_stdio", "mcp_http", "rest_spec"}:
                    kind = "mcp_stdio"
                auth_type = str(item.get("auth_type") or "none")
                if auth_type not in {"none", "api_key", "bearer", "oauth2", "env_vars"}:
                    auth_type = "api_key"
                auth_fields = item.get("auth_fields") or []
                transport_config = item.get("transport_config") or {}
                tools_preview = item.get("tools_preview") or []
                source_tags = item.get("source_tags") or []
                tools_text = " ".join(
                    str(tool.get("name") if isinstance(tool, dict) else tool) for tool in tools_preview
                )
                conn.execute(
                    """INSERT INTO integration_catalog
                       (slug, name, description, category, kind, auth_type, auth_fields_json,
                        transport_config_json, tools_preview_json, source_tags_json, logo_slug,
                        logo_url, homepage_url, docs_url, featured, popularity_rank, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(slug) DO UPDATE SET
                         name = excluded.name, description = excluded.description,
                         category = excluded.category, kind = excluded.kind, auth_type = excluded.auth_type,
                         auth_fields_json = excluded.auth_fields_json,
                         transport_config_json = excluded.transport_config_json,
                         tools_preview_json = excluded.tools_preview_json,
                         source_tags_json = excluded.source_tags_json, logo_slug = excluded.logo_slug,
                         logo_url = excluded.logo_url, homepage_url = excluded.homepage_url,
                         docs_url = excluded.docs_url, featured = excluded.featured,
                         popularity_rank = excluded.popularity_rank, updated_at = excluded.updated_at""",
                    (
                        slug, name, description, category, kind, auth_type,
                        json.dumps(auth_fields, ensure_ascii=False),
                        json.dumps(transport_config, ensure_ascii=False),
                        json.dumps(tools_preview, ensure_ascii=False),
                        json.dumps(list(source_tags), ensure_ascii=False),
                        str(item.get("logo_slug") or slug)[:120],
                        str(item.get("logo_url") or "")[:500],
                        str(item.get("homepage_url") or "")[:500],
                        str(item.get("docs_url") or "")[:500],
                        int(bool(item.get("featured"))),
                        int(item.get("popularity_rank") or 9999),
                        now,
                    ),
                )
                conn.execute("DELETE FROM integration_catalog_fts WHERE slug = ?", (slug,))
                conn.execute(
                    "INSERT INTO integration_catalog_fts (slug, name, description, category, tools_preview_json) VALUES (?, ?, ?, ?, ?)",
                    (slug, name, description, category, tools_text),
                )
                saved += 1
        return saved

    def rebuild_catalog_fts(self) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM integration_catalog_fts")
            rows = conn.execute("SELECT slug, name, description, category, tools_preview_json FROM integration_catalog").fetchall()
            for row in rows:
                try:
                    tools = json.loads(row["tools_preview_json"] or "[]")
                except (TypeError, ValueError):
                    tools = []
                tools_text = " ".join(str(tool.get("name") if isinstance(tool, dict) else tool) for tool in tools)
                conn.execute(
                    "INSERT INTO integration_catalog_fts (slug, name, description, category, tools_preview_json) VALUES (?, ?, ?, ?, ?)",
                    (row["slug"], row["name"], row["description"], row["category"], tools_text),
                )

    # ------------------------------------------------ MCP app connections (v5)
    @staticmethod
    def _connection_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item.get("enabled"))
        for column, fallback in (
            ("credential_preview", "{}"), ("transport_override", "{}"),
            ("discovered_tools", "[]"), ("role_permissions", "{}"),
        ):
            raw = item.get(f"{column}_json")
            try:
                item[column] = json.loads(raw) if raw else json.loads(fallback)
            except (TypeError, ValueError):
                item[column] = json.loads(fallback)
        return item

    def list_connections(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM integration_connections ORDER BY name COLLATE NOCASE ASC").fetchall()
        return [self._connection_row(row) for row in rows]

    def get_connection(self, slug: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM integration_connections WHERE slug = ?", (slug,)).fetchone()
        return self._connection_row(row) if row else None

    def upsert_connection(
        self,
        slug: str,
        name: str,
        *,
        category: str = "General",
        kind: str = "mcp_stdio",
        auth_type: str = "none",
        encrypted_credentials: str = "",
        credential_preview: dict[str, Any] | None = None,
        transport_override: dict[str, Any] | None = None,
        enabled: bool = True,
        status: str = "connected",
        last_tested_at: str | None = None,
        last_error: str | None = None,
        discovered_tools: list[dict[str, Any]] | None = None,
        role_permissions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        existing = self.get_connection(slug) or {}
        perms = role_permissions if role_permissions is not None else existing.get("role_permissions") or {}
        tools = discovered_tools if discovered_tools is not None else existing.get("discovered_tools") or []
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO integration_connections
                   (slug, name, category, kind, auth_type, encrypted_credentials, credential_preview_json,
                    transport_override_json, enabled, status, last_tested_at, last_error,
                    discovered_tools_json, role_permissions_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(slug) DO UPDATE SET
                     name = excluded.name, category = excluded.category, kind = excluded.kind,
                     auth_type = excluded.auth_type, encrypted_credentials = excluded.encrypted_credentials,
                     credential_preview_json = excluded.credential_preview_json,
                     transport_override_json = excluded.transport_override_json,
                     enabled = excluded.enabled, status = excluded.status,
                     last_tested_at = excluded.last_tested_at, last_error = excluded.last_error,
                     discovered_tools_json = excluded.discovered_tools_json,
                     role_permissions_json = excluded.role_permissions_json, updated_at = excluded.updated_at""",
                (
                    slug, name[:160], category[:60], kind, auth_type,
                    encrypted_credentials,
                    json.dumps(credential_preview or {}, ensure_ascii=False),
                    json.dumps(transport_override or {}, ensure_ascii=False),
                    int(bool(enabled)), status, last_tested_at, last_error,
                    json.dumps(tools, ensure_ascii=False),
                    json.dumps(perms, ensure_ascii=False),
                    existing.get("created_at") or now, now,
                ),
            )
        return self.get_connection(slug)  # type: ignore[return-value]

    def patch_connection(self, slug: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "enabled", "status", "last_tested_at", "last_error", "discovered_tools",
            "role_permissions", "encrypted_credentials", "credential_preview",
            "transport_override", "name", "category", "kind", "auth_type",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "enabled" and value is not None:
                value = int(bool(value))
            elif key == "discovered_tools":
                key, value = "discovered_tools_json", json.dumps(value if isinstance(value, list) else [], ensure_ascii=False)
            elif key in {"role_permissions", "credential_preview", "transport_override"}:
                key, value = f"{key}_json", json.dumps(value if isinstance(value, dict) else {}, ensure_ascii=False)
            updates[key] = value
        if not updates:
            return self.get_connection(slug)
        updates["updated_at"] = iso(utcnow())
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE integration_connections SET {columns} WHERE slug = ?", (*updates.values(), slug)
            )
            if cursor.rowcount == 0:
                return None
        return self.get_connection(slug)

    def delete_connection(self, slug: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM integration_connections WHERE slug = ?", (slug,))
            return cursor.rowcount == 1

    # ------------------------------------------------- employees (schema v6)
    @staticmethod
    def _employee_from_row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            skills = json.loads(row["assigned_skills_json"] or "[]")
            if not isinstance(skills, list):
                skills = []
        except (TypeError, ValueError):
            skills = []
        try:
            perms = json.loads(row["tool_permissions_json"] or "{}")
            if not isinstance(perms, dict):
                perms = {}
        except (TypeError, ValueError):
            perms = {}
        return {
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "title": row["title"],
            "department": row["department"],
            "reports_to_id": row["reports_to_id"],
            "status": row["status"],
            "provider_slug": row["provider_slug"],
            "model_id": row["model_id"],
            "soul_md": row["soul_md"],
            "heartbeat_md": row["heartbeat_md"],
            "heartbeat_cadence": row["heartbeat_cadence"],
            "last_heartbeat_at": row["last_heartbeat_at"],
            "monthly_budget_usd": float(row["monthly_budget_usd"] or 0.0),
            "monthly_token_cap": int(row["monthly_token_cap"] or 0),
            "spent_usd_mtd": float(row["spent_usd_mtd"] or 0.0),
            "tokens_used_mtd": int(row["tokens_used_mtd"] or 0),
            "budget_alert_level": row["budget_alert_level"],
            "assigned_skills": [str(s) for s in skills],
            "tool_permissions": {str(k): str(v) for k, v in perms.items()},
            "active_task_id": row["active_task_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _assert_no_org_cycle(
        self,
        conn: sqlite3.Connection,
        employee_id: str,
        reports_to_id: str | None,
    ) -> None:
        if not reports_to_id:
            return
        if reports_to_id == employee_id:
            raise ValueError("An employee cannot report to themselves.")
        exists = conn.execute("SELECT id FROM employees WHERE id = ?", (reports_to_id,)).fetchone()
        if exists is None:
            raise ValueError(f"Manager not found: {reports_to_id}")
        seen: set[str] = {employee_id}
        cursor_id: str | None = reports_to_id
        while cursor_id:
            if cursor_id in seen:
                raise ValueError("Org chart cycle detected in reports_to hierarchy.")
            seen.add(cursor_id)
            row = conn.execute("SELECT reports_to_id FROM employees WHERE id = ?", (cursor_id,)).fetchone()
            cursor_id = row["reports_to_id"] if row is not None else None

    def list_employees(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM employees ORDER BY created_at ASC, name ASC"
            ).fetchall()
        return [self._employee_from_row(row) for row in rows]

    def get_employee(self, employee_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
        return self._employee_from_row(row) if row is not None else None

    def get_employee_by_slug(self, slug: str) -> dict[str, Any] | None:
        normalized = str(slug or "").strip().lstrip("@").lower()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE lower(slug) = ?", (normalized,)).fetchone()
        return self._employee_from_row(row) if row is not None else None

    def create_employee(
        self,
        *,
        employee_id: str,
        slug: str,
        name: str,
        title: str,
        department: str = "Engineering",
        reports_to_id: str | None = None,
        status: str = "active",
        provider_slug: str = "freellmapi",
        model_id: str = "auto:coding-tested",
        soul_md: str = "",
        heartbeat_md: str = "",
        heartbeat_cadence: str = "on_demand",
        monthly_budget_usd: float = 0.0,
        monthly_token_cap: int = 0,
        assigned_skills: list[str] | None = None,
        tool_permissions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        clean_slug = str(slug or "").strip().lstrip("@").lower()
        with self.transaction() as conn:
            if reports_to_id:
                self._assert_no_org_cycle(conn, employee_id, reports_to_id)
            conn.execute(
                """INSERT INTO employees (
                       id, slug, name, title, department, reports_to_id, status,
                       provider_slug, model_id, soul_md, heartbeat_md, heartbeat_cadence,
                       last_heartbeat_at, monthly_budget_usd, monthly_token_cap,
                       spent_usd_mtd, tokens_used_mtd, budget_alert_level,
                       assigned_skills_json, tool_permissions_json, active_task_id,
                       created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0.0, 0, 'ok', ?, ?, NULL, ?, ?)""",
                (
                    employee_id,
                    clean_slug,
                    name.strip()[:120],
                    title.strip()[:140],
                    department,
                    reports_to_id or None,
                    status,
                    provider_slug.strip() or "freellmapi",
                    model_id.strip() or "auto:coding-tested",
                    soul_md,
                    heartbeat_md,
                    heartbeat_cadence,
                    max(0.0, float(monthly_budget_usd or 0.0)),
                    max(0, int(monthly_token_cap or 0)),
                    json.dumps(list(assigned_skills or []), ensure_ascii=False),
                    json.dumps(dict(tool_permissions or {}), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
        return self._employee_from_row(row)  # type: ignore[arg-type]

    def update_employee(self, employee_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "slug", "name", "title", "department", "reports_to_id", "status",
            "provider_slug", "model_id", "soul_md", "heartbeat_md", "heartbeat_cadence",
            "last_heartbeat_at", "monthly_budget_usd", "monthly_token_cap",
            "spent_usd_mtd", "tokens_used_mtd", "budget_alert_level",
            "assigned_skills", "tool_permissions", "active_task_id",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "slug" and value is not None:
                value = str(value).strip().lstrip("@").lower()
            elif key == "reports_to_id":
                value = value or None
            elif key == "monthly_budget_usd" and value is not None:
                value = max(0.0, float(value))
            elif key == "spent_usd_mtd" and value is not None:
                value = max(0.0, float(value))
            elif key in {"monthly_token_cap", "tokens_used_mtd"} and value is not None:
                value = max(0, int(value))
            elif key == "assigned_skills":
                key, value = "assigned_skills_json", json.dumps(list(value or []), ensure_ascii=False)
            elif key == "tool_permissions":
                key, value = "tool_permissions_json", json.dumps(dict(value or {}), ensure_ascii=False)
            updates[key] = value
        if not updates:
            return self.get_employee(employee_id)
        updates["updated_at"] = iso(utcnow())
        with self.transaction() as conn:
            current = conn.execute("SELECT id FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if current is None:
                return None
            if "reports_to_id" in updates:
                self._assert_no_org_cycle(conn, employee_id, updates["reports_to_id"])
            columns = ", ".join(f"{col} = ?" for col in updates)
            conn.execute(
                f"UPDATE employees SET {columns} WHERE id = ?",
                (*updates.values(), employee_id),
            )
            row = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
        return self._employee_from_row(row) if row is not None else None

    def delete_employee(self, employee_id: str) -> bool:
        now = iso(utcnow())
        with self.transaction() as conn:
            row = conn.execute("SELECT active_task_id, slug FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if row is None:
                return False
            if row["active_task_id"]:
                conn.execute(
                    """UPDATE tasks SET owner_agent = NULL, lease_expires_at = NULL,
                       status = CASE WHEN status = 'in_progress' THEN 'ready' ELSE status END,
                       updated_at = ? WHERE id = ?""",
                    (now, row["active_task_id"]),
                )
            cursor = conn.execute("DELETE FROM employees WHERE id = ?", (employee_id,))
            return cursor.rowcount == 1

    def get_company_budget(self) -> dict[str, Any]:
        now = iso(utcnow())
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM company_budget_settings WHERE id = 1").fetchone()
            if row is None:
                conn.execute(
                    """INSERT INTO company_budget_settings (id, monthly_cap_usd, monthly_token_cap, hard_stop_enabled, updated_at)
                       VALUES (1, 100.0, 50000000, 1, ?)""",
                    (now,),
                )
                row = conn.execute("SELECT * FROM company_budget_settings WHERE id = 1").fetchone()
        return {
            "monthly_cap_usd": float(row["monthly_cap_usd"] or 0.0),
            "monthly_token_cap": int(row["monthly_token_cap"] or 0),
            "hard_stop_enabled": bool(row["hard_stop_enabled"]),
            "updated_at": row["updated_at"],
        }

    def update_company_budget(
        self,
        *,
        monthly_cap_usd: float | None = None,
        monthly_token_cap: int | None = None,
        hard_stop_enabled: bool | None = None,
    ) -> dict[str, Any]:
        current = self.get_company_budget()
        cap_usd = max(0.0, float(monthly_cap_usd)) if monthly_cap_usd is not None else current["monthly_cap_usd"]
        cap_tok = max(0, int(monthly_token_cap)) if monthly_token_cap is not None else current["monthly_token_cap"]
        hard_stop = int(bool(hard_stop_enabled)) if hard_stop_enabled is not None else int(current["hard_stop_enabled"])
        now = iso(utcnow())
        with self.transaction() as conn:
            conn.execute(
                """UPDATE company_budget_settings
                   SET monthly_cap_usd = ?, monthly_token_cap = ?, hard_stop_enabled = ?, updated_at = ?
                   WHERE id = 1""",
                (cap_usd, cap_tok, hard_stop, now),
            )
        return self.get_company_budget()

    def sum_company_spend_mtd(self) -> tuple[float, int]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(spent_usd_mtd), 0.0) AS usd, COALESCE(SUM(tokens_used_mtd), 0) AS tok FROM employees"
            ).fetchone()
        return float(row["usd"] or 0.0), int(row["tok"] or 0)

    def record_employee_spend_event(
        self,
        employee_id: str,
        *,
        provider_slug: str = "",
        model_id: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        estimated_usd: float = 0.0,
    ) -> dict[str, Any]:
        now = iso(utcnow())
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        usd = max(0.0, float(estimated_usd or 0.0))
        with self.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO employee_spend_events
                   (employee_id, provider_slug, model_id, prompt_tokens, completion_tokens, estimated_usd, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (employee_id, provider_slug, model_id, pt, ct, usd, now),
            )
            conn.execute(
                """UPDATE employees
                   SET spent_usd_mtd = spent_usd_mtd + ?, tokens_used_mtd = tokens_used_mtd + ?, updated_at = ?
                   WHERE id = ?""",
                (usd, pt + ct, now, employee_id),
            )
            event_id = int(cur.lastrowid)
        return {
            "id": event_id,
            "employee_id": employee_id,
            "provider_slug": provider_slug,
            "model_id": model_id,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "estimated_usd": usd,
            "created_at": now,
        }

    def list_employee_spend_events(self, employee_id: str, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 30), 200))
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id, employee_id, provider_slug, model_id, prompt_tokens, completion_tokens, estimated_usd, created_at
                   FROM employee_spend_events
                   WHERE employee_id = ?
                   ORDER BY id DESC
                   LIMIT ?""",
                (employee_id, safe_limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def checkout_task_for_employee(
        self,
        employee_id: str,
        task_id: str,
        *,
        lease_seconds: int = 1800,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """Atomically claim a task for an employee inside one BEGIN IMMEDIATE transaction."""
        now = utcnow()
        now_str = iso(now)
        expires = iso(now + timedelta(seconds=max(60, int(lease_seconds))))
        with self.transaction() as conn:
            emp = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
            if emp is None:
                return False, "not_found", None
            if emp["status"] in {"paused", "budget_capped"}:
                return False, "employee_inactive", None
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if task is None:
                return False, "not_found", None
            other_holder = conn.execute(
                "SELECT id FROM employees WHERE active_task_id = ? AND id != ?",
                (task_id, employee_id),
            ).fetchone()
            if other_holder is not None:
                return False, "conflict", None
            if task["status"] == "in_progress" and task["owner_agent"] and task["owner_agent"] != emp["slug"]:
                return False, "conflict", None
            cursor = conn.execute(
                """UPDATE tasks
                   SET status = 'in_progress', owner_agent = ?, attempt = attempt + 1,
                       lease_expires_at = ?, updated_at = ?
                   WHERE id = ? AND (status IN ('ready', 'pending') OR (status = 'in_progress' AND (owner_agent IS NULL OR owner_agent = ?)))""",
                (emp["slug"], expires, now_str, task_id, emp["slug"]),
            )
            if cursor.rowcount != 1:
                return False, "conflict", None
            conn.execute(
                "UPDATE employees SET active_task_id = ?, status = 'working', updated_at = ? WHERE id = ?",
                (task_id, now_str, employee_id),
            )
            updated_task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return True, "checked_out", {
            "id": updated_task["id"],
            "title": updated_task["title"],
            "goal": updated_task["goal"],
            "role": updated_task["role"],
            "status": updated_task["status"],
            "owner_agent": updated_task["owner_agent"],
            "attempt": updated_task["attempt"],
            "lease_expires_at": updated_task["lease_expires_at"],
            "updated_at": updated_task["updated_at"],
        }
