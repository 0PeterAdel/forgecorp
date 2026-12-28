"""Provider control-plane helpers: presets, probing, model sync, masking.

Secrets are encrypted at rest by :class:`forgecorp.core.secrets.SecretBox` and
are only decrypted inside this module or the router transport. API payloads
carry a masked preview only.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx

from forgecorp.core.db import Database, iso, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.routing import provider_catalog

LEGACY_PROVIDER_TYPES = (
    "freellmapi", "gemini", "groq", "openrouter", "cerebras",
    "openai", "anthropic", "ollama", "custom",
)
PROVIDER_TYPES = tuple(dict.fromkeys([
    *LEGACY_PROVIDER_TYPES,
    *[entry["slug"] for entry in provider_catalog.PROVIDER_CATALOG],
]))
ROTATION_STRATEGIES = ("priority", "round_robin", "weighted", "least_latency")
ALL_ROTATION_STRATEGIES = (*ROTATION_STRATEGIES, "random")

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "freellmapi": {
        "name": "FreeLLMAPI Gateway",
        "base_url": os.environ.get("FREELLMAPI_BASE_URL", "http://127.0.0.1:3001/v1"),
        "key_hint": "FREELLMAPI_API_KEY",
        "auth": "Bearer",
    },
    "gemini": {"name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "key_hint": "GEMINI_API_KEY", "auth": "x-goog-api-key"},
    "groq": {"name": "Groq", "base_url": "https://api.groq.com/openai/v1", "key_hint": "GROQ_API_KEY", "auth": "Bearer"},
    "openrouter": {"name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "key_hint": "OPENROUTER_API_KEY", "auth": "Bearer"},
    "cerebras": {"name": "Cerebras", "base_url": "https://api.cerebras.ai/v1", "key_hint": "CEREBRAS_API_KEY", "auth": "Bearer"},
    "openai": {"name": "OpenAI", "base_url": "https://api.openai.com/v1", "key_hint": "OPENAI_API_KEY", "auth": "Bearer"},
    "anthropic": {"name": "Anthropic", "base_url": "https://api.anthropic.com/v1", "key_hint": "ANTHROPIC_API_KEY", "auth": "x-api-key"},
    "ollama": {"name": "Ollama (local)", "base_url": "http://127.0.0.1:11434/v1", "key_hint": "", "auth": "none"},
    "custom": {"name": "Custom OpenAI-compatible", "base_url": "", "key_hint": "", "auth": "Bearer"},
}
for _catalog_entry in provider_catalog.PROVIDER_CATALOG:
    if _catalog_entry["slug"] not in PROVIDER_PRESETS:
        PROVIDER_PRESETS[_catalog_entry["slug"]] = {
            "name": _catalog_entry["name"],
            "base_url": _catalog_entry["default_base_url"],
            "key_hint": _catalog_entry["key_hint"],
            "auth": "Bearer" if _catalog_entry["protocol"] == "openai" else (
                "x-api-key" if _catalog_entry["protocol"] == "anthropic" else (
                    "x-goog-api-key" if _catalog_entry["protocol"] == "gemini" else "Bearer")),
        }

ENV_KEY_BY_TYPE = {
    "freellmapi": "FREELLMAPI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "ollama": "",
    "custom": "",
}


def auth_headers(provider_type: str, secret: str) -> dict[str, str]:
    if provider_type == "gemini":
        return {"x-goog-api-key": secret}
    if provider_type == "anthropic":
        return {"x-api-key": secret, "anthropic-version": "2023-06-01"}
    if provider_type == "ollama" or not secret:
        return {}
    return {"Authorization": f"Bearer {secret}"}


def _models_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/models"


def _extract_model_ids(body: Any) -> list[str]:
    items: Any = body
    if isinstance(body, dict):
        items = body.get("data", body.get("models", []))
    ids: list[str] = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                raw = item.get("id") or item.get("name")
            else:
                raw = item
            if raw:
                text = str(raw)
                if text.startswith("models/"):
                    text = text[len("models/"):]
                if text and text not in ids:
                    ids.append(text)
    return ids


async def probe_key(
    channel: dict[str, Any],
    secret: str,
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Lightweight live probe for one key (models listing or search root)."""
    base_url = str(channel.get("base_url") or "").strip()
    provider_type = str(channel.get("provider_type") or "custom")
    started = time.monotonic()
    if not base_url:
        return {"ok": False, "latency_ms": 0, "status_code": None, "error": "base_url is not configured", "models": []}
    headers = auth_headers(provider_type, secret)
    url = base_url.rstrip("/") if provider_catalog.is_search_provider(provider_type) else _models_url(base_url)
    owned = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=timeout)
    try:
        response = await client.get(url, headers=headers)
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        ok = 200 <= response.status_code < 400
        error: str | None = None
        models: list[str] = []
        if not ok:
            error = f"http_{response.status_code}"
        elif not provider_catalog.is_search_provider(provider_type):
            try:
                models = _extract_model_ids(response.json())
            except ValueError:
                models = []
        return {
            "ok": ok,
            "latency_ms": latency_ms,
            "status_code": response.status_code,
            "error": error,
            "models": models,
        }
    except Exception as exc:  # noqa: BLE001 - network failures become a probe error
        return {
            "ok": False,
            "latency_ms": max(0, int((time.monotonic() - started) * 1000)),
            "status_code": None,
            "error": str(exc)[:200] or type(exc).__name__,
            "models": [],
        }
    finally:
        if owned:
            await client.aclose()


async def sync_channel_models(
    channel: dict[str, Any],
    *,
    secret: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    base_url = str(channel.get("base_url") or "").strip()
    if not base_url:
        return {"ok": False, "status_code": None, "models": [], "count": 0, "error": "base_url is not configured", "url": ""}
    url = _models_url(base_url)
    headers = auth_headers(str(channel.get("provider_type") or "custom"), secret)
    owned = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=10.0)
    try:
        response = await client.get(url, headers=headers)
        if response.status_code >= 400:
            return {
                "ok": False,
                "status_code": response.status_code,
                "models": [],
                "count": 0,
                "error": f"http_{response.status_code}",
                "url": url,
            }
        try:
            models = _extract_model_ids(response.json())
        except ValueError:
            models = []
        return {"ok": True, "status_code": response.status_code, "models": models, "count": len(models), "error": None, "url": url}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status_code": None, "models": [], "count": 0, "error": str(exc)[:200], "url": url}
    finally:
        if owned:
            await client.aclose()


def channel_secret(box: SecretBox, key_row: dict[str, Any] | None) -> str:
    if not key_row:
        return ""
    try:
        return box.decrypt(str(key_row.get("secret_ref") or ""))
    except ValueError:
        return ""


def key_preview(box: SecretBox, key_row: dict[str, Any]) -> str:
    return mask_secret(channel_secret(box, key_row))


def key_status(key_row: dict[str, Any], cooldown_active: bool) -> str:
    if not bool(key_row.get("enabled")):
        return "disabled"
    if cooldown_active:
        return "cooling"
    health = key_row.get("health_status") or "unknown"
    if health == "ok":
        return "healthy"
    if health == "error":
        return "error"
    return "untested"


def public_key(box: SecretBox, key_row: dict[str, Any]) -> dict[str, Any]:
    """Return a safe key payload: never includes secret or secret_ref."""
    now = utcnow()
    cooldown_until = key_row.get("cooldown_until")
    cooldown_active = False
    if cooldown_until:
        try:
            cooldown_active = parse_iso(str(cooldown_until)) > now
        except (TypeError, ValueError):
            cooldown_active = False
    status = key_status(key_row, cooldown_active)
    models = key_row.get("custom_models")
    if not isinstance(models, list):
        try:
            import json as _json

            models = _json.loads(str(key_row.get("custom_models_json") or "[]"))
        except (TypeError, ValueError):
            models = []
    payload = {
        "id": key_row["id"],
        "channel_id": key_row["channel_id"],
        "provider_slug": key_row.get("provider_slug") or "",
        "label": key_row["label"],
        "masked": key_preview(box, key_row),
        "enabled": bool(key_row.get("enabled")),
        "priority": int(key_row.get("priority") or 100),
        "weight": int(key_row.get("weight") or 1),
        "rotation_strategy": key_row.get("rotation_strategy") or "priority",
        "protocol": key_row.get("protocol") or "",
        "custom_base_url": key_row.get("custom_base_url") or "",
        "custom_models": list(models or []),
        "status": status,
        "health_status": key_row.get("health_status") or "unknown",
        "last_latency_ms": key_row.get("last_latency_ms"),
        "latency_ms": key_row.get("last_latency_ms"),
        "last_error": key_row.get("last_error"),
        "cooldown_until": cooldown_until,
        "cooldown_active": cooldown_active,
        "requests_ok": int(key_row.get("requests_ok") or 0),
        "ok_count": int(key_row.get("requests_ok") or 0),
        "requests_429": int(key_row.get("requests_429") or 0),
        "rate_limit_429_count": int(key_row.get("requests_429") or 0),
        "requests_err": int(key_row.get("requests_err") or 0),
        "error_count": int(key_row.get("requests_err") or 0),
        "last_used_at": key_row.get("last_used_at"),
        "last_checked_at": key_row.get("last_checked_at"),
        "quota_remaining_requests": key_row.get("quota_remaining_requests"),
        "quota_remaining_tokens": key_row.get("quota_remaining_tokens"),
        "quota_reset_at": key_row.get("quota_reset_at"),
        "created_at": key_row.get("created_at"),
        "updated_at": key_row.get("updated_at"),
    }
    return payload


def public_channel(db: Database, box: SecretBox, channel: dict[str, Any]) -> dict[str, Any]:
    keys = db.list_provider_keys(int(channel["id"]))
    public_keys = [public_key(box, key) for key in keys]
    workers: list[int] = []
    for key in keys:
        workers.extend([int(key["id"])] * max(1, int(channel.get("weight") or 1)))
    return {
        "id": channel["id"],
        "name": channel["name"],
        "provider_type": channel["provider_type"],
        "base_url": channel.get("base_url") or "",
        "enabled": bool(channel.get("enabled")),
        "priority": int(channel.get("priority") or 100),
        "weight": int(channel.get("weight") or 1),
        "rotation_strategy": channel.get("rotation_strategy") or "priority",
        "model_mapping": channel.get("model_mapping") or {},
        "cooldown_seconds": int(channel.get("cooldown_seconds") or 60),
        "keys": public_keys,
        "key_count": len(public_keys),
        "active_key_count": sum(1 for key in public_keys if key["enabled"]),
        "healthy_key_count": sum(1 for key in public_keys if key["health_status"] == "ok"),
        "keys_ok": sum(1 for key in public_keys if key["health_status"] == "ok"),
        "keys_rate_limited": sum(1 for key in public_keys if key["health_status"] == "rate_limited" or key["cooldown_active"]),
        "keys_error": sum(1 for key in public_keys if key["health_status"] == "error"),
        "has_env_key": bool(ENV_KEY_BY_TYPE.get(channel["provider_type"], "") and os.environ.get(ENV_KEY_BY_TYPE[channel["provider_type"]], "")),
        "created_at": channel.get("created_at"),
        "updated_at": channel.get("updated_at"),
    }


def ensure_default_channel(db: Database, box: SecretBox) -> None:
    """Seed the local model-pool channel on first run (env key stored encrypted)."""
    if db.list_provider_channels():
        return
    preset = PROVIDER_PRESETS["freellmapi"]
    base_url = os.environ.get("FREELLMAPI_BASE_URL", preset["base_url"])
    channel = db.create_provider_channel(
        "Local Model Pool",
        "freellmapi",
        base_url=base_url or preset["base_url"],
        priority=1,
        rotation_strategy="priority",
    )
    env_key = os.environ.get("FREELLMAPI_API_KEY", "").strip()
    if env_key:
        db.create_provider_key(int(channel["id"]), "Environment key", box.encrypt(env_key), enabled=True)
