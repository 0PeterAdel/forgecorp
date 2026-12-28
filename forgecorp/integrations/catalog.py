"""Catalog normalization, canonical deduplication, FTS5 queries, and seeding.

All functions use only SQLite (FTS5 + WAL) and Python's standard library.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SEED_PATH = Path(__file__).resolve().parent / "data" / "catalog_seed.json"

CATEGORY_ORDER = [
    "Dev & Git",
    "Databases",
    "Communication",
    "Productivity",
    "Cloud & Infra",
    "Design",
    "CRM & Sales",
    "Search & Browser",
    "Analytics",
    "AI & Data",
]

CATEGORY_ALIASES = {
    "developer": "Dev & Git",
    "dev": "Dev & Git",
    "development": "Dev & Git",
    "devops": "Dev & Git",
    "git": "Dev & Git",
    "database": "Databases",
    "databases": "Databases",
    "data": "Databases",
    "communication": "Communication",
    "chat": "Communication",
    "email": "Communication",
    "messaging": "Communication",
    "productivity": "Productivity",
    "knowledge": "Productivity",
    "calendar": "Productivity",
    "notes": "Productivity",
    "cloud": "Cloud & Infra",
    "infra": "Cloud & Infra",
    "infrastructure": "Cloud & Infra",
    "hosting": "Cloud & Infra",
    "design": "Design",
    "crm": "CRM & Sales",
    "sales": "CRM & Sales",
    "marketing": "CRM & Sales",
    "commerce": "CRM & Sales",
    "search": "Search & Browser",
    "browser": "Search & Browser",
    "web": "Search & Browser",
    "automation": "Search & Browser",
    "analytics": "Analytics",
    "monitoring": "Analytics",
    "observability": "Analytics",
    "ai": "AI & Data",
    "data science": "AI & Data",
    "machine learning": "AI & Data",
    "local": "Productivity",
    "general": "Productivity",
    "other": "Productivity",
}

# Known merged aliases (registry names / repo ids -> canonical slug).
ALIASES = {
    "github-mcp": "github",
    "github-mcp-server": "github",
    "server-github": "github",
    "piece-github": "github",
    "githubserver": "github",
    "gitlab-mcp": "gitlab",
    "notion-mcp": "notion",
    "notion-mcp-server": "notion",
    "slack-mcp": "slack",
    "linear-mcp": "linear",
    "postgres-mcp": "postgresql",
    "postgres": "postgresql",
    "sqlite-mcp": "sqlite",
    "redis-mcp": "redis",
    "mongodb-mcp": "mongodb",
    "playwright-mcp": "playwright",
    "puppeteer-mcp": "puppeteer",
    "brave-search": "brave-search",
    "bravesearch": "brave-search",
    "context7-mcp": "context7",
    "filesystem-mcp": "filesystem",
    "memory-mcp": "memory",
    "sequential-thinking": "sequential-thinking",
    "huggingface": "huggingface",
    "hugging-face": "huggingface",
    "google-drive": "google-drive",
    "googledrive": "google-drive",
    "google-calendar": "google-calendar",
    "googlecalendar": "google-calendar",
    "google-sheets": "google-sheets",
    "googlesheets": "google-sheets",
    "gmail-mcp": "gmail",
    "aws": "aws",
    "amazon-web-services": "aws",
    "k8s": "kubernetes",
    "mongo": "mongodb",
    "pg": "postgresql",
}

_PREFIXES = ("piece-", "mcp-server-", "server-", "mcp-", "app-")
_SUFFIXES = ("-mcp-server", "-mcp", "-server", "-piece", "-connector")


def normalize_category(value: str | None) -> str:
    text = (value or "").strip().lower()
    if text in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[text]
    for key, mapped in CATEGORY_ALIASES.items():
        if key in text:
            return mapped
    return "Productivity"


def canonical_slug(raw: str, *, name: str | None = None) -> str:
    """Normalize names, registry ids, and domains into one canonical slug."""
    text = (raw or "").strip().lower()
    if "://" in text:
        text = re.sub(r"^[a-z]+://", "", text)
    if "/" in text:
        # Registry ids look like io.github.owner/server-name.
        text = text.rstrip("/").split("/")[-1]
    if "." in text and "/" not in text:
        # Domain-style names: take the meaningful label.
        parts = [part for part in text.split(".") if part not in {"com", "io", "dev", "ai", "app", "org", "net", "www"}]
        text = parts[-1] if parts else text
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    for prefix in _PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix) + 1:
            text = text[len(prefix):]
    for suffix in _SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix) + 1:
            text = text[: -len(suffix)]
    text = ALIASES.get(text, text)
    if not text and name:
        text = canonical_slug(name)
    return text[:80] or "app"


def _tool_names(tools: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tool in tools or []:
        if isinstance(tool, str):
            result.append({"name": tool, "description": "", "inputSchema": {"type": "object", "properties": {}}})
        elif isinstance(tool, dict) and tool.get("name"):
            result.append({
                "name": str(tool["name"]),
                "description": str(tool.get("description") or ""),
                "inputSchema": tool.get("inputSchema") or tool.get("input_schema") or {"type": "object", "properties": {}},
            })
    return result


def merge_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate entries by canonical slug and keep the richest transport metadata."""
    kind_rank = {"rest_spec": 0, "mcp_stdio": 1, "mcp_http": 2}
    source_rank = {"curated": 0, "aci-apache2": 1, "activepieces": 2, "mcp-registry": 3}
    merged: dict[str, dict[str, Any]] = {}

    def best_source_tags(tags: Any) -> list[str]:
        seen: list[str] = []
        for tag in tags or []:
            if tag and tag not in seen:
                seen.append(str(tag))
        return seen

    for raw in entries:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or raw.get("title") or raw.get("slug") or "").strip()
        source_slug = str(raw.get("slug") or raw.get("id") or name)
        slug = canonical_slug(source_slug, name=name)
        if not slug:
            continue
        tags = best_source_tags(raw.get("source_tags") or [])
        clean = {
            "slug": slug,
            "name": name[:120] or slug.replace("-", " ").title(),
            "description": str(raw.get("description") or "").strip()[:900],
            "category": normalize_category(str(raw.get("category") or "")),
            "kind": str(raw.get("kind") or "mcp_stdio") if str(raw.get("kind") or "") in kind_rank else "mcp_stdio",
            "auth_type": str(raw.get("auth_type") or "none") if str(raw.get("auth_type") or "none") in {"none", "api_key", "bearer", "oauth2", "env_vars"} else "api_key",
            "auth_fields": raw.get("auth_fields") or [],
            "transport_config": raw.get("transport_config") or {},
            "tools_preview": _tool_names(raw.get("tools_preview") or []),
            "source_tags": tags,
            "logo_slug": str(raw.get("logo_slug") or slug),
            "logo_url": str(raw.get("logo_url") or ""),
            "homepage_url": str(raw.get("homepage_url") or ""),
            "docs_url": str(raw.get("docs_url") or ""),
            "featured": bool(raw.get("featured")),
            "popularity_rank": int(raw.get("popularity_rank") or 9999),
        }
        current = merged.get(slug)
        if current is None:
            merged[slug] = clean
            continue
        # Merge source tags and tool lists.
        current["source_tags"] = best_source_tags([*current["source_tags"], *clean["source_tags"]])
        known_tools = {tool["name"] for tool in current["tools_preview"]}
        for tool in clean["tools_preview"]:
            if tool["name"] not in known_tools:
                current["tools_preview"].append(tool)
                known_tools.add(tool["name"])
        current["featured"] = current["featured"] or clean["featured"]
        current["popularity_rank"] = min(current["popularity_rank"], clean["popularity_rank"])
        current["auth_fields"] = current["auth_fields"] or clean["auth_fields"]
        current["homepage_url"] = current["homepage_url"] or clean["homepage_url"]
        current["docs_url"] = current["docs_url"] or clean["docs_url"]
        current["logo_url"] = current["logo_url"] or clean["logo_url"]
        if not current["logo_slug"].startswith(current["slug"]):
            current["logo_slug"] = current["logo_slug"] or clean["logo_slug"]
        # Keep the richest description.
        if len(clean["description"]) > len(current["description"]):
            current["description"] = clean["description"]
        # Prefer curated metadata, then native MCP transport over REST specs.
        current_best_source = min((source_rank.get(tag, 9) for tag in current["source_tags"]), default=9)
        clean_best_source = min((source_rank.get(tag, 9) for tag in clean["source_tags"]), default=9)
        current_is_mcp = current["kind"] in {"mcp_stdio", "mcp_http"}
        clean_is_mcp = clean["kind"] in {"mcp_stdio", "mcp_http"}
        take_clean = False
        if clean_best_source < current_best_source and clean["transport_config"]:
            take_clean = True
        if clean_is_mcp and not current_is_mcp and clean["transport_config"]:
            take_clean = True
        if take_clean:
            keep_tags = current["source_tags"]
            keep_tools = current["tools_preview"]
            keep_desc = current["description"]
            keep_featured = current["featured"]
            keep_rank = current["popularity_rank"]
            current.update({
                "name": clean["name"], "category": clean["category"], "kind": clean["kind"],
                "auth_type": clean["auth_type"], "auth_fields": clean["auth_fields"],
                "transport_config": clean["transport_config"], "logo_slug": clean["logo_slug"],
                "homepage_url": clean["homepage_url"], "docs_url": clean["docs_url"],
            })
            current["source_tags"] = best_source_tags([*keep_tags, *clean["source_tags"]])
            current["tools_preview"] = keep_tools if len(keep_tools) >= len(clean["tools_preview"]) else clean["tools_preview"]
            current["description"] = keep_desc if len(keep_desc) >= len(clean["description"]) else clean["description"]
            current["featured"] = keep_featured or clean["featured"]
            current["popularity_rank"] = min(keep_rank, clean["popularity_rank"])
        else:
            # Keep transport but fill missing metadata from clean.
            if not current["transport_config"] and clean["transport_config"]:
                current["transport_config"] = clean["transport_config"]
                current["kind"] = clean["kind"]
            if current["auth_type"] == "none" and clean["auth_type"] != "none":
                current["auth_type"] = clean["auth_type"]
                current["auth_fields"] = clean["auth_fields"]
    return sorted(merged.values(), key=lambda item: (not item["featured"], item["popularity_rank"], item["name"].lower()))


def load_seed(path: Path | None = None) -> list[dict[str, Any]]:
    seed_path = path or SEED_PATH
    if not seed_path.is_file():
        return []
    try:
        payload = json.loads(seed_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = payload.get("apps") if isinstance(payload, dict) else payload
    return items if isinstance(items, list) else []


def ensure_seeded(db: Any, path: Path | None = None) -> int:
    """Seed the catalog from the bundled offline snapshot when it is empty."""
    if db.count_catalog() > 0:
        return db.count_catalog()
    items = load_seed(path)
    if items:
        db.upsert_catalog_items(items)
    return db.count_catalog()


# ------------------------------------------------------------------ search
def _fts_query(q: str) -> str:
    raw = q.strip().lower()
    if not raw:
        return ""
    terms: list[str] = []
    for part in raw.split()[:8]:
        sub = [token for token in re.split(r"[^a-zA-Z0-9_]+", part) if token]
        if not sub:
            continue
        if len(sub) == 1:
            escaped = sub[0].replace('"', '""')
            terms.append(f'"{escaped}"*')
        else:
            # Keep hyphenated/dotted tokens (e.g. nonexistent-xyz-empty-state) as a phrase so
            # unrelated tail words like "state" do not falsely match.
            phrase = " ".join(token.replace('"', '""') for token in sub)
            terms.append(f'"{phrase}"*')
    return " OR ".join(terms)


def _public_catalog_item(row: dict[str, Any], connection: dict[str, Any] | None) -> dict[str, Any]:
    item = dict(row)
    item.pop("updated_at", None)
    item["auth_fields"] = item.get("auth_fields") or []
    item["tools_preview"] = item.get("tools_preview") or []
    item["source_tags"] = item.get("source_tags") or []
    item["transport_config"] = item.get("transport_config") or {}
    item["connected"] = bool(connection and connection.get("enabled", True))
    item["installed"] = bool(connection)
    if connection:
        item["connection"] = {
            "slug": connection["slug"],
            "enabled": bool(connection.get("enabled")),
            "status": connection.get("status"),
            "tool_count": len(connection.get("discovered_tools") or []),
            "last_tested_at": connection.get("last_tested_at"),
        }
    return item


def query_catalog(
    db: Any,
    *,
    q: str = "",
    category: str = "",
    kind: str = "",
    auth_type: str = "",
    connected_only: bool = False,
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    """FTS5-backed catalog search with filters and pagination."""
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 24), 60))
    connections = {row["slug"]: row for row in db.list_connections()}
    clauses: list[str] = []
    params: list[Any] = []
    join_sql = ""
    order_sql = "ORDER BY c.featured DESC, c.popularity_rank ASC, c.name COLLATE NOCASE ASC"
    search = (q or "").strip()
    if search:
        match = _fts_query(search)
        if match:
            join_sql = "JOIN integration_catalog_fts f ON f.slug = c.slug"
            clauses.append("integration_catalog_fts MATCH ?")
            params.append(match)
            order_sql = "ORDER BY bm25(integration_catalog_fts), c.featured DESC, c.popularity_rank ASC, c.name COLLATE NOCASE ASC"
    category_value = (category or "").strip()
    if category_value and category_value.lower() not in {"all", "featured"}:
        clauses.append("c.category = ?")
        params.append(normalize_category(category_value))
    elif category_value.lower() == "featured":
        clauses.append("c.featured = 1")
    kind_value = (kind or "").strip().lower()
    if kind_value in {"mcp", "mcp_http", "mcp_stdio"}:
        if kind_value == "mcp":
            clauses.append("c.kind IN ('mcp_stdio', 'mcp_http')")
        else:
            clauses.append("c.kind = ?")
            params.append(kind_value)
    elif kind_value == "rest":
        clauses.append("c.kind = 'rest_spec'")
    elif kind_value == "nokey":
        clauses.append("c.auth_type = 'none'")
    auth_value = (auth_type or "").strip().lower()
    if auth_value and auth_value != "all":
        clauses.append("c.auth_type = ?")
        params.append(auth_value)
    if connected_only:
        if connections:
            placeholders = ",".join("?" for _ in connections)
            clauses.append(f"c.slug IN ({placeholders})")
            params.extend(sorted(connections.keys()))
        else:
            clauses.append("1 = 0")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db.connect() as conn:
        try:
            total = int(conn.execute(
                f"SELECT COUNT(*) AS c FROM integration_catalog c {join_sql} {where_sql}", params
            ).fetchone()["c"])
            rows = conn.execute(
                f"SELECT c.* FROM integration_catalog c {join_sql} {where_sql} {order_sql} LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        except Exception:
            # FTS syntax edge case: fall back to substring matching.
            like = f"%{search}%"
            fallback_clauses = ["(c.slug LIKE ? OR c.name LIKE ? OR c.description LIKE ? OR c.category LIKE ? OR c.tools_preview_json LIKE ?)"]
            fallback_params: list[Any] = [like, like, like, like, like]
            if category_value and category_value.lower() not in {"all", "featured"}:
                fallback_clauses.append("c.category = ?")
                fallback_params.append(normalize_category(category_value))
            elif category_value.lower() == "featured":
                fallback_clauses.append("c.featured = 1")
            if kind_value in {"mcp_http", "mcp_stdio"}:
                fallback_clauses.append("c.kind = ?")
                fallback_params.append(kind_value)
            elif kind_value == "rest":
                fallback_clauses.append("c.kind = 'rest_spec'")
            elif kind_value == "mcp":
                fallback_clauses.append("c.kind IN ('mcp_stdio', 'mcp_http')")
            elif kind_value == "nokey":
                fallback_clauses.append("c.auth_type = 'none'")
            if auth_value and auth_value != "all":
                fallback_clauses.append("c.auth_type = ?")
                fallback_params.append(auth_value)
            fwhere = "WHERE " + " AND ".join(fallback_clauses)
            total = int(conn.execute(
                f"SELECT COUNT(*) AS c FROM integration_catalog c {fwhere}", fallback_params
            ).fetchone()["c"])
            rows = conn.execute(
                f"SELECT c.* FROM integration_catalog c {fwhere} {order_sql} LIMIT ? OFFSET ?",
                (*fallback_params, page_size, (page - 1) * page_size),
            ).fetchall()

        # Global category counts + source stats for the filter pills.
        category_rows = conn.execute(
            "SELECT category, COUNT(*) AS c FROM integration_catalog GROUP BY category"
        ).fetchall()
        categories_with_counts = [
            {"category": row["category"], "count": int(row["c"])} for row in category_rows
        ]
        categories_with_counts.sort(key=lambda item: (
            CATEGORY_ORDER.index(item["category"]) if item["category"] in CATEGORY_ORDER else 99,
            item["category"],
        ))
        tags_rows = conn.execute("SELECT source_tags_json FROM integration_catalog").fetchall()
        featured_count = int(conn.execute("SELECT COUNT(*) AS c FROM integration_catalog WHERE featured = 1").fetchone()["c"])
        no_key_count = int(conn.execute("SELECT COUNT(*) AS c FROM integration_catalog WHERE auth_type = 'none'").fetchone()["c"])
        mcp_count = int(conn.execute("SELECT COUNT(*) AS c FROM integration_catalog WHERE kind IN ('mcp_stdio','mcp_http')").fetchone()["c"])
        rest_count = int(conn.execute("SELECT COUNT(*) AS c FROM integration_catalog WHERE kind = 'rest_spec'").fetchone()["c"])

    source_stats: dict[str, int] = {}
    for row in tags_rows:
        try:
            tags = json.loads(row["source_tags_json"] or "[]")
        except (TypeError, ValueError):
            tags = []
        for tag in tags if isinstance(tags, list) else []:
            source_stats[str(tag)] = source_stats.get(str(tag), 0) + 1
    items = [_public_catalog_item(db._catalog_row(row), connections.get(row["slug"])) for row in rows]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
        "categories_with_counts": categories_with_counts,
        "counts": {
            "all": sum(item["count"] for item in categories_with_counts),
            "featured": featured_count,
            "no_key": no_key_count,
            "mcp": mcp_count,
            "rest": rest_count,
        },
        "source_stats": source_stats,
        "connected_count": len(connections),
    }
