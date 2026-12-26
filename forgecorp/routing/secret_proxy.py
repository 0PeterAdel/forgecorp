"""Secret isolation and log redaction.

Agent processes only ever see dummy ``fc-local-*`` tokens. Real provider keys
stay inside the router/proxy layer and are resolved at request time from the
process environment. Every log or recovery payload passes through redaction.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
from typing import Iterable, Mapping

DUMMY_TOKEN_PREFIX = "fc-local-"

# Environment names that carry real provider credentials. Agent processes get
# dummy values for these names, never the real ones.
SECRET_ENV_NAMES: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GEMINI_LIVE_API_KEY",
    "GROQ_API_KEY",
    "FREELLMAPI_API_KEY",
    "COMPOSIO_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "FORGECORP_A2A_TOKEN",
)

_REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization headers and bearer tokens.
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{6,}"), r"\1" + _REDACTED),
    (re.compile(r"(?i)(Basic\s+)[A-Za-z0-9+/=]{8,}"), r"\1" + _REDACTED),
    # Well-known provider token shapes.
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{10,}"), "sk-" + _REDACTED),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), "gh_" + _REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "github_pat_" + _REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA" + _REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "xox-" + _REDACTED),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "AIza" + _REDACTED),
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}"), "gsk_" + _REDACTED),
    (re.compile(r"\btg_[A-Za-z0-9_-]{20,}"), "tg_" + _REDACTED),
    # Telegram bot token shape: <digits>:<35 chars>.
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "telegram:" + _REDACTED),
    # PEM private key blocks.
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "-----BEGIN PRIVATE KEY-----" + _REDACTED + "-----END PRIVATE KEY-----",
    ),
    # Generic key=value / key: value assignments for sensitive names.
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|secret|password|passwd|client[_-]?secret)\b[\"']?\s*[:=]\s*[\"']?)([^\s\"',;}]{4,})"
        ),
        r"\1" + _REDACTED,
    ),
    # URL credentials: scheme://user:pass@host
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)(@)"), r"\1" + _REDACTED + r"\3"),
)


def make_dummy_token(session_id: str | None = None) -> str:
    """Create a non-sensitive local token prefix used for agent environments."""
    seed = (session_id or "") + secrets.token_hex(12)
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    return f"{DUMMY_TOKEN_PREFIX}{digest}"


def is_dummy_token(value: str | None) -> bool:
    return bool(value and value.startswith(DUMMY_TOKEN_PREFIX))


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Remove credentials from text. Safe to call repeatedly (idempotent)."""
    if not text:
        return text
    result = text
    # Replace exact secret values first so arbitrary key formats are covered.
    replacements = sorted(
        {s for s in extra_secrets if s and len(s) >= 8}, key=len, reverse=True
    )
    for secret in replacements:
        result = result.replace(secret, _REDACTED)
    for pattern, replacement in _PATTERNS:
        result = pattern.sub(replacement, result)
    return result


class SecretVault:
    """Holds real credentials inside the router layer only."""

    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        env = os.environ if values is None else values
        self._values: dict[str, str] = {}
        for name in SECRET_ENV_NAMES:
            value = env.get(name, "")
            if value and not is_dummy_token(value):
                self._values[name] = value

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def resolve_provider_key(self, provider: str) -> str | None:
        mapping = {
            "freellmapi": "FREELLMAPI_API_KEY",
            "openai": "OPENAI_API_KEY",
            "codex": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "claude": "ANTHROPIC_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "agy": "GEMINI_API_KEY",
            "groq": "GROQ_API_KEY",
            "composio": "COMPOSIO_API_KEY",
            "telegram": "TELEGRAM_BOT_TOKEN",
        }
        env_name = mapping.get(provider.lower())
        if env_name is None:
            env_name = f"{provider.upper()}_API_KEY"
        return self._values.get(env_name)

    @property
    def known_values(self) -> list[str]:
        return list(self._values.values())


def build_agent_env(
    session_id: str | None = None,
    base_env: Mapping[str, str] | None = None,
    *,
    extra_allowed: Iterable[str] = (),
) -> dict[str, str]:
    """Return an environment safe to pass to an agent subprocess.

    Secret-looking variables are replaced with dummy ``fc-local-*`` tokens.
    Harness session variables that do not match credential names are preserved.
    """
    source = dict(os.environ if base_env is None else base_env)
    allowed = {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TERM", "SHELL", "TMPDIR", *extra_allowed}
    safe: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        is_secret_name = any(
            marker in upper
            for marker in ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "PRIVATE_KEY")
        )
        if key in SECRET_ENV_NAMES or is_secret_name:
            safe[key] = make_dummy_token(f"{session_id}:{key}" if session_id else key)
        elif key in allowed or key.startswith(("FORGECORP_", "OPENCODE_", "CODEX_", "AGY_", "CLAUDE_", "MCP_", "XDG_")):
            safe[key] = value
    safe.setdefault("PATH", source.get("PATH", ""))
    safe.setdefault("FORGECORP_AGENT_SESSION", session_id or make_dummy_token())
    return safe


class SecretProxy:
    """Router-side helper that injects real keys into outgoing requests."""

    def __init__(self, vault: SecretVault | None = None) -> None:
        self.vault = vault or SecretVault()

    def authorize(self, provider: str, headers: dict[str, str] | None = None) -> dict[str, str]:
        result = dict(headers or {})
        key = self.vault.resolve_provider_key(provider)
        if key:
            result["Authorization"] = f"Bearer {key}"
        return result

    def redact(self, text: str) -> str:
        return redact_secrets(text, self.vault.known_values)
