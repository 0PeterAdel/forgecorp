"""ORX-native unified gateway: multi-account routing plus OpenAI/Anthropic bridges.

The gateway authenticates local agents with an ORX Unified API key, selects a
provider and account by rotation strategy, honors 429 / Retry-After cooldowns,
captures quota headers, and translates between the OpenAI and Anthropic wire
formats when a provider speaks the other protocol.
"""

from __future__ import annotations

import random
import secrets
import time
import uuid
from datetime import timedelta
from typing import Any

import httpx

from forgecorp.core.db import Database, iso, parse_iso, utcnow
from forgecorp.core.secrets import SecretBox, mask_secret
from forgecorp.routing import provider_catalog
from forgecorp.routing.ladder import header_value, parse_quota_headers, parse_retry_after

UNIFIED_KEY_PREFIX = "orx_"
_rr_index: dict[int, int] = {}


# ------------------------------------------------------------------ unified key
def _plain_key(row: dict[str, Any] | None, box: SecretBox) -> str:
    if not row:
        return ""
    try:
        return box.decrypt(str(row.get("encrypted_key") or ""))
    except ValueError:
        return ""


def ensure_unified_key(db: Database, box: SecretBox) -> dict[str, Any]:
    row = db.get_unified_key_row()
    if row is not None and row.get("encrypted_key"):
        return row
    raw = UNIFIED_KEY_PREFIX + secrets.token_urlsafe(24)
    return db.save_unified_key_row(
        encrypted_key=box.encrypt(raw),
        masked_key=mask_secret(raw),
        require_auth_localhost=False,
        anthropic_aliases={
            "claude-opus": "",
            "claude-sonnet": "",
            "claude-haiku": "",
        },
    )


def rotate_unified_key(db: Database, box: SecretBox) -> tuple[str, dict[str, Any]]:
    raw = UNIFIED_KEY_PREFIX + secrets.token_urlsafe(24)
    row = db.save_unified_key_row(
        encrypted_key=box.encrypt(raw),
        masked_key=mask_secret(raw),
        require_auth_localhost=bool((db.get_unified_key_row() or {}).get("require_auth_localhost")),
        anthropic_aliases=(db.get_unified_key_row() or {}).get("anthropic_aliases") or {},
    )
    return raw, row


def reveal_unified_key(db: Database, box: SecretBox) -> tuple[str, dict[str, Any]]:
    row = ensure_unified_key(db, box)
    return _plain_key(row, box), row


def resolve_anthropic_alias(row: dict[str, Any] | None, model: str) -> str:
    if not row:
        return model
    aliases = row.get("anthropic_aliases") or {}
    if isinstance(aliases, str):
        try:
            import json

            aliases = json.loads(aliases)
        except (TypeError, ValueError):
            aliases = {}
    if not isinstance(aliases, dict):
        return model
    lowered = model.lower()
    for key, target in aliases.items():
        target_text = str(target or "").strip()
        if not target_text:
            continue
        alias = str(key).lower()
        if lowered == alias or lowered.startswith(alias + "-") or lowered.startswith(alias):
            return target_text
    return model


# -------------------------------------------------------------- account routing
def _usable_keys(db: Database, channel: dict[str, Any]) -> list[dict[str, Any]]:
    keys = [
        key for key in db.list_provider_keys(int(channel["id"]))
        if key.get("enabled")
    ]
    now = utcnow()
    usable: list[dict[str, Any]] = []
    for key in keys:
        cooldown_until = key.get("cooldown_until")
        if cooldown_until:
            try:
                if parse_iso(str(cooldown_until)) > now:
                    continue
            except (TypeError, ValueError):
                pass
        usable.append(key)
    return usable


def ordered_accounts(db: Database, channel: dict[str, Any]) -> list[dict[str, Any]]:
    usable = _usable_keys(db, channel)
    if not usable:
        return []
    strategy = str(channel.get("rotation_strategy") or "priority")
    if strategy == "round_robin":
        channel_id = int(channel["id"])
        index = _rr_index.get(channel_id, 0) % len(usable)
        _rr_index[channel_id] = (index + 1) % len(usable)
        return usable[index:] + usable[:index]
    if strategy == "weighted":
        pool = list(usable)
        ordered: list[dict[str, Any]] = []
        while pool:
            weights = [max(1, int(key.get("weight") or 1)) for key in pool]
            chosen = random.choices(pool, weights=weights, k=1)[0]
            ordered.append(chosen)
            pool.remove(chosen)
        return ordered
    if strategy == "least_latency":
        return sorted(
            usable,
            key=lambda key: (
                int(key.get("last_latency_ms")) if key.get("last_latency_ms") is not None else 10**9,
                int(key.get("priority") or 100),
                int(key.get("id") or 0),
            ),
        )
    if strategy == "random":
        shuffled = list(usable)
        random.shuffle(shuffled)
        return shuffled
    return sorted(usable, key=lambda key: (int(key.get("priority") or 100), int(key.get("id") or 0)))


def model_channels(db: Database) -> list[dict[str, Any]]:
    channels = []
    for channel in db.list_provider_channels():
        if not channel.get("enabled"):
            continue
        if provider_catalog.is_search_provider(str(channel.get("provider_type") or "")):
            continue
        channels.append(channel)
    channels.sort(key=lambda item: (int(item.get("priority") or 100), int(item.get("id") or 0)))
    return channels


def _channel_matches_prefix(channel: dict[str, Any], prefix: str) -> bool:
    provider_type = str(channel.get("provider_type") or "")
    if provider_type == prefix:
        return True
    if provider_type == f"custom:{prefix}":
        return True
    return str(channel.get("name") or "").lower() == prefix.lower()


def candidate_channels(db: Database, model: str) -> tuple[list[dict[str, Any]], str]:
    """Return ordered channels and the upstream model id."""
    channels = model_channels(db)
    prefix, sep, rest = model.partition("/")
    if sep and rest:
        matched = [channel for channel in channels if _channel_matches_prefix(channel, prefix)]
        if matched:
            return matched, rest
    # Prefer channels that declare this model in their custom model list.
    declaring: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for channel in channels:
        keys = db.list_provider_keys(int(channel["id"]))
        models: set[str] = set()
        for key in keys:
            models.update(str(item) for item in (key.get("custom_models") or []))
        for key_name in (channel.get("model_mapping") or {}).keys():
            models.add(str(key_name))
        if model in models:
            declaring.append(channel)
        else:
            others.append(channel)
    return declaring + others, model


# --------------------------------------------------------------- wire helpers
def _secret_for(key_row: dict[str, Any] | None, box: SecretBox) -> str:
    if key_row is None:
        return ""
    try:
        return box.decrypt(str(key_row.get("secret_ref") or ""))
    except ValueError:
        return ""


def _headers_for(protocol: str, secret: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if protocol == "anthropic":
        if secret:
            headers["x-api-key"] = secret
        headers["anthropic-version"] = "2023-06-01"
    elif protocol == "gemini":
        if secret:
            headers["x-goog-api-key"] = secret
            headers["Authorization"] = f"Bearer {secret}"
    elif secret:
        headers["Authorization"] = f"Bearer {secret}"
    return headers


def _channel_protocol(channel: dict[str, Any], key_row: dict[str, Any] | None) -> str:
    provider_type = str(channel.get("provider_type") or "")
    if provider_type == provider_catalog.LOCAL_UPSTREAM_SLUG:
        return "openai"
    override = str((key_row or {}).get("protocol") or "")
    if override in provider_catalog.PROTOCOLS and override != "search":
        return override
    return provider_catalog.protocol_for(provider_type)


def _channel_base_url(channel: dict[str, Any], key_row: dict[str, Any] | None) -> str:
    custom = str((key_row or {}).get("custom_base_url") or "").strip()
    if custom:
        return custom.rstrip("/")
    return str(channel.get("base_url") or "").rstrip("/")


def _completion_url(base_url: str, protocol: str) -> str:
    if protocol == "anthropic":
        return f"{base_url}/messages"
    if protocol == "gemini":
        return f"{base_url}/openai/chat/completions"
    return f"{base_url}/chat/completions"


def _text_from_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                if part.get("type") == "text":
                    parts.append(str(part.get("text") or ""))
                elif "text" in part:
                    parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


def openai_to_anthropic_request(body: dict[str, Any], model: str) -> dict[str, Any]:
    system_parts: list[str] = []
    messages: list[dict[str, Any]] = []
    for message in body.get("messages") or []:
        role = str(message.get("role") or "user")
        content = message.get("content")
        if role == "system":
            system_parts.append(_text_from_blocks(content))
            continue
        if role == "tool":
            messages.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": str(message.get("tool_call_id") or "tool"),
                    "content": _text_from_blocks(content),
                }],
            })
            continue
        if role == "assistant" and message.get("tool_calls"):
            blocks: list[dict[str, Any]] = []
            text = _text_from_blocks(content)
            if text:
                blocks.append({"type": "text", "text": text})
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                arguments = function.get("arguments") or "{}"
                try:
                    import json

                    parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
                except (TypeError, ValueError):
                    parsed = {"input": arguments}
                blocks.append({
                    "type": "tool_use",
                    "id": str(call.get("id") or f"toolu_{uuid.uuid4().hex[:16]}"),
                    "name": str(function.get("name") or "tool"),
                    "input": parsed if isinstance(parsed, dict) else {"input": parsed},
                })
            messages.append({"role": "assistant", "content": blocks})
            continue
        messages.append({"role": "assistant" if role == "assistant" else "user", "content": content})
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 1024),
        "messages": messages,
    }
    if system_parts:
        payload["system"] = "\n\n".join(part for part in system_parts if part)
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        converted = []
        for tool in tools:
            function = tool.get("function") if isinstance(tool, dict) else None
            if isinstance(function, dict):
                converted.append({
                    "name": function.get("name") or "tool",
                    "description": function.get("description") or "",
                    "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
                })
        if converted:
            payload["tools"] = converted
    return payload


def anthropic_to_openai_request(body: dict[str, Any], model: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    system = body.get("system")
    if system:
        messages.append({"role": "system", "content": _text_from_blocks(system)})
    for message in body.get("messages") or []:
        role = str(message.get("role") or "user")
        content = message.get("content")
        if isinstance(content, list):
            tool_results = [part for part in content if isinstance(part, dict) and part.get("type") == "tool_result"]
            tool_uses = [part for part in content if isinstance(part, dict) and part.get("type") == "tool_use"]
            if tool_results and role == "user":
                for item in tool_results:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": str(item.get("tool_use_id") or "tool"),
                        "content": _text_from_blocks(item.get("content")),
                    })
                continue
            if tool_uses and role == "assistant":
                messages.append({
                    "role": "assistant",
                    "content": _text_from_blocks(content),
                    "tool_calls": [{
                        "id": str(item.get("id") or f"call_{uuid.uuid4().hex[:16]}"),
                        "type": "function",
                        "function": {
                            "name": str(item.get("name") or "tool"),
                            "arguments": __import__("json").dumps(item.get("input") or {}),
                        },
                    } for item in tool_uses],
                })
                continue
            messages.append({"role": role, "content": _text_from_blocks(content)})
        else:
            messages.append({"role": role, "content": content})
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": int(body.get("max_tokens") or 1024),
    }
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        payload["tools"] = [{
            "type": "function",
            "function": {
                "name": str(tool.get("name") or "tool"),
                "description": str(tool.get("description") or ""),
                "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
            },
        } for tool in tools if isinstance(tool, dict)]
    return payload


def openai_to_anthropic_response(body: Any, model: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        body = {}
    choices = body.get("choices") or []
    message = (choices[0].get("message") if choices and isinstance(choices[0], dict) else {}) or {}
    blocks: list[dict[str, Any]] = []
    text = _text_from_blocks(message.get("content"))
    if text:
        blocks.append({"type": "text", "text": text})
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        try:
            arguments = __import__("json").loads(function.get("arguments") or "{}")
        except (TypeError, ValueError):
            arguments = {}
        blocks.append({
            "type": "tool_use",
            "id": str(call.get("id") or f"toolu_{uuid.uuid4().hex[:16]}"),
            "name": str(function.get("name") or "tool"),
            "input": arguments if isinstance(arguments, dict) else {},
        })
    usage = body.get("usage") or {}
    stop_reason = "end_turn"
    finish = (choices[0].get("finish_reason") if choices and isinstance(choices[0], dict) else None)
    if finish == "length":
        stop_reason = "max_tokens"
    elif finish == "tool_calls" or any(block.get("type") == "tool_use" for block in blocks):
        stop_reason = "tool_use"
    return {
        "id": str(body.get("id") or f"msg_{uuid.uuid4().hex[:20]}"),
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": blocks or [{"type": "text", "text": ""}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        },
    }


def anthropic_to_openai_response(body: Any, model: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        body = {}
    content = body.get("content") or []
    text = _text_from_blocks(content)
    tool_calls = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            tool_calls.append({
                "id": str(block.get("id") or f"call_{uuid.uuid4().hex[:16]}"),
                "type": "function",
                "function": {
                    "name": str(block.get("name") or "tool"),
                    "arguments": __import__("json").dumps(block.get("input") or {}),
                },
            })
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    usage = body.get("usage") or {}
    stop_reason = str(body.get("stop_reason") or "end_turn")
    finish = "stop"
    if stop_reason == "max_tokens":
        finish = "length"
    elif stop_reason == "tool_use" or tool_calls:
        finish = "tool_calls"
    return {
        "id": str(body.get("id") or f"chatcmpl-{uuid.uuid4().hex[:20]}"),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish,
        }],
        "usage": {
            "prompt_tokens": int(usage.get("input_tokens") or 0),
            "completion_tokens": int(usage.get("output_tokens") or 0),
            "total_tokens": int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0),
        },
    }


# ------------------------------------------------------------------ transport
async def send_upstream(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float = 60.0,
) -> tuple[int, dict[str, str], Any]:
    """Low-level HTTP POST. Tests monkeypatch this function."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, json=payload, headers=headers)
    try:
        body = response.json()
    except ValueError:
        body = response.text
    return response.status_code, {str(k).lower(): v for k, v in response.headers.items()}, body


def _record_outcome(
    db: Database,
    key_row: dict[str, Any] | None,
    channel: dict[str, Any],
    started: float,
    status_code: int | None,
    headers: dict[str, str],
    body: Any,
    error: str | None = None,
) -> None:
    if key_row is None:
        return
    latency = max(0, int((time.monotonic() - started) * 1000))
    quota = parse_quota_headers(headers)
    if status_code is not None and 200 <= status_code < 400:
        db.record_key_outcome(key_row["id"], ok=True, status_code=status_code, latency_ms=latency, quota=quota)
    elif status_code in (429, 402):
        retry_after = parse_retry_after(header_value(headers, "retry-after"))
        seconds = retry_after if retry_after is not None else int(channel.get("cooldown_seconds") or 60)
        db.record_key_outcome(
            key_row["id"], ok=False, status_code=status_code, latency_ms=latency,
            rate_limited=True, cooldown_until=utcnow() + timedelta(seconds=max(0, seconds)),
            error=f"http_{status_code}", quota=quota,
        )
    else:
        message = error or (f"http_{status_code}" if status_code else "upstream_error")
        if isinstance(body, dict):
            detail = body.get("error")
            if isinstance(detail, dict):
                message = str(detail.get("message") or message)
            elif detail:
                message = str(detail)
        db.record_key_outcome(
            key_row["id"], ok=False, status_code=status_code, latency_ms=latency,
            error=str(message)[:300], quota=quota,
        )


async def complete(
    db: Database,
    box: SecretBox,
    *,
    request_format: str,
    body: dict[str, Any],
    model: str,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Route a chat/messages request across accounts with failover."""
    channels, upstream_model = candidate_channels(db, model)
    if not channels:
        return {"ok": False, "status_code": 503, "body": {"error": {"message": "No model providers are enabled in ORX."}}, "provider": None, "model": model}
    last_status = 503
    last_body: Any = {"error": {"message": "All provider accounts are cooling down."}}
    for channel in channels:
        provider_type = str(channel.get("provider_type") or "custom")
        accounts = ordered_accounts(db, channel)
        auth_mode = provider_catalog.auth_mode_for(provider_type)
        attempt_accounts: list[dict[str, Any] | None] = list(accounts)
        if not attempt_accounts and (auth_mode == "no_key" or provider_type.startswith("custom:")):
            attempt_accounts = [None]
        if not attempt_accounts:
            continue
        for key_row in attempt_accounts:
            protocol = _channel_protocol(channel, key_row)
            base_url = _channel_base_url(channel, key_row)
            if not base_url:
                continue
            secret = _secret_for(key_row, box)
            headers = _headers_for(protocol, secret)
            target_model = upstream_model
            translation = "none"
            if request_format == "openai" and protocol == "anthropic":
                upstream_payload = openai_to_anthropic_request(body, target_model)
                translation = "openai_to_anthropic"
            elif request_format == "anthropic" and protocol in ("openai", "gemini"):
                upstream_payload = anthropic_to_openai_request(body, target_model)
                translation = "anthropic_to_openai"
            else:
                upstream_payload = dict(body)
                upstream_payload["model"] = target_model
                upstream_payload.pop("stream", None)
            url = _completion_url(base_url, protocol)
            started = time.monotonic()
            try:
                status_code, response_headers, response_body = await send_upstream(
                    url, headers, upstream_payload, timeout=timeout
                )
            except Exception as exc:  # noqa: BLE001 - network failures fail over
                latency = max(0, int((time.monotonic() - started) * 1000))
                if key_row is not None:
                    db.record_key_outcome(
                        key_row["id"], ok=False, latency_ms=latency, error=str(exc)[:200]
                    )
                last_status = 502
                last_body = {"error": {"message": f"{provider_type}: {exc}"}}
                continue
            _record_outcome(db, key_row, channel, started, status_code, response_headers, response_body)
            if 200 <= status_code < 400:
                if translation == "openai_to_anthropic":
                    # Upstream spoke Anthropic; the caller expects OpenAI.
                    final_body = anthropic_to_openai_response(response_body, target_model)
                elif translation == "anthropic_to_openai":
                    # Upstream spoke OpenAI; the caller expects Anthropic.
                    final_body = openai_to_anthropic_response(response_body, target_model)
                else:
                    final_body = response_body
                return {
                    "ok": True,
                    "status_code": status_code,
                    "body": final_body,
                    "provider": provider_type,
                    "model": target_model,
                    "key_id": int(key_row["id"]) if key_row else None,
                }
            last_status = status_code
            last_body = response_body if isinstance(response_body, dict) else {"error": {"message": str(response_body)[:300]}}
            # 429 / 402 / auth / server errors: fail over to next account or provider.
            if status_code in (429, 402):
                continue
            continue
    return {"ok": False, "status_code": last_status, "body": last_body, "provider": None, "model": model}


async def list_models(db: Database, *, transport: Any = None) -> list[dict[str, Any]]:
    seen: set[str] = set()
    data: list[dict[str, Any]] = []

    def add(model_id: str, owner: str) -> None:
        if not model_id or model_id in seen:
            return
        seen.add(model_id)
        data.append({
            "id": model_id,
            "object": "model",
            "created": int(time.time()),
            "owned_by": owner,
        })

    for channel in model_channels(db):
        provider_type = str(channel.get("provider_type") or "custom")
        keys = db.list_provider_keys(int(channel["id"]))
        for key in keys:
            if not key.get("enabled"):
                continue
            for model_id in key.get("custom_models") or []:
                add(str(model_id), provider_type)
        for mapping_key, mapping_value in (channel.get("model_mapping") or {}).items():
            add(str(mapping_key), provider_type)
            add(str(mapping_value), provider_type)
        if provider_type == provider_catalog.LOCAL_UPSTREAM_SLUG and transport is not None:
            discover = getattr(transport, "discover_models", None)
            if discover is not None:
                try:
                    live = await discover(refresh=False)
                except Exception:  # noqa: BLE001 - offline local pool is non-fatal
                    live = []
                for model_id in live or []:
                    add(str(model_id), provider_type)
    return data
