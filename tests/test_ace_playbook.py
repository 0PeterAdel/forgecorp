"""Tests for ACE playbooks: Reflector tagging, Curator pruning, 40-rule cap."""

from __future__ import annotations

from pathlib import Path

from forgecorp.core.db import Database
from forgecorp.memory.ace_playbook import ACEMemory, rule_from_failure


def test_failure_creates_rule_and_success_marks_helpful(tmp_path: Path) -> None:
    db = Database(tmp_path / "ace.db")
    ace = ACEMemory(db)

    event = ace.reflect(
        "backend",
        outcome="failure",
        error_tail="pytest failed: AssertionError assert add(2, 3) == 5",
        source="ci:task-1",
    )
    assert event["added_rule_id"] is not None
    rules = ace.list_rules("backend")
    assert len(rules) == 1
    rule = rules[0]
    assert rule.active and "assert" in rule.rule.lower() or "claiming done" in rule.rule.lower()

    success = ace.reflect("backend", outcome="success", rules_applied=[rule.id], source="ci:task-2")
    assert success["tagged"][0]["tag"] == "helpful"
    assert success["tagged"][0]["score"] == rule.score + 1
    refreshed = ace.list_rules("backend")[0]
    assert refreshed.tag == "helpful"
    assert refreshed.score == 1

    text = ace.playbook_text("backend")
    assert "ACE Playbook for backend" in text
    assert "## Helpful" in text
    assert refreshed.rule in text
    assert db.verify_audit_chain()


def test_repeated_failure_tags_harmful_and_prunes_rule(tmp_path: Path) -> None:
    db = Database(tmp_path / "ace.db")
    ace = ACEMemory(db)
    rule_id = ace.add_rule("frontend", "Always run lint before done", tag="neutral")
    # Promote once so the rule has score 1.
    ace.reflect("frontend", outcome="success", rules_applied=[rule_id])
    assert ace.list_rules("frontend")[0].score == 1

    # Repeated failures progressively tag harmful and deactivate at score <= -2.
    first = ace.reflect("frontend", outcome="failure", rules_applied=[rule_id], error_tail="lint failed")
    assert first["tagged"][0]["tag"] == "harmful"
    assert first["tagged"][0]["active"] is True
    second = ace.reflect("frontend", outcome="failure", rules_applied=[rule_id], error_tail="lint failed")
    assert second["tagged"][0]["active"] is True
    third = ace.reflect("frontend", outcome="failure", rules_applied=[rule_id], error_tail="lint failed")
    assert third["tagged"][0]["active"] is False
    assert rule_id in third["pruned_rule_ids"]
    active_ids = [rule.id for rule in ace.list_rules("frontend")]
    assert rule_id not in active_ids
    # The failure insight itself also became a new rule.
    assert any("lint failed" in rule.rule or "claiming done" in rule.rule for rule in ace.list_rules("frontend"))


def test_max_40_active_rules_auto_prune(tmp_path: Path) -> None:
    db = Database(tmp_path / "ace.db")
    ace = ACEMemory(db)
    ids = [ace.add_rule("qa", f"Rule number {index}: verify edge case {index}") for index in range(45)]
    active = ace.list_rules("qa")
    assert len(active) == 40
    # Oldest lowest-value rules are pruned first; newest rule survives.
    active_ids = {rule.id for rule in active}
    assert ids[-1] in active_ids
    assert len([rule_id for rule_id in ids if rule_id not in active_ids]) == 5
    all_rules = ace.list_rules("qa", active_only=False)
    assert len(all_rules) == 45
    assert len([rule for rule in all_rules if not rule.active]) == 5


def test_duplicate_rule_is_deduplicated_and_reactivated(tmp_path: Path) -> None:
    db = Database(tmp_path / "ace.db")
    ace = ACEMemory(db)
    first = ace.add_rule("analyst", "State assumptions explicitly", tag="neutral")
    second = ace.add_rule("analyst", "State assumptions explicitly", tag="helpful")
    assert first == second
    rules = ace.list_rules("analyst")
    assert len(rules) == 1
    assert rules[0].tag == "helpful"


def test_rule_from_failure_variants() -> None:
    assert "acceptance" in rule_from_failure("").lower()
    assert "timed out" in rule_from_failure("command timed out after 120s").lower() or "bounded timeouts" in rule_from_failure("command timed out after 120s").lower()
    redacted = rule_from_failure("error with sk-proj-abcdefghijklmnopqrstuvwxyz")
    assert "abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "[REDACTED]" in redacted
