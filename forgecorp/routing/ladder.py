"""Capability-tier router with sticky channel affinity and failover.

Design invariants:
- A role's ladder is ordered strongest-first by capability tier. On HTTP 429 or
  a quota wall the router tries the next model in the *same* tier before moving
  to a weaker tier, so quality never collapses on the first rate limit.
- Sticky channel affinity keeps requests on the active provider/key to preserve
  prompt-cache hits. The router switches only on 429/quota or after three
  consecutive errors.
- ``Retry-After`` headers are authoritative. Cooldowns are stored in SQLite and
  a shorter heuristic never overwrites a longer server-provided cooldown.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

import httpx
import yaml

from forgecorp.core.db import Database, iso, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox
from forgecorp.employees.budget import check_spend_guardrails, record_llm_spend
from forgecorp.routing import provider_catalog
from forgecorp.routing.schema_norm import normalize_tools, truncate_tool_output
from forgecorp.routing.secret_proxy import SecretProxy, SecretVault

# Preferred live fallbacks when a configured model id is missing from /v1/models.
MODEL_FALLBACK_ORDER: tuple[str, ...] = (
    "auto:coding-tested",
    "auto:coding-fast",
    "auto:coding",
    "auto",
    "claude-sonnet-4-5",
    "fusion",
)
LEGACY_MODEL_ALIASES: dict[str, str] = {
    "expert-reasoner": "claude-sonnet-4-5",
    "strong-coder": "auto:coding-tested",
    "strong-reasoner": "auto:coding-tested",
    "standard-coder": "auto:coding-fast",
    "standard-reasoner": "auto:coding-fast",
}

# Fast low-latency lane for the Boardroom floor coordinator.
FAST_COORDINATOR_PROVIDERS: tuple[str, ...] = (
    "groq",
    "cerebras",
    "google-ai-studio",
    "fireworks",
    "together",
    "openrouter",
    "mistral",
    "openai",
    "anthropic",
    "deepseek",
    "freellmapi",
)
FAST_COORDINATOR_MODELS: dict[str, str] = {
    "groq": "llama-3.3-70b-versatile",
    "cerebras": "llama3.1-8b",
    "google-ai-studio": "gemini-2.0-flash",
    "fireworks": "accounts/fireworks/models/llama-v3p3-70b-instruct",
    "together": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    "openrouter": "meta-llama/llama-3.3-70b-instruct:free",
    "mistral": "mistral-small-latest",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "deepseek": "deepseek-chat",
    "freellmapi": "auto:coding-tested",
}
JSON_OBJECT_PROVIDERS: frozenset[str] = frozenset({
    "groq",
    "cerebras",
    "google-ai-studio",
    "fireworks",
    "together",
    "openrouter",
    "mistral",
    "openai",
    "deepseek",
    "xai",
    "freellmapi",
})


def header_value(headers: dict[str, str] | None, name: str) -> str | None:
    """Case-insensitive header lookup (authoritative for Retry-After)."""
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return value
    return None


class ConfigNotFoundError(RuntimeError):
    pass


def config_dir() -> Path:
    """Locate the config directory from env, cwd, or the repository root."""
    env = os.environ.get("FORGECORP_CONFIG_DIR")
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.extend([Path.cwd() / "config", Path(__file__).resolve().parents[2] / "config"])
    for candidate in candidates:
        if (candidate / "roles.yaml").exists():
            return candidate
    raise ConfigNotFoundError("config/roles.yaml not found; set FORGECORP_CONFIG_DIR")


@dataclass(frozen=True, slots=True)
class LadderEntry:
    tier: str
    harness: str
    model: str
    provider: str

    @property
    def channel_key(self) -> str:
        return f"{self.provider}:{self.harness}:{self.model}"


@dataclass(slots=True)
class RoleConfig:
    name: str
    display_name: str
    persona: str
    preferred_harness: str
    preferred_tier: str
    allowed_harnesses: list[str]
    ladder: list[LadderEntry]
    can_message: list[str] = field(default_factory=list)
    can_review: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RoleRegistry:
    roles: dict[str, RoleConfig]
    tiers: list[str]
    directed_comms: dict[str, Any]


def load_roles(path: str | Path | None = None) -> RoleRegistry:
    role_path = Path(path) if path else config_dir() / "roles.yaml"
    data = yaml.safe_load(role_path.read_text(encoding="utf-8")) or {}
    tiers = list((data.get("tiers") or {}).keys())
    roles: dict[str, RoleConfig] = {}
    for name, raw in (data.get("roles") or {}).items():
        ladder = [
            LadderEntry(
                tier=entry["tier"],
                harness=entry["harness"],
                model=entry["model"],
                provider=entry["provider"],
            )
            for entry in raw.get("ladder", [])
        ]
        roles[name] = RoleConfig(
            name=name,
            display_name=raw.get("display_name", f"@{name}"),
            persona=raw.get("persona", ""),
            preferred_harness=raw.get("preferred_harness", ""),
            preferred_tier=raw.get("preferred_tier", ""),
            allowed_harnesses=list(raw.get("allowed_harnesses", [])),
            ladder=ladder,
            can_message=list(raw.get("can_message", [])),
            can_review=list(raw.get("can_review", [])),
        )
    return RoleRegistry(roles=roles, tiers=tiers, directed_comms=data.get("directed_comms") or {})


def parse_retry_after(value: str | None, now: datetime | None = None) -> int | None:
    """Parse an HTTP Retry-After header (seconds or HTTP date) into seconds."""
    if not value:
        return None
    text = str(value).strip()
    try:
        return max(0, int(float(text)))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        current = now or utcnow()
        return max(0, int((parsed - current).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(slots=True)
class TransportResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None


Transport = Callable[[LadderEntry, dict[str, Any]], Awaitable[TransportResponse]]


class RouterTransport(Protocol):
    async def send(self, entry: LadderEntry, request: dict[str, Any]) -> TransportResponse: ...


def _error_text(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, str):
        return body.lower()
    try:
        import json

        return json.dumps(body).lower()
    except (TypeError, ValueError):
        return str(body).lower()


def parse_quota_headers(headers: dict[str, str] | None, now: datetime | None = None) -> dict[str, Any]:
    """Capture provider quota headers into normalized signals."""
    if not headers:
        return {}
    quota: dict[str, Any] = {}

    def _int_header(*names: str) -> int | None:
        for name in names:
            raw = header_value(headers, name)
            if raw is None:
                continue
            try:
                return int(float(str(raw).strip()))
            except ValueError:
                continue
        return None

    def _duration_seconds(raw: str | None) -> int | None:
        if raw is None:
            return None
        text = str(raw).strip().lower()
        try:
            if text.endswith("ms"):
                return max(0, int(float(text[:-2]) / 1000))
            if text.endswith("s"):
                return max(0, int(float(text[:-1])))
            if text.endswith("m"):
                return max(0, int(float(text[:-1]) * 60))
            if text.endswith("h"):
                return max(0, int(float(text[:-1]) * 3600))
            return max(0, int(float(text)))
        except ValueError:
            return None

    remaining_requests = _int_header(
        "x-ratelimit-remaining-requests", "x-ratelimit-remaining", "ratelimit-remaining"
    )
    remaining_tokens = _int_header(
        "x-ratelimit-remaining-tokens", "x-ratelimit-tokens-remaining"
    )
    if remaining_requests is not None:
        quota["remaining_requests"] = remaining_requests
    if remaining_tokens is not None:
        quota["remaining_tokens"] = remaining_tokens
    reset_seconds = _duration_seconds(
        header_value(headers, "x-ratelimit-reset-requests")
        or header_value(headers, "x-ratelimit-reset-tokens")
        or header_value(headers, "x-ratelimit-reset")
        or header_value(headers, "ratelimit-reset")
    )
    if reset_seconds is not None:
        quota["reset_at"] = iso((now or utcnow()) + timedelta(seconds=reset_seconds))
    return quota


QUOTA_MARKERS = (
    "rate limit",
    "rate_limit",
    "insufficient_quota",
    "quota",
    "exhausted",
    "too many requests",
)


def is_quota_response(response: TransportResponse) -> bool:
    if response.status_code in (429, 402):
        return True
    text = _error_text(response.body)
    return any(marker in text for marker in QUOTA_MARKERS)


@dataclass(slots=True)
class Attempt:
    channel_key: str
    tier: str
    harness: str
    model: str
    status_code: int
    error: str | None = None


@dataclass(slots=True)
class RouterResult:
    role: str
    entry: LadderEntry
    response: TransportResponse
    content: str
    attempts: list[Attempt]
    switched: bool

    @property
    def channel_key(self) -> str:
        return self.entry.channel_key


class AllChannelsExhausted(RuntimeError):
    """Raised when every same-tier and lower-tier channel is cooling down."""

    def __init__(self, role: str, attempts: list[Attempt], cooldowns: dict[str, str]) -> None:
        self.role = role
        self.attempts = attempts
        self.cooldowns = cooldowns
        super().__init__(
            f"All channels exhausted for role '{role}': "
            + ", ".join(f"{key} until {until}" for key, until in cooldowns.items())
        )


class FreeLLMAPITransport:
    """OpenAI-compatible transport through FreeLLMAPI (or any provider base URL)."""

    def __init__(
        self,
        secret_proxy: SecretProxy | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
        db: Database | None = None,
        secret_box: SecretBox | None = None,
    ) -> None:
        self.secret_proxy = secret_proxy or SecretProxy()
        self.db = db
        self.base_url = (base_url or os.environ.get("FREELLMAPI_BASE_URL", "http://127.0.0.1:3001/v1")).rstrip("/")
        self.timeout = timeout
        self._client = client
        self._secret_box = secret_box
        if self._secret_box is None and db is not None:
            self._secret_box = SecretBox(db.path.parent / ".orx" / "secret.key")
        self._rr_index: dict[int, int] = {}
        self.models: list[str] = []
        self._models_loaded = False
        self.last_discovery: dict[str, Any] = {}

    # ---------------------------------------------------- provider channels
    def channel_for(self, provider: str) -> dict[str, Any] | None:
        if self.db is None:
            return None
        if provider_catalog.is_search_provider(provider):
            return None
        try:
            return self.db.find_provider_channel(provider)
        except Exception:  # noqa: BLE001 - keep legacy transport working
            return None

    def _base_url_for(self, provider: str, channel: dict[str, Any] | None = None) -> str:
        channel = channel if channel is not None else self.channel_for(provider)
        if channel and channel.get("base_url"):
            return str(channel["base_url"]).rstrip("/")
        if provider == "freellmapi":
            return self.base_url
        env_name = f"FORGECORP_{provider.upper()}_BASE_URL"
        base = os.environ.get(env_name)
        if not base:
            env_name = f"{provider.upper()}_BASE_URL"
            base = os.environ.get(env_name)
        if not base:
            raise ValueError(f"No base URL for provider '{provider}' (set {env_name})")
        return str(base).rstrip("/")

    def _models_base_url(self) -> str:
        return self._base_url_for("freellmapi")

    def _select_key(self, channel: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], int]:
        """Choose a healthy provider key by the channel rotation strategy."""
        if self.db is None:
            return None, [], 0
        keys = [key for key in self.db.list_provider_keys(int(channel["id"])) if key.get("enabled")]
        if not keys:
            return None, [], 0
        now = utcnow()
        usable: list[dict[str, Any]] = []
        remaining: list[int] = []
        for key in keys:
            cooldown_until = key.get("cooldown_until")
            if cooldown_until:
                try:
                    until = parse_iso(str(cooldown_until))
                except (TypeError, ValueError):
                    until = now
                if until > now:
                    remaining.append(max(1, int((until - now).total_seconds())))
                    continue
            usable.append(key)
        if not usable:
            return None, keys, max(remaining) if remaining else 1
        strategy = str(channel.get("rotation_strategy") or "priority")
        if strategy == "random":
            return random.choice(usable), keys, 0
        if strategy == "round_robin":
            channel_id = int(channel["id"])
            index = self._rr_index.get(channel_id, 0)
            chosen = usable[index % len(usable)]
            self._rr_index[channel_id] = (index + 1) % max(1, len(usable))
            return chosen, keys, 0
        if strategy == "weighted":
            weights = [max(1, int(key.get("weight") or 1)) for key in usable]
            return random.choices(usable, weights=weights, k=1)[0], keys, 0
        if strategy == "least_latency":
            chosen = min(
                usable,
                key=lambda key: (
                    int(key.get("last_latency_ms")) if key.get("last_latency_ms") is not None else 10**9,
                    int(key.get("priority") or 100),
                    int(key.get("id") or 0),
                ),
            )
            return chosen, keys, 0
        # Priority (default): lowest priority number, then account id.
        ordered = sorted(usable, key=lambda key: (int(key.get("priority") or 100), int(key.get("id") or 0)))
        return ordered[0], keys, 0

    def _decrypt_key(self, key_row: dict[str, Any]) -> str:
        if self._secret_box is None:
            return ""
        try:
            return self._secret_box.decrypt(str(key_row.get("secret_ref") or ""))
        except ValueError:
            return ""

    def _record_key_response(
        self,
        key_row: dict[str, Any] | None,
        channel: dict[str, Any] | None,
        started: float,
        status_code: int,
        headers: dict[str, str] | None,
        body: Any,
    ) -> None:
        if key_row is None or self.db is None:
            return
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        quota = parse_quota_headers(headers)
        if 200 <= status_code < 400:
            self.db.record_key_outcome(
                key_row["id"], ok=True, status_code=status_code, latency_ms=latency_ms, quota=quota
            )
        elif status_code in (429, 402):
            retry_after = parse_retry_after(header_value(headers, "retry-after"))
            seconds = retry_after if retry_after is not None else int((channel or {}).get("cooldown_seconds") or 60)
            self.db.record_key_outcome(
                key_row["id"],
                ok=False,
                status_code=status_code,
                latency_ms=latency_ms,
                rate_limited=True,
                cooldown_until=utcnow() + timedelta(seconds=max(0, seconds)),
                error=f"http_{status_code}",
                quota=quota,
            )
        else:
            self.db.record_key_outcome(
                key_row["id"],
                ok=False,
                status_code=status_code,
                latency_ms=latency_ms,
                error=_error_text(body)[:200] or f"http_{status_code}",
                quota=quota,
            )

    def _url_for(self, entry: LadderEntry) -> str:
        channel = self.channel_for(entry.provider)
        if entry.provider == "freellmapi" or channel is not None:
            return f"{self._base_url_for(entry.provider, channel)}/chat/completions"
        env_name = f"FORGECORP_{entry.provider.upper()}_BASE_URL"
        base = os.environ.get(env_name)
        if not base:
            env_name = f"{entry.provider.upper()}_BASE_URL"
            base = os.environ.get(env_name)
        if not base:
            raise ValueError(f"No base URL for provider '{entry.provider}' (set {env_name})")
        return f"{base.rstrip('/')}/chat/completions"

    def _model_for(self, entry: LadderEntry) -> str:
        prefix = f"{entry.provider}/"
        return entry.model[len(prefix):] if entry.model.startswith(prefix) else entry.model

    async def discover_models(self, *, refresh: bool = False) -> list[str]:
        """Read live model ids from FreeLLMAPI ``/v1/models`` (cached)."""
        if self._models_loaded and not refresh:
            return self.models
        headers = self.secret_proxy.authorize("freellmapi", {})
        base_url = self._models_base_url()
        client = self._client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=min(self.timeout, 10.0))
        try:
            response = await client.get(f"{base_url}/models", headers=headers)
            self.base_url = base_url
            self.last_discovery = {"status": response.status_code, "url": f"{base_url}/models"}
            if response.status_code == 200:
                body = response.json()
                items = body.get("data", body) if isinstance(body, dict) else body
                ids = [
                    str(item.get("id"))
                    for item in items
                    if isinstance(item, dict) and item.get("id")
                ]
                if ids:
                    self.models = ids
                    self._models_loaded = True
                    self.last_discovery["models_count"] = len(ids)
            else:
                self.last_discovery["error"] = f"http_{response.status_code}"
                self.last_discovery["hint"] = (
                    "FreeLLMAPI rejected the request; set FREELLMAPI_API_KEY in .env."
                    if response.status_code in (401, 403)
                    else "FreeLLMAPI returned an error; check its container logs."
                )
        except Exception as exc:  # noqa: BLE001 - offline/connection failure is non-fatal
            self.last_discovery = {
                "status": None,
                "url": f"{self.base_url}/models",
                "error": str(exc)[:160],
                "hint": "FreeLLMAPI is offline. Start it (docker compose up -d) or set FREELLMAPI_BASE_URL.",
            }
        finally:
            if owned:
                await client.aclose()
        return self.models

    async def resolve_model(self, raw_model: str) -> str:
        """Map configured/legacy model ids to a model that exists on the server."""
        if not self._models_loaded:
            await self.discover_models()
        if not self.models:
            return LEGACY_MODEL_ALIASES.get(raw_model, raw_model)
        if raw_model in self.models:
            return raw_model
        alias = LEGACY_MODEL_ALIASES.get(raw_model)
        if alias and alias in self.models:
            return alias
        for candidate in MODEL_FALLBACK_ORDER:
            if candidate in self.models:
                return candidate
        return self.models[0]

    async def health(self) -> dict[str, Any]:
        await self.discover_models(refresh=True)
        return {
            "base_url": self.base_url,
            "live": bool(self.models),
            "models_count": len(self.models),
            "sample": self.models[:5],
            **self.last_discovery,
        }

    async def send(self, entry: LadderEntry, request: dict[str, Any]) -> TransportResponse:
        channel = self.channel_for(entry.provider)
        key_row: dict[str, Any] | None = None
        if channel is not None and self.db is not None:
            key_row, all_keys, cooldown_seconds = self._select_key(channel)
            if all_keys and key_row is None:
                return TransportResponse(
                    status_code=429,
                    headers={"retry-after": str(cooldown_seconds)},
                    body={"error": {"message": "all provider keys are cooling down"}},
                )
        headers = self.secret_proxy.authorize(entry.provider, {"Content-Type": "application/json"})
        model = self._model_for(entry)
        if channel:
            mapping = channel.get("model_mapping") or {}
            if isinstance(mapping, dict):
                model = str(mapping.get(model) or mapping.get(entry.model) or model)
        if entry.provider == "freellmapi":
            model = await self.resolve_model(model)
        if key_row is not None:
            secret = self._decrypt_key(key_row)
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
        payload: dict[str, Any] = {
            "model": model,
            "messages": request.get("messages", []),
        }
        if request.get("tools"):
            payload["tools"] = normalize_tools(request["tools"])
        if request.get("temperature") is not None:
            payload["temperature"] = request["temperature"]
        if request.get("max_tokens") is not None:
            payload["max_tokens"] = request["max_tokens"]
        if request.get("response_format") is not None:
            payload["response_format"] = request["response_format"]

        try:
            url = self._url_for(entry)
        except ValueError as exc:
            return TransportResponse(status_code=501, body={"error": {"message": str(exc)}})

        started = time.monotonic()
        try:
            if self._client is not None:
                response = await self._client.post(url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(url, json=payload, headers=headers)
        except Exception as exc:  # noqa: BLE001 - record failure then let router fail over
            if key_row is not None and self.db is not None:
                self.db.record_key_outcome(
                    key_row["id"], ok=False, latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                    error=str(exc)[:200],
                )
            raise
        try:
            body = response.json()
        except ValueError:
            body = response.text
        response_headers = {str(k).lower(): v for k, v in response.headers.items()}
        self._record_key_response(key_row, channel, started, response.status_code, response_headers, body)
        return TransportResponse(
            status_code=response.status_code,
            headers=response_headers,
            body=body,
        )


def extract_content(body: Any) -> str:
    """Extract assistant text from an OpenAI-compatible response body."""
    if isinstance(body, str):
        return body
    if not isinstance(body, dict):
        return ""
    choices = body.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [part.get("text", "") for part in content if isinstance(part, dict)]
            return "".join(parts)
    if isinstance(body.get("content"), str):
        return body["content"]
    if isinstance(body.get("output_text"), str):
        return body["output_text"]
    return ""


class CapabilityRouter:
    """Tier-aware router with sticky affinity and SQLite cooldowns."""

    def __init__(
        self,
        db: Database,
        registry: RoleRegistry | None = None,
        transport: Transport | RouterTransport | None = None,
        *,
        secret_proxy: SecretProxy | None = None,
        default_cooldown_seconds: int = 60,
        max_consecutive_errors: int = 3,
        now_fn: Callable[[], datetime] = utcnow,
    ) -> None:
        self.db = db
        self.registry = registry or load_roles()
        self.secret_proxy = secret_proxy or SecretProxy()
        if transport is None:
            transport = FreeLLMAPITransport(secret_proxy=self.secret_proxy, db=self.db, secret_box=None)
        self.transport = transport
        self.default_cooldown_seconds = default_cooldown_seconds
        self.max_consecutive_errors = max_consecutive_errors
        self._now = now_fn
        self._sticky: dict[str, str] = {}
        self._consecutive_errors: dict[str, int] = {}
        self._role_runtime: dict[str, dict[str, Any]] = {}

    def _normalize_provider_slug(self, raw_slug: str) -> str:
        slug = str(raw_slug or "").strip().lower()
        if slug.startswith("custom:"):
            slug = slug.split(":", 1)[1]
        mapped = provider_catalog.LEGACY_PROVIDER_ALIASES.get(slug, slug)
        if provider_catalog.catalog_entry(mapped) is not None:
            return mapped
        return "freellmapi"

    def _record_role_runtime(self, role_name: str, entry: LadderEntry, latency_ms: int) -> None:
        slug = self._normalize_provider_slug(entry.provider)
        info = provider_catalog.catalog_entry(slug)
        self._role_runtime[role_name] = {
            "provider_slug": slug,
            "provider_name": (info or {}).get("name") or slug,
            "model_id": entry.model,
            "latency_ms": max(0, int(latency_ms)),
            "updated_at": iso(self._now()),
        }

    def resolve_role_runtime(self, role_name: str) -> dict[str, Any]:
        """Return live provider/model/latency metadata for a role with a valid local logo slug."""
        cached = self._role_runtime.get(role_name)
        if cached:
            return dict(cached)
        # Check enabled DB provider channels first if a role has no recorded completion yet.
        channels = self.db.list_provider_channels() if self.db is not None else []
        now_iso = iso(self._now())
        for channel in channels:
            if not channel.get("enabled"):
                continue
            provider_type = str(channel.get("provider_type") or "")
            if provider_catalog.provider_category(provider_type) == "search":
                continue
            keys = self.db.list_provider_keys(int(channel["id"]))
            active_key = next(
                (
                    k for k in keys
                    if k.get("enabled") and not (k.get("cooldown_until") and str(k["cooldown_until"]) > now_iso)
                ),
                None,
            )
            slug = self._normalize_provider_slug(provider_type)
            entry_info = provider_catalog.catalog_entry(slug)
            if active_key is not None or (entry_info and entry_info.get("auth_mode") == "no_key"):
                latency = int(active_key.get("last_latency_ms") or 0) if active_key else 0
                custom_models = (active_key or {}).get("custom_models") or []
                model_id = (
                    str(custom_models[0])
                    if isinstance(custom_models, list) and custom_models
                    else FAST_COORDINATOR_MODELS.get(slug, "auto")
                )
                return {
                    "provider_slug": slug,
                    "provider_name": (entry_info or {}).get("name") or slug,
                    "model_id": model_id,
                    "latency_ms": latency,
                    "updated_at": None,
                }
        # Fallback to role's primary ladder entry.
        role_cfg = self.registry.roles.get(role_name)
        if role_cfg and role_cfg.ladder:
            primary = role_cfg.ladder[0]
            slug = self._normalize_provider_slug(primary.provider)
            entry_info = provider_catalog.catalog_entry(slug)
            return {
                "provider_slug": slug,
                "provider_name": (entry_info or {}).get("name") or slug,
                "model_id": primary.model,
                "latency_ms": 0,
                "updated_at": None,
            }
        entry_info = provider_catalog.catalog_entry("freellmapi")
        return {
            "provider_slug": "freellmapi",
            "provider_name": (entry_info or {}).get("name") or "ORX Gateway",
            "model_id": "auto:coding-tested",
            "latency_ms": 0,
            "updated_at": None,
        }

    def select_fast_coordinator_candidates(
        self,
        *,
        override_provider: str | None = None,
        override_model: str | None = None,
        max_latency_ms: int = 2000,
    ) -> list[LadderEntry]:
        """Rank fast low-latency candidates for the Boardroom floor coordinator."""
        ordered: list[LadderEntry] = []
        seen: set[str] = set()

        def _push(entry: LadderEntry) -> None:
            if entry.channel_key not in seen:
                seen.add(entry.channel_key)
                ordered.append(entry)

        # 1. Explicit override from Boardroom settings.
        if override_provider or override_model:
            prov = self._normalize_provider_slug(override_provider or "groq") if override_provider else ""
            if not prov and override_model and "/" in override_model:
                prov = self._normalize_provider_slug(override_model.split("/", 1)[0])
            if not prov:
                prov = "freellmapi"
            model_id = (override_model or FAST_COORDINATOR_MODELS.get(prov) or "auto").strip()
            _push(LadderEntry(tier="fast", harness="floor_coordinator", model=model_id, provider=prov))

        # 2. Enabled healthy provider channels ranked by latency (< max_latency_ms) then FAST_COORDINATOR_PROVIDERS.
        ranked: list[tuple[tuple[int, int, int], LadderEntry]] = []
        channels = self.db.list_provider_channels() if self.db is not None else []
        now_iso = iso(self._now())
        for channel in channels:
            if not channel.get("enabled"):
                continue
            raw_type = str(channel.get("provider_type") or "").strip().lower()
            if not raw_type or provider_catalog.provider_category(raw_type) == "search":
                continue
            slug = self._normalize_provider_slug(raw_type)
            entry_info = provider_catalog.catalog_entry(slug)
            keys = self.db.list_provider_keys(int(channel["id"]))
            active_keys = [
                k for k in keys
                if k.get("enabled") and not (k.get("cooldown_until") and str(k["cooldown_until"]) > now_iso)
            ]
            is_no_key = bool(entry_info and entry_info.get("auth_mode") == "no_key")
            if not active_keys and not is_no_key:
                continue
            latencies = [int(k["last_latency_ms"]) for k in active_keys if k.get("last_latency_ms") is not None and int(k["last_latency_ms"]) > 0]
            best_latency = min(latencies) if latencies else 0
            is_fast_measured = 0 if (0 < best_latency < max_latency_ms) else 1
            try:
                prov_rank = FAST_COORDINATOR_PROVIDERS.index(slug)
            except ValueError:
                prov_rank = len(FAST_COORDINATOR_PROVIDERS)
            sort_latency = best_latency if best_latency > 0 else 999999
            model_id = FAST_COORDINATOR_MODELS.get(slug)
            if not model_id:
                first_custom = next((k.get("custom_models") for k in active_keys if k.get("custom_models")), None)
                model_id = str(first_custom[0]) if isinstance(first_custom, list) and first_custom else "auto"
            entry = LadderEntry(
                tier="fast",
                harness="floor_coordinator",
                model=model_id,
                provider=slug,
            )
            ranked.append(((is_fast_measured, prov_rank, sort_latency), entry))

        ranked.sort(key=lambda item: item[0])
        for _, entry in ranked:
            _push(entry)

        # 3. Append deduplicated CTO ladder candidates so tests/mocks always have candidates.
        if "cto" in self.registry.roles:
            for entry in self.candidates("cto"):
                _push(entry)
        return ordered

    async def complete_floor_coordinator(
        self,
        messages: list[dict[str, Any]],
        *,
        override_provider: str | None = None,
        override_model: str | None = None,
        attempt_timeout: float = 8.0,
        total_timeout: float = 10.0,
        temperature: float = 0.2,
        max_tokens: int = 700,
    ) -> RouterResult:
        """Fast-lane JSON-strict completion with immediate failover and strict deadlines."""
        candidates = self.select_fast_coordinator_candidates(
            override_provider=override_provider,
            override_model=override_model,
        )
        if not candidates:
            raise AllChannelsExhausted("floor_coordinator", [], self.cooldowns("cto", self._now()) if "cto" in self.registry.roles else {})

        deadline = time.monotonic() + max(0.5, float(total_timeout))
        attempts: list[Attempt] = []
        prepared_messages = [dict(m) for m in messages]

        for entry in candidates:
            remaining = deadline - time.monotonic()
            if remaining <= 0.05:
                break
            current = self._now()
            if self.db.is_cooled_down(entry.channel_key, current):
                continue
            request: dict[str, Any] = {
                "messages": prepared_messages,
                "role": "floor_coordinator",
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if entry.provider in JSON_OBJECT_PROVIDERS:
                request["response_format"] = {"type": "json_object"}
            started = time.monotonic()
            try:
                response = await asyncio.wait_for(
                    self._send(entry, request),
                    timeout=min(max(0.2, float(attempt_timeout)), remaining),
                )
            except asyncio.TimeoutError:
                attempts.append(Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, 504, error="timeout"))
                continue
            except Exception as exc:  # noqa: BLE001 - immediate failover in fast-lane
                attempts.append(Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, 599, error=str(exc)[:180]))
                continue

            latency_ms = max(0, int((time.monotonic() - started) * 1000))
            if 200 <= response.status_code < 400:
                content = extract_content(response.body)
                if content.strip():
                    self._record_role_runtime("floor_coordinator", entry, latency_ms)
                    attempts.append(Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, response.status_code))
                    self.db.audit(
                        "router.success",
                        actor="floor_coordinator",
                        target=entry.channel_key,
                        detail={"tier": "fast", "attempts": len(attempts), "latency_ms": latency_ms},
                    )
                    return RouterResult(
                        role="floor_coordinator",
                        entry=entry,
                        response=response,
                        content=content,
                        attempts=attempts,
                        switched=len(attempts) > 1,
                    )
                attempts.append(Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, response.status_code, error="empty_content"))
                continue

            attempts.append(Attempt(
                entry.channel_key, entry.tier, entry.harness, entry.model,
                response.status_code, error=_error_text(response.body)[:180],
            ))
            if is_quota_response(response):
                retry_after = parse_retry_after(header_value(response.headers, "retry-after"), current)
                seconds = retry_after if retry_after is not None else self.default_cooldown_seconds
                self.db.set_cooldown(
                    entry.channel_key,
                    cooldown_until=current + timedelta(seconds=seconds),
                    retry_after_seconds=retry_after,
                    channel=f"{entry.provider}:{entry.harness}",
                    provider=entry.provider,
                    model=entry.model,
                    reason=f"http_{response.status_code}",
                )

        raise AllChannelsExhausted("floor_coordinator", attempts, self.cooldowns("cto", self._now()) if "cto" in self.registry.roles else {})

    # ----------------------------------------------------------- selection
    def role(self, role_name: str) -> RoleConfig:
        try:
            return self.registry.roles[role_name]
        except KeyError as exc:
            raise KeyError(f"Unknown role: {role_name}") from exc

    def sticky_channel(self, role_name: str) -> str | None:
        return self._sticky.get(role_name)

    def candidates(self, role_name: str, now: datetime | None = None) -> list[LadderEntry]:
        """Usable channels in priority order: sticky first, then ladder order."""
        current = now or self._now()
        role = self.role(role_name)
        allowed = [
            entry
            for entry in role.ladder
            if not role.allowed_harnesses or entry.harness in role.allowed_harnesses
        ]
        sticky_key = self._sticky.get(role_name)
        ordered: list[LadderEntry] = []
        if sticky_key:
            sticky_entry = next((e for e in allowed if e.channel_key == sticky_key), None)
            if sticky_entry and not self.db.is_cooled_down(sticky_key, current):
                ordered.append(sticky_entry)
        for entry in allowed:
            if entry in ordered:
                continue
            if not self.db.is_cooled_down(entry.channel_key, current):
                ordered.append(entry)
        return ordered

    def cooldowns(self, role_name: str, now: datetime | None = None) -> dict[str, str]:
        current = now or self._now()
        result: dict[str, str] = {}
        for entry in self.role(role_name).ladder:
            row = self.db.get_cooldown(entry.channel_key)
            if row and row["cooldown_until"] > iso(current):
                result[entry.channel_key] = row["cooldown_until"]
        return result

    def _send(self, entry: LadderEntry, request: dict[str, Any]) -> Awaitable[TransportResponse]:
        if callable(self.transport):
            return self.transport(entry, request)
        return self.transport.send(entry, request)  # type: ignore[union-attr]

    async def available_models(self, *, refresh: bool = False) -> list[str]:
        """Return live model ids when the transport supports discovery."""
        discover = getattr(self.transport, "discover_models", None)
        if discover is None:
            return []
        return await discover(refresh=refresh)

    async def provider_health(self) -> dict[str, Any]:
        health = getattr(self.transport, "health", None)
        if health is None:
            return {"live": None, "provider": "custom_transport"}
        return await health()

    # -------------------------------------------------------------- override
    async def complete_channel(
        self,
        role_name: str,
        messages: list[dict[str, Any]],
        *,
        model: str,
        harness: str | None = None,
        **extra: Any,
    ) -> RouterResult:
        """Run one completion on an explicit model/harness chosen by the user."""
        check_spend_guardrails(self.db, role_name)
        now = self._now()
        role = self.role(role_name)
        harness_name = harness or role.preferred_harness or "opencode"
        if model.startswith("freellmapi/") or harness_name == "opencode" and "/" not in model:
            provider = "freellmapi"
            model_id = model if model.startswith("freellmapi/") else f"freellmapi/{model}"
        elif "/" in model:
            prefix = model.split("/", 1)[0]
            provider = prefix
            model_id = model
        else:
            provider = harness_name
            model_id = model
        entry = LadderEntry(
            tier=role.preferred_tier or "strong",
            harness=harness_name,
            model=model_id,
            provider=provider,
        )
        attempts = [Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, 0)]
        if self.db.is_cooled_down(entry.channel_key, now):
            raise AllChannelsExhausted(role_name, [], {entry.channel_key: self.cooldowns(role_name, now).get(entry.channel_key, "")})
        prepared: list[dict[str, Any]] = []
        for message in messages:
            item = dict(message)
            if isinstance(item.get("content"), str) and message.get("role") in {"tool", "function"}:
                item["content"] = truncate_tool_output(item["content"])
            prepared.append(item)
        request: dict[str, Any] = {"messages": prepared, "role": role_name}
        for key in ("temperature", "max_tokens", "response_format"):
            if extra.get(key) is not None:
                request[key] = extra[key]
        started = time.monotonic()
        try:
            response = await self._send(entry, request)
        except Exception as exc:  # noqa: BLE001 - network failure behaves like 599
            response = TransportResponse(status_code=599, body={"error": {"message": str(exc)}})
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        attempts[0].status_code = response.status_code
        if 200 <= response.status_code < 400:
            self._sticky[role_name] = entry.channel_key
            self._record_role_runtime(role_name, entry, latency_ms)
            content_out = extract_content(response.body)
            usage = response.body.get("usage") if isinstance(response.body, dict) else None
            pt = int((usage or {}).get("prompt_tokens") or 0)
            ct = int((usage or {}).get("completion_tokens") or 0)
            if pt == 0 and ct == 0:
                pt = max(1, sum(len(str(m.get("content") or "")) for m in prepared) // 4)
                ct = max(0, len(content_out) // 4)
            try:
                record_llm_spend(self.db, role_name, provider_slug=entry.provider, model_id=entry.model, prompt_tokens=pt, completion_tokens=ct)
            except Exception:  # noqa: BLE001 - accounting never breaks a completed call
                pass
            self.db.audit(
                "router.success",
                actor=role_name,
                target=entry.channel_key,
                detail={"tier": entry.tier, "attempts": 1, "override": True},
            )
            return RouterResult(
                role=role_name,
                entry=entry,
                response=response,
                content=content_out,
                attempts=attempts,
                switched=False,
            )
        if is_quota_response(response):
            retry_after = parse_retry_after(header_value(response.headers, "retry-after"), now)
            seconds = retry_after if retry_after is not None else self.default_cooldown_seconds
            self.db.set_cooldown(
                entry.channel_key,
                cooldown_until=now + timedelta(seconds=seconds),
                retry_after_seconds=retry_after,
                channel=f"{entry.provider}:{entry.harness}",
                provider=entry.provider,
                model=entry.model,
                reason=f"http_{response.status_code}",
            )
            attempts[0].error = "quota_or_rate_limit"
        else:
            attempts[0].error = _error_text(response.body)[:200]
        raise AllChannelsExhausted(role_name, attempts, self.cooldowns(role_name, self._now()))

    # ------------------------------------------------------------- complete
    async def complete(
        self,
        role_name: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        **extra: Any,
    ) -> RouterResult:
        check_spend_guardrails(self.db, role_name)
        now = self._now()
        candidates = self.candidates(role_name, now)
        if not candidates:
            raise AllChannelsExhausted(role_name, [], self.cooldowns(role_name, now))

        sticky_before = self._sticky.get(role_name)
        attempts: list[Attempt] = []
        prepared_messages: list[dict[str, Any]] = []
        for message in messages:
            item = dict(message)
            if isinstance(item.get("content"), str) and message.get("role") in {"tool", "function"}:
                item["content"] = truncate_tool_output(item["content"])
            prepared_messages.append(item)
        request: dict[str, Any] = {"messages": prepared_messages, "role": role_name}
        if tools:
            request["tools"] = normalize_tools(tools)
        for key in ("temperature", "max_tokens", "response_format"):
            if extra.get(key) is not None:
                request[key] = extra[key]
        if "temper" in extra:
            request["temper"] = extra["temper"]

        # First pass naturally tries same-tier fallbacks because the ladder is
        # tier-ordered; a failed channel is cooled down so it is skipped.
        index = 0
        while index < len(candidates):
            entry = candidates[index]
            current = self._now()
            if self.db.is_cooled_down(entry.channel_key, current):
                index += 1
                continue
            started = time.monotonic()
            try:
                response = await self._send(entry, request)
            except Exception as exc:  # network/timeout behave like a transient 5xx
                response = TransportResponse(status_code=599, body={"error": {"message": str(exc)}})
            latency_ms = max(0, int((time.monotonic() - started) * 1000))

            if 200 <= response.status_code < 400:
                self._sticky[role_name] = entry.channel_key
                self._consecutive_errors[entry.channel_key] = 0
                self._record_role_runtime(role_name, entry, latency_ms)
                content_out = extract_content(response.body)
                usage = response.body.get("usage") if isinstance(response.body, dict) else None
                pt = int((usage or {}).get("prompt_tokens") or 0)
                ct = int((usage or {}).get("completion_tokens") or 0)
                if pt == 0 and ct == 0:
                    pt = max(1, sum(len(str(m.get("content") or "")) for m in prepared_messages) // 4)
                    ct = max(0, len(content_out) // 4)
                try:
                    record_llm_spend(self.db, role_name, provider_slug=entry.provider, model_id=entry.model, prompt_tokens=pt, completion_tokens=ct)
                except Exception:  # noqa: BLE001 - accounting never breaks a completed call
                    pass
                attempts.append(Attempt(entry.channel_key, entry.tier, entry.harness, entry.model, response.status_code))
                self.db.audit(
                    "router.success",
                    actor=role_name,
                    target=entry.channel_key,
                    detail={"tier": entry.tier, "attempts": len(attempts)},
                )
                return RouterResult(
                    role=role_name,
                    entry=entry,
                    response=response,
                    content=content_out,
                    attempts=attempts,
                    switched=bool(sticky_before and sticky_before != entry.channel_key) or len(attempts) > 1,
                )

            if is_quota_response(response):
                retry_after = parse_retry_after(header_value(response.headers, "retry-after"), current)
                seconds = retry_after if retry_after is not None else self.default_cooldown_seconds
                until = current + timedelta(seconds=seconds)
                self.db.set_cooldown(
                    entry.channel_key,
                    cooldown_until=until,
                    retry_after_seconds=retry_after,
                    channel=f"{entry.provider}:{entry.harness}",
                    provider=entry.provider,
                    model=entry.model,
                    reason=f"http_{response.status_code}",
                )
                self._consecutive_errors[entry.channel_key] = 0
                if self._sticky.get(role_name) == entry.channel_key:
                    self._sticky.pop(role_name, None)
                attempts.append(
                    Attempt(entry.channel_key, entry.tier, entry.harness, entry.model,
                            response.status_code, error="quota_or_rate_limit")
                )
                self.db.audit(
                    "router.cooldown",
                    actor=role_name,
                    target=entry.channel_key,
                    detail={"seconds": seconds, "retry_after": retry_after, "status": response.status_code},
                )
                index += 1
                continue

            # Transient/non-quota error: keep affinity until 3 consecutive errors.
            self._consecutive_errors[entry.channel_key] = self._consecutive_errors.get(entry.channel_key, 0) + 1
            attempts.append(
                Attempt(entry.channel_key, entry.tier, entry.harness, entry.model,
                        response.status_code, error=_error_text(response.body)[:200])
            )
            if self._consecutive_errors[entry.channel_key] >= self.max_consecutive_errors:
                until = current + timedelta(seconds=self.default_cooldown_seconds)
                self.db.set_cooldown(
                    entry.channel_key,
                    cooldown_until=until,
                    retry_after_seconds=None,
                    channel=f"{entry.provider}:{entry.harness}",
                    provider=entry.provider,
                    model=entry.model,
                    reason="consecutive_errors",
                )
                self._consecutive_errors[entry.channel_key] = 0
                if self._sticky.get(role_name) == entry.channel_key:
                    self._sticky.pop(role_name, None)
                index += 1

        raise AllChannelsExhausted(role_name, attempts, self.cooldowns(role_name, self._now()))
