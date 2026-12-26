"""Tool schema normalization for heterogeneous models.

Some providers reject ``anyOf``/``oneOf`` in function schemas, long tool names,
or very large tool outputs. These helpers apply deterministic rules:
flatten unions, cap tool names at 64 chars, and trim outputs at 20 KiB.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

MAX_TOOL_NAME_LEN = 64
MAX_TOOL_OUTPUT_BYTES = 20 * 1024

_UNSUPPORTED_KEYS = {"$schema", "$id", "$ref", "definitions", "$defs", "patternProperties", "dependentSchemas"}


def _merge_branches(branches: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge union branches into the strictest common object schema."""
    non_null = [branch for branch in branches if branch.get("type") != "null"]
    if not non_null:
        return {"type": "null"}
    if len(non_null) == 1:
        return _flatten(non_null[0])
    types = [branch.get("type") for branch in non_null if branch.get("type")]
    if all(t == "object" for t in types) and types:
        properties: dict[str, Any] = {}
        required: list[str] = []
        for branch in non_null:
            for name, schema in (branch.get("properties") or {}).items():
                properties[name] = _flatten(schema)
            for name in branch.get("required") or []:
                if name not in required:
                    required.append(name)
        merged: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            merged["required"] = required
        return merged
    if len(set(types)) == 1 and types:
        # Same primitive type in every branch: keep the first flattened variant.
        return _flatten(non_null[0])
    # Mixed primitive types cannot be represented without a union, so widen to
    # a string-free generic value while keeping a description when present.
    description = next((b.get("description") for b in non_null if b.get("description")), None)
    result: dict[str, Any] = {"type": "string"}
    if description:
        result["description"] = description
    return result


def _flatten(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    cleaned = {k: v for k, v in schema.items() if k not in _UNSUPPORTED_KEYS}
    for union_key in ("anyOf", "oneOf"):
        if union_key in cleaned:
            branches = [_flatten(branch) for branch in cleaned.pop(union_key) or []]
            merged = _merge_branches(branches)
            for key, value in cleaned.items():
                merged.setdefault(key, value)
            cleaned = merged
    if "allOf" in cleaned:
        branches = [_flatten(branch) for branch in cleaned.pop("allOf") or []]
        merged = _merge_branches(branches)
        for key, value in cleaned.items():
            merged.setdefault(key, value)
        cleaned = merged
    if isinstance(cleaned.get("properties"), dict):
        cleaned["properties"] = {
            name: _flatten(schema) for name, schema in cleaned["properties"].items()
        }
    if "items" in cleaned:
        if isinstance(cleaned["items"], list):
            cleaned["items"] = _flatten(cleaned["items"][0]) if cleaned["items"] else {"type": "string"}
        else:
            cleaned["items"] = _flatten(cleaned["items"])
    return cleaned


def flatten_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the JSON Schema with unions/allOf flattened."""
    return _flatten(copy.deepcopy(schema))


def normalize_tool_name(server: str, tool: str) -> str:
    """Build ``mcp__<server>__<tool>`` capped at 64 characters."""
    raw = f"mcp__{server}__{tool}"
    sanitized = re.sub(r"[^A-Za-z0-9_-]", "_", raw)
    if len(sanitized) <= MAX_TOOL_NAME_LEN:
        return sanitized
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{sanitized[: MAX_TOOL_NAME_LEN - 9]}_{digest}"


def normalize_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize OpenAI/Anthropic-style tool definitions in place-free manner."""
    normalized: list[dict[str, Any]] = []
    for tool in tools:
        item = copy.deepcopy(tool)
        if "function" in item and isinstance(item["function"], dict):
            function = item["function"]
            name = function.get("name", "")
            if name.startswith("mcp__") and len(name) > MAX_TOOL_NAME_LEN:
                digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
                function["name"] = f"{name[: MAX_TOOL_NAME_LEN - 9]}_{digest}"
            if isinstance(function.get("parameters"), dict):
                function["parameters"] = flatten_json_schema(function["parameters"])
        else:
            if isinstance(item.get("name"), str):
                name = item["name"]
                if len(name) > MAX_TOOL_NAME_LEN:
                    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
                    item["name"] = f"{name[: MAX_TOOL_NAME_LEN - 9]}_{digest}"
            if isinstance(item.get("input_schema"), dict):
                item["input_schema"] = flatten_json_schema(item["input_schema"])
        normalized.append(item)
    return normalized


def truncate_tool_output(output: str, limit: int = MAX_TOOL_OUTPUT_BYTES) -> str:
    """Trim tool output to at most ``limit`` UTF-8 bytes with a clear marker."""
    if isinstance(output, (dict, list)):
        output = json.dumps(output, ensure_ascii=False)
    encoded = output.encode("utf-8")
    if len(encoded) <= limit:
        return output
    marker = f"\n...[truncated {len(encoded) - limit} bytes]"
    budget = max(0, limit - len(marker.encode("utf-8")))
    head = encoded[:budget].decode("utf-8", errors="ignore")
    trimmed = head + marker
    while len(trimmed.encode("utf-8")) > limit and head:
        head = head[:-1]
        trimmed = head + marker
    return trimmed
