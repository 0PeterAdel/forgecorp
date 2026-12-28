"""Helpers for the ORX Providers Control Plane API.

Queries the SQLite vault, builds catalog overviews, imports/exports sanitized
configuration, and never returns decrypted provider secrets outside explicit
probe/forwarding paths.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from forgecorp.core.db import Database, iso, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.routing import provider_catalog, provider_hub, unified_gateway

SEARCH_PROTOCOL = "search"


def normalize_slug(slug: str) -> str:
    clean = str(slug or "").strip().lower()
    if not clean:
        return ""
    return provider_catalog.LEGACY_PROVIDER_ALIASES.get(clean, clean)


def custom_slug_from_name(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "endpoint"
    return base[:40]


def find_channel_by_slug(db: Database, slug: str, *, enabled_only: bool = False) -> dict[str, Any] | None:
    target = normalize_slug(slug)
    for channel in db.list_provider_channels():
        provider_type = str(channel.get("provider_type") or "")
        if provider_type == target or (provider_type.startswith("custom:") and provider_type.split(":", 1)[1] == target):
            if enabled_only and not channel.get("enabled"):
                continue
            return channel
    return None


def ensure_channel_for_slug(
    db: Database,
    slug: str,
    *,
    base_url: str = "",
    name: str = "",
    protocol: str = "",
    custom_models: list[str] | None = None,
) -> dict[str, Any]:
    """Return the channel for a provider slug, creating it from the catalog if needed."""
    clean = normalize_slug(slug)
    existing = find_channel_by_slug(db, clean)
    if existing is not None:
        return existing
    if clean.startswith("custom:"):
        custom_slug = clean.split(":", 1)[1]
        display = name or custom_slug.replace("-", " ").title()
        channel = db.create_provider_channel(
            display,
            clean,
            base_url=base_url.strip(),
            priority=50,
            rotation_strategy="priority",
        )
        return channel
    entry = provider_catalog.catalog_entry(clean)
    if entry is None:
        raise ValueError(f"Unknown provider: {slug}")
    resolved_base = (base_url or entry.get("default_base_url") or "").strip()
    if entry["slug"] in ("custom-openai", "custom-anthropic") and not resolved_base:
        raise ValueError("base_url is required for custom providers")
    channel = db.create_provider_channel(
        name or entry["name"],
        entry["slug"],
        base_url=resolved_base,
        priority=1 if entry["slug"] == provider_catalog.LOCAL_UPSTREAM_SLUG else 100,
        rotation_strategy="priority",
    )
    return channel


def _channel_entry(channel: dict[str, Any] | None, slug: str, box: SecretBox, db: Database) -> dict[str, Any]:
    if slug.startswith("custom:"):
        custom_slug = slug.split(":", 1)[1]
        keys = db.list_provider_keys(int(channel["id"])) if channel else []
        first_protocol = next((key.get("protocol") for key in keys if key.get("protocol")), "openai")
        base = {
            "slug": custom_slug,
            "channel_slug": slug,
            "name": (channel or {}).get("name") or custom_slug.replace("-", " ").title(),
            "category": "models",
            "protocol": first_protocol or "openai",
            "default_base_url": (channel or {}).get("base_url") or "",
            "auth_mode": "api_key",
            "badges": ["Custom", "BYOK"],
            "key_hint": "",
            "docs_url": "",
            "is_custom": True,
        }
    else:
        entry = provider_catalog.catalog_entry(slug)
        if entry is None:
            entry = {
                "slug": slug, "name": (channel or {}).get("name") or slug, "category": "models",
                "protocol": "openai", "default_base_url": (channel or {}).get("base_url") or "",
                "auth_mode": "api_key", "badges": [], "key_hint": "", "docs_url": "",
            }
        base = {
            **provider_catalog.public_catalog_entry(entry),
            "channel_slug": slug,
        }
    accounts = [provider_hub.public_key(box, key) for key in db.list_provider_keys(int(channel["id"]))] if channel else []
    key_count = len(accounts)
    enabled = bool(channel.get("enabled")) if channel else False
    configured = bool(channel) and (key_count > 0 or (base["auth_mode"] == "no_key" and enabled))
    healthy = sum(1 for account in accounts if account["status"] == "healthy")
    cooling = sum(1 for account in accounts if account["status"] == "cooling")
    errored = sum(1 for account in accounts if account["status"] == "error")
    if not enabled and channel:
        overall = "disabled"
    elif cooling:
        overall = "cooling"
    elif errored:
        overall = "error"
    elif healthy:
        overall = "healthy"
    elif configured:
        overall = "untested"
    else:
        overall = "unconfigured"
    return {
        **base,
        "provider_type": (channel or {}).get("provider_type") or (f"custom:{base['slug']}" if base.get("is_custom") else base["slug"]),
        "channel_id": channel["id"] if channel else None,
        "configured": configured,
        "enabled": enabled,
        "base_url": (channel or {}).get("base_url") or base.get("default_base_url") or "",
        "rotation_strategy": (channel or {}).get("rotation_strategy") or "priority",
        "priority": int((channel or {}).get("priority") or 100),
        "weight": int((channel or {}).get("weight") or 1),
        "accounts": accounts,
        "key_count": key_count,
        "healthy_count": healthy,
        "cooling_count": cooling,
        "error_count": errored,
        "status": overall,
        "has_env_key": bool(
            channel and provider_hub.ENV_KEY_BY_TYPE.get(str(channel.get("provider_type") or ""), "")
        ),
    }


def overview_payload(db: Database, box: SecretBox) -> dict[str, Any]:
    channels = db.list_provider_channels()
    by_type = {str(channel["provider_type"]): channel for channel in channels}
    seen: set[str] = set()
    models_entries: list[dict[str, Any]] = []
    search_entries: list[dict[str, Any]] = []

    catalog_items = [*provider_catalog.PROVIDER_CATALOG, provider_catalog.LOCAL_UPSTREAM_ENTRY]
    for entry in catalog_items:
        slug = entry["slug"]
        seen.add(slug)
        channel = by_type.get(slug)
        payload = _channel_entry(channel, slug, box, db)
        if entry["category"] == "search":
            search_entries.append(payload)
        else:
            models_entries.append(payload)

    # Custom endpoints and any legacy channels not in the catalog.
    for channel in channels:
        provider_type = str(channel["provider_type"])
        if provider_type in seen:
            continue
        if provider_type.startswith("custom:"):
            entry = _channel_entry(channel, provider_type, box, db)
            entry["slug"] = provider_type.split(":", 1)[1]
            models_entries.append(entry)
        else:
            seen.add(provider_type)
            entry = _channel_entry(channel, provider_type, box, db)
            if entry["category"] == "search":
                search_entries.append(entry)
            else:
                models_entries.append(entry)

    all_entries = [*models_entries, *search_entries]
    total_keys = sum(entry["key_count"] for entry in all_entries)
    configured = sum(1 for entry in all_entries if entry["configured"])
    unenabled_no_key = sum(
        1 for entry in all_entries
        if entry["auth_mode"] == "no_key" and not entry["enabled"]
    )
    return {
        "providers": all_entries,
        "models": models_entries,
        "search": search_entries,
        "summary": {
            "configured_count": configured,
            "total_catalog_count": len(all_entries),
            "total_keys": total_keys,
            "unenabled_no_key_count": unenabled_no_key,
            "healthy_keys": sum(1 for entry in all_entries for account in entry["accounts"] if account["status"] == "healthy"),
            "cooling_keys": sum(1 for entry in all_entries for account in entry["accounts"] if account["status"] == "cooling"),
            "error_keys": sum(1 for entry in all_entries for account in entry["accounts"] if account["status"] == "error"),
        },
        "rotation_strategies": list(provider_hub.ROTATION_STRATEGIES),
        "secret_storage": box.status(),
        "timestamp": iso(utcnow()),
    }


def apply_probe_result(
    db: Database,
    key_row: dict[str, Any],
    channel: dict[str, Any],
    result: dict[str, Any],
) -> None:
    key_id = int(key_row["id"])
    latency = int(result.get("latency_ms") or 0)
    status_code = result.get("status_code")
    if result.get("ok"):
        db.record_key_outcome(key_id, ok=True, status_code=status_code, latency_ms=latency)
        models = [str(item) for item in (result.get("models") or []) if item]
        if models:
            existing = list(key_row.get("custom_models") or [])
            merged = existing + [item for item in models if item not in existing]
            db.update_provider_key(key_id, custom_models_json=merged[:150])
    elif status_code in (429, 402):
        retry_after = result.get("retry_after")
        try:
            seconds = int(retry_after) if retry_after is not None else int(channel.get("cooldown_seconds") or 60)
        except (TypeError, ValueError):
            seconds = int(channel.get("cooldown_seconds") or 60)
        db.record_key_outcome(
            key_id, ok=False, status_code=status_code, latency_ms=latency, rate_limited=True,
            cooldown_until=utcnow() + timedelta(seconds=max(0, seconds)),
            error=str(result.get("error") or f"http_{status_code}"),
        )
    else:
        db.record_key_outcome(
            key_id, ok=False, status_code=status_code, latency_ms=latency,
            error=str(result.get("error") or (f"http_{status_code}" if status_code else "probe_failed")),
        )


def quota_signals_payload(db: Database, box: SecretBox) -> dict[str, Any]:
    now = utcnow()
    signals: list[dict[str, Any]] = []
    for channel in db.list_provider_channels():
        provider_type = str(channel.get("provider_type") or "")
        entry = provider_catalog.catalog_entry(provider_type)
        provider_name = (entry or {}).get("name") or channel.get("name") or provider_type
        for key in db.list_provider_keys(int(channel["id"])):
            public = provider_hub.public_key(box, key)
            cooldown_until = key.get("cooldown_until")
            remaining = 0
            if cooldown_until:
                try:
                    remaining = max(0, int((parse_iso(str(cooldown_until)) - now).total_seconds()))
                except (TypeError, ValueError):
                    remaining = 0
            signals.append({
                "key_id": key["id"],
                "channel_id": channel["id"],
                "provider_slug": provider_type.split(":", 1)[-1],
                "provider_name": provider_name,
                "label": key.get("label") or "",
                "masked": public["masked"],
                "enabled": public["enabled"],
                "status": public["status"],
                "health_status": public["health_status"],
                "last_latency_ms": public["last_latency_ms"],
                "last_error": public["last_error"],
                "last_checked_at": public["last_checked_at"],
                "cooldown_until": cooldown_until,
                "cooldown_active": remaining > 0,
                "cooldown_seconds_remaining": remaining,
                "requests_ok": public["requests_ok"],
                "requests_429": public["requests_429"],
                "requests_err": public["requests_err"],
                "quota_remaining_requests": public["quota_remaining_requests"],
                "quota_remaining_tokens": public["quota_remaining_tokens"],
                "quota_reset_at": public["quota_reset_at"],
            })
    signals.sort(key=lambda item: (-int(item["cooldown_seconds_remaining"]), -int(item["requests_429"]), item["key_id"]))
    return {
        "signals": signals,
        "summary": {
            "total_keys": len(signals),
            "active_cooldowns": sum(1 for item in signals if item["cooldown_active"]),
            "keys_with_429": sum(1 for item in signals if item["requests_429"] > 0),
            "healthy_keys": sum(1 for item in signals if item["status"] == "healthy"),
            "error_keys": sum(1 for item in signals if item["status"] == "error"),
        },
        "auto_disable_dead": _auto_disable_dead(db),
        "timestamp": iso(utcnow()),
    }


def _auto_disable_dead(db: Database) -> bool:
    raw = db.get_settings().get("auto_disable_dead")
    if raw is None:
        return False
    try:
        return bool(json.loads(raw))
    except (TypeError, ValueError):
        return False


def export_payload(db: Database, box: SecretBox) -> dict[str, Any]:
    providers: list[dict[str, Any]] = []
    for channel in db.list_provider_channels():
        provider_type = str(channel.get("provider_type") or "")
        entry = provider_catalog.catalog_entry(provider_type)
        if provider_type.startswith("custom:"):
            entry = {"name": channel["name"], "category": "models", "protocol": "openai"}
        accounts = []
        for key in db.list_provider_keys(int(channel["id"])):
            public = provider_hub.public_key(box, key)
            accounts.append({
                "label": public["label"],
                "masked": public["masked"],
                "enabled": public["enabled"],
                "priority": public["priority"],
                "weight": public["weight"],
                "status": public["status"],
                "protocol": public["protocol"],
                "custom_base_url": public["custom_base_url"],
                "custom_models": public["custom_models"],
            })
        providers.append({
            "slug": provider_type.split(":", 1)[-1] if provider_type.startswith("custom:") else provider_type,
            "name": channel["name"],
            "category": (entry or {}).get("category", "models"),
            "protocol": (entry or {}).get("protocol", "openai"),
            "base_url": channel.get("base_url") or "",
            "enabled": bool(channel.get("enabled")),
            "rotation_strategy": channel.get("rotation_strategy") or "priority",
            "priority": int(channel.get("priority") or 100),
            "weight": int(channel.get("weight") or 1),
            "accounts": accounts,
        })
    unified = unified_gateway.ensure_unified_key(db, box)
    return {
        "format": "orx-provider-export",
        "version": 1,
        "exported_at": iso(utcnow()),
        "providers": providers,
        "anthropic_aliases": unified.get("anthropic_aliases") or {},
        "unified_key": {
            "masked": unified.get("masked_key") or "",
            "require_auth_localhost": bool(unified.get("require_auth_localhost")),
        },
        "note": "Secrets are intentionally omitted. Re-enter provider keys after importing this configuration.",
    }


# ----------------------------------------------------------------- key import
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z0-9_.\-/]+)\s*[=:]\s*(.*?)\s*$")


def _clean_value(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1]
    return text.strip()


def _slug_for_env(name: str) -> str:
    upper = name.strip().upper()
    if upper in provider_catalog.ENV_VAR_TO_SLUG:
        return provider_catalog.ENV_VAR_TO_SLUG[upper]
    lower = name.strip().lower()
    if lower.endswith("_api_key"):
        lower = lower[: -len("_api_key")]
    elif lower.endswith("_key"):
        lower = lower[: -len("_key")]
    lower = normalize_slug(lower.replace("_", "-"))
    if provider_catalog.catalog_entry(lower) is not None:
        return lower
    return ""


def parse_key_bundle(content: str, filename: str = "") -> dict[str, Any]:
    """Parse a .env / .json / .txt bundle into preview entries (raw secret kept internally)."""
    entries: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    text = (content or "").lstrip("\ufeff").strip()
    if not text:
        return {"entries": entries, "skipped": skipped, "format": "empty"}

    def add(provider_slug: str, secret: Any, label: str = "", env_key: str = "") -> None:
        value = _clean_value(secret)
        slug = normalize_slug(provider_slug)
        if not value or not slug:
            return
        entry = provider_catalog.catalog_entry(slug)
        if entry is None:
            skipped.append({"name": env_key or provider_slug, "reason": "unknown provider"})
            return
        if entry["auth_mode"] == "no_key":
            skipped.append({"name": env_key or slug, "reason": "provider needs no key"})
            return
        entries.append({
            "provider_slug": entry["slug"],
            "provider_name": entry["name"],
            "label": label or (f"{provider_catalog.provider_name(entry['slug'])} key" if not env_key else env_key),
            "env_key": env_key,
            "secret": value,
        })

    parsed_json: Any = None
    fmt = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
    if text[0] in "{[":
        try:
            parsed_json = json.loads(text)
            fmt = "json"
        except ValueError:
            parsed_json = None
    if isinstance(parsed_json, dict):
        source = parsed_json.get("providers") if isinstance(parsed_json.get("providers"), dict) else parsed_json
        if isinstance(source, dict):
            for raw_key, raw_value in source.items():
                if raw_key in {"exported_at", "format", "version", "unified_key", "anthropic_aliases", "note"}:
                    continue
                if isinstance(raw_value, list):
                    for index, item in enumerate(raw_value, start=1):
                        if isinstance(item, dict):
                            slug = item.get("provider_slug") or item.get("provider") or item.get("slug") or raw_key
                            add(str(slug), item.get("secret") or item.get("key") or item.get("api_key") or "", str(item.get("label") or f"Key {index}"), str(raw_key))
                        else:
                            add(_slug_for_env(str(raw_key)) or str(raw_key), item, f"Key {index}", str(raw_key))
                elif isinstance(raw_value, dict):
                    slug = raw_value.get("provider_slug") or raw_value.get("provider") or _slug_for_env(str(raw_key)) or str(raw_key)
                    secret = raw_value.get("secret") or raw_value.get("key") or raw_value.get("api_key")
                    keys = raw_value.get("keys")
                    if isinstance(keys, list):
                        for index, item in enumerate(keys, start=1):
                            add(str(slug), item, f"{raw_value.get('label') or raw_key} {index}", str(raw_key))
                    else:
                        add(str(slug), secret, str(raw_value.get("label") or ""), str(raw_key))
                else:
                    slug = provider_catalog.ENV_VAR_TO_SLUG.get(str(raw_key).upper()) or _slug_for_env(str(raw_key)) or normalize_slug(str(raw_key))
                    add(slug, raw_value, "", str(raw_key))
        elif isinstance(parsed_json.get("keys"), list):
            for item in parsed_json["keys"]:
                if isinstance(item, dict):
                    add(str(item.get("provider_slug") or item.get("provider") or ""), item.get("secret") or item.get("key") or item.get("api_key"), str(item.get("label") or ""))
    elif isinstance(parsed_json, list):
        for item in parsed_json:
            if isinstance(item, dict):
                add(str(item.get("provider_slug") or item.get("provider") or item.get("slug") or ""), item.get("secret") or item.get("key") or item.get("api_key"), str(item.get("label") or ""))
    else:
        fmt = filename.rsplit(".", 1)[-1].lower() if filename and "." in filename else "env"
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = _ENV_LINE.match(stripped)
            if not match:
                continue
            name, value = match.group(1), _clean_value(match.group(2))
            if not value:
                continue
            slug = provider_catalog.ENV_VAR_TO_SLUG.get(name.upper()) or _slug_for_env(name) or normalize_slug(name)
            add(slug, value, "", name)
    return {"entries": entries, "skipped": skipped, "format": fmt}


def preview_entries(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "provider_slug": entry["provider_slug"],
            "provider_name": entry["provider_name"],
            "label": entry["label"],
            "env_key": entry["env_key"],
            "masked": mask_secret(entry["secret"]),
        }
        for entry in parsed["entries"]
    ]


# ------------------------------------------------------------------- agents
def agents_payload(
    db: Database,
    box: SecretBox,
    base_url: str,
    *,
    reveal: bool = False,
    default_model: str = "auto",
) -> dict[str, Any]:
    row = unified_gateway.ensure_unified_key(db, box)
    plain = unified_gateway.reveal_unified_key(db, box)[0] if reveal else ""
    api_key = plain or row.get("masked_key") or ""
    root = base_url.rstrip("/")
    openai_url = f"{root}/v1"
    anthropic_url = f"{root}/anthropic"
    connections = {item["agent_slug"]: item for item in db.list_agent_connections()}
    now = utcnow()
    agents: list[dict[str, Any]] = []
    for spec in provider_catalog.CODING_AGENTS:
        conn = connections.get(spec["slug"]) or {}
        last_seen = conn.get("last_seen_at")
        recently = False
        if last_seen:
            try:
                recently = (now - parse_iso(str(last_seen))) <= timedelta(hours=24)
            except (TypeError, ValueError):
                recently = False
        fields = {
            "base_url": root,
            "openai_url": openai_url,
            "anthropic_url": anthropic_url,
            "api_key": api_key,
            "default_model": default_model,
        }
        setup = str(spec["auto_command"]).format(**fields)
        manual = (
            f"BASE_URL={openai_url}\n"
            f"API_KEY={api_key}\n"
            f"OPENAI_BASE_URL={openai_url}\n"
            f"ANTHROPIC_BASE_URL={anthropic_url}"
        )
        agents.append({
            "slug": spec["slug"],
            "name": spec["name"],
            "docs_url": spec["docs_url"],
            "web_search_supported": bool(spec["web_search_supported"]),
            "ui": spec["ui"],
            "seen_recently": recently,
            "last_seen_at": last_seen,
            "request_count": int(conn.get("request_count") or 0),
            "last_model": conn.get("last_model"),
            "base_url": root,
            "openai_base_url": openai_url,
            "anthropic_base_url": anthropic_url,
            "api_key": api_key,
            "setup_command": setup,
            "manual_config": manual,
            "manual_fields": {"BASE_URL": openai_url, "API_KEY": api_key},
        })
    return {
        "agents": agents,
        "count": len(agents),
        "default_model": default_model,
        "key_revealed": bool(reveal),
        "base_url": root,
        "openai_base_url": openai_url,
        "anthropic_base_url": anthropic_url,
        "timestamp": iso(now),
    }
