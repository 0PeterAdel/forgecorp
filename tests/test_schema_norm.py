"""Tests for schema normalization and output trimming."""

from __future__ import annotations

import json

from forgecorp.routing.schema_norm import (
    MAX_TOOL_NAME_LEN,
    MAX_TOOL_OUTPUT_BYTES,
    flatten_json_schema,
    normalize_tool_name,
    normalize_tools,
    truncate_tool_output,
)


def test_flatten_nullable_anyof_property() -> None:
    schema = {
        "type": "object",
        "properties": {
            "path": {"anyOf": [{"type": "string", "description": "file path"}, {"type": "null"}]},
            "count": {"oneOf": [{"type": "integer"}, {"type": "null"}], "default": 1},
        },
        "required": ["path"],
    }
    flat = flatten_json_schema(schema)
    assert "anyOf" not in json.dumps(flat)
    assert "oneOf" not in json.dumps(flat)
    assert flat["properties"]["path"]["type"] == "string"
    assert flat["properties"]["path"]["description"] == "file path"
    assert flat["properties"]["count"]["type"] == "integer"
    assert flat["properties"]["count"]["default"] == 1


def test_flatten_object_unions_merges_properties() -> None:
    schema = {
        "anyOf": [
            {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
            {"type": "object", "properties": {"b": {"type": "integer"}}, "required": ["b", "a"]},
        ]
    }
    flat = flatten_json_schema(schema)
    assert flat["type"] == "object"
    assert set(flat["properties"]) == {"a", "b"}
    assert set(flat["required"]) == {"a", "b"}


def test_nested_arrays_are_flattened() -> None:
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {"anyOf": [{"type": "object", "properties": {"x": {"type": "string"}}}, {"type": "null"}]},
            }
        },
    }
    flat = flatten_json_schema(schema)
    assert flat["properties"]["items"]["items"]["type"] == "object"


def test_normalize_tools_flattens_parameters() -> None:
    tools = [
        {
            "type": "function",
            "function": {
                "name": "read",
                "parameters": {"type": "object", "properties": {"p": {"anyOf": [{"type": "string"}, {"type": "null"}]}}},
            },
        }
    ]
    normalized = normalize_tools(tools)
    assert "anyOf" not in json.dumps(normalized)
    assert tools[0]["function"]["parameters"]["properties"]["p"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}


def test_tool_name_capped_and_deterministic() -> None:
    short = normalize_tool_name("github", "list_issues")
    assert short == "mcp__github__list_issues"

    long_name = normalize_tool_name("very-long-server-name", "a_very_long_tool_name_" * 6)
    assert len(long_name) <= MAX_TOOL_NAME_LEN
    assert long_name == normalize_tool_name("very-long-server-name", "a_very_long_tool_name_" * 6)
    assert long_name != normalize_tool_name("very-long-server-name", "a_very_long_tool_name_" * 6 + "x")
    assert long_name.startswith("mcp__very-long-server-name__")

    dirty = normalize_tool_name("server name", "tool.name/with:chars")
    assert "." not in dirty and "/" not in dirty and ":" not in dirty and " " not in dirty


def test_truncate_tool_output_at_20kib() -> None:
    big = "a" * (30 * 1024)
    trimmed = truncate_tool_output(big)
    assert len(trimmed.encode("utf-8")) <= MAX_TOOL_OUTPUT_BYTES
    assert "[truncated" in trimmed
    assert trimmed.startswith("a" * 100)

    small = "hello"
    assert truncate_tool_output(small) == "hello"

    unicode_text = "é" * (15 * 1024)  # 30 KiB UTF-8
    trimmed_unicode = truncate_tool_output(unicode_text)
    assert len(trimmed_unicode.encode("utf-8")) <= MAX_TOOL_OUTPUT_BYTES
    assert "[truncated" in trimmed_unicode
