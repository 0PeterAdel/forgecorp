"""Tests for MetaMCP namespaces, Composio upstream, and skills synchronization."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from forgecorp.mcp_hub.metamcp_sync import (
    apply_metamcp_config,
    generate_metamcp_config,
    load_skills,
    sync_skills,
)
from forgecorp.routing.ladder import load_roles

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_generate_namespaces_for_all_roles() -> None:
    roles = load_roles(REPO_ROOT / "config" / "roles.yaml")
    config = generate_metamcp_config(roles, db_path=".forgecorp/test.db")
    assert set(config["upstreams"]) == {"forgecorp-internal", "composio"}
    assert config["upstreams"]["composio"]["api_key_env"] == "COMPOSIO_API_KEY"
    internal = config["upstreams"]["forgecorp-internal"]
    assert internal["transport"] == "stdio"
    assert "-m" in internal["args"] and "forgecorp.mcp_hub.internal_mcp" in internal["args"]

    namespaces = config["namespaces"]
    assert {namespace["name"] for namespace in namespaces} == {
        "forgecorp-cto", "forgecorp-backend", "forgecorp-frontend",
        "forgecorp-analyst", "forgecorp-qa",
    }
    for namespace in namespaces:
        assert namespace["upstreams"] == ["forgecorp-internal", "composio"]
        assert "composio:*" in namespace["tools"]
        assert "forgecorp-internal:agent_mail" in namespace["tools"]
        assert "coding-standards" in namespace["skills"]
        assert namespace["description"]


def test_apply_config_dry_run_and_validation(tmp_path: Path) -> None:
    roles = load_roles(REPO_ROOT / "config" / "roles.yaml")
    config = generate_metamcp_config(roles)
    output = tmp_path / "namespaces.json"
    result = apply_metamcp_config(config, dry_run=True, output_path=output)
    assert result["dry_run"] is True and result["applied"] is False
    assert output.exists()
    written = json.loads(output.read_text())
    assert len(written["namespaces"]) == 5

    bad = json.loads(json.dumps(config))
    bad["namespaces"].append(bad["namespaces"][0])
    with pytest.raises(ValueError, match="duplicate"):
        apply_metamcp_config(bad, output_path=tmp_path / "bad.json")

    missing_upstream = json.loads(json.dumps(config))
    missing_upstream["upstreams"].pop("composio")
    with pytest.raises(ValueError, match="composio"):
        apply_metamcp_config(missing_upstream, output_path=tmp_path / "bad2.json")


def test_sync_skills_copies_valid_and_reports_errors(tmp_path: Path) -> None:
    target = tmp_path / "runtime-skills"
    result = sync_skills(REPO_ROOT / "skills", target)
    assert result["errors"] == []
    assert set(result["synced"]) == {
        "coding-standards", "testing-verification", "git-workflow", "security-basics",
    }
    for name in result["synced"]:
        assert (target / name / "SKILL.md").exists()
    index = json.loads(Path(result["index_path"]).read_text())
    assert len(index["skills"]) == 4

    broken_root = tmp_path / "broken-skills"
    (broken_root / "no-file").mkdir(parents=True)
    (broken_root / "bad-meta").mkdir()
    (broken_root / "bad-meta" / "SKILL.md").write_text("# no frontmatter\n")
    (broken_root / "mismatch").mkdir()
    (broken_root / "mismatch" / "SKILL.md").write_text("---\nname: other\ndescription: x\n---\nbody\n")
    (broken_root / "good" ).mkdir()
    (broken_root / "good" / "SKILL.md").write_text("---\nname: good\ndescription: good skill\n---\nUse it.\n")
    skills, errors = load_skills(broken_root)
    assert [skill.name for skill in skills] == ["good"]
    assert len(errors) == 3
    result2 = sync_skills(broken_root, tmp_path / "runtime2")
    assert result2["synced"] == ["good"]
    assert len(result2["errors"]) == 3
