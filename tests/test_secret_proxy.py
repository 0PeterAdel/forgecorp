"""Tests for secret isolation and redaction."""

from __future__ import annotations

from forgecorp.routing.secret_proxy import (
    SecretProxy,
    SecretVault,
    build_agent_env,
    is_dummy_token,
    make_dummy_token,
    redact_secrets,
)


def test_dummy_tokens_have_local_prefix() -> None:
    token = make_dummy_token("session-1")
    assert token.startswith("fc-local-")
    assert is_dummy_token(token)
    assert token != make_dummy_token("session-1")
    assert not is_dummy_token("sk-real")


def test_redacts_common_secret_shapes() -> None:
    real_values = ["custom-secret-value-123456"]
    sample = "\n".join(
        [
            "Authorization: Bearer abcdef1234567890",
            "OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz123456",
            "github token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            "aws AKIAIOSFODNN7EXAMPLE",
            "gemini AIzaSyA1234567890abcdefghijklmnopqrstuv",
            "api_key: supersecret",
            "password=hunter22",
            "postgres://user:topsecret@db.local:5432/app",
            "inline value custom-secret-value-123456 end",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
        ]
    )
    redacted = redact_secrets(sample, real_values)
    for forbidden in (
        "abcdef1234567890",
        "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "AKIAIOSFODNN7EXAMPLE",
        "AIzaSyA1234567890abcdefghijklmnopqrstuv",
        "supersecret",
        "hunter22",
        "topsecret",
        "custom-secret-value-123456",
        "MIIEpAIBAAKCAQEA",
    ):
        assert forbidden not in redacted
    assert "api_key: [REDACTED]" in redacted
    assert redact_secrets(redacted, real_values) == redacted  # idempotent


def test_agent_env_gets_dummy_tokens_not_real_keys() -> None:
    base_env = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "OPENAI_API_KEY": "sk-real-openai-key-1234567890",
        "GEMINI_API_KEY": "AIzaRealGeminiKey1234567890",
        "MY_SERVICE_TOKEN": "real-token-value",
        "FORGECORP_PROFILE": "minimal-vps",
        "RANDOM_VAR": "keep-out",
    }
    env = build_agent_env("session-42", base_env)
    assert env["PATH"] == "/usr/bin"
    assert env["FORGECORP_PROFILE"] == "minimal-vps"
    assert env["FORGECORP_AGENT_SESSION"] == "session-42"
    assert env["OPENAI_API_KEY"].startswith("fc-local-")
    assert env["GEMINI_API_KEY"].startswith("fc-local-")
    assert env["MY_SERVICE_TOKEN"].startswith("fc-local-")
    assert "sk-real" not in env["OPENAI_API_KEY"]
    assert "RANDOM_VAR" not in env


def test_vault_and_proxy_inject_real_key_router_side() -> None:
    env = {"OPENAI_API_KEY": "sk-real-openai-key-1234567890", "GEMINI_LIVE_API_KEY": "AIzaLive"}
    vault = SecretVault(env)
    proxy = SecretProxy(vault)
    headers = proxy.authorize("openai", {"Content-Type": "application/json"})
    assert headers["Authorization"] == "Bearer sk-real-openai-key-1234567890"
    assert headers["Content-Type"] == "application/json"
    assert "sk-real-openai-key-1234567890" not in proxy.redact("key is sk-real-openai-key-1234567890")
    # Dummy values are never stored in the vault.
    assert SecretVault({"OPENAI_API_KEY": "fc-local-abc"}).get("OPENAI_API_KEY") is None
