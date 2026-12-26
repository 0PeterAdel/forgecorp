"""ACE (Agentic Context Engineering) role playbooks.

Deterministic Generator -> Reflector -> Curator loop:
- Generator: adds concise rules to a role playbook.
- Reflector: tags rules ``helpful`` or ``harmful`` from real outcomes.
- Curator: applies delta updates and auto-prunes to at most 40 active rules
  per role. Low-scoring / stale rules are deactivated, never silently dropped.

Reference: ACE, arXiv:2510.04618.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from forgecorp.core.db import Database, iso, utcnow
from forgecorp.routing.secret_proxy import redact_secrets

MAX_ACTIVE_RULES = 40
RULE_MAX_CHARS = 240


def _clip(text: str, limit: int = RULE_MAX_CHARS) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


@dataclass(slots=True)
class PlaybookRule:
    id: int
    role: str
    rule: str
    tag: str
    score: int
    active: bool
    source: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: Any) -> "PlaybookRule":
        return cls(
            id=int(row["id"]),
            role=row["role"],
            rule=row["rule"],
            tag=row["tag"],
            score=int(row["score"]),
            active=bool(row["active"]),
            source=row["source"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


def rule_from_failure(error_tail: str) -> str:
    """Deterministically derive a reusable rule from a verification error."""
    cleaned = _clip(redact_secrets(error_tail or ""), 140)
    if not cleaned:
        return "Run every acceptance command and confirm exit code 0 before claiming done."
    lowered = cleaned.lower()
    if "assert" in lowered or "failed" in lowered or "exit" in lowered:
        return f"Re-run the failing acceptance check and fix the root cause before claiming done: {cleaned}"
    if "timed out" in lowered:
        return "Split long-running work and verify with bounded timeouts before claiming done."
    return f"Check this failure pattern before claiming done: {cleaned}"


class ACEMemory:
    """SQLite-backed role playbooks with helpful/harmful pruning."""

    def __init__(self, db: Database, max_active_rules: int = MAX_ACTIVE_RULES) -> None:
        self.db = db
        self.max_active_rules = max_active_rules

    # ------------------------------------------------------------ generator
    def add_rule(self, role: str, rule: str, *, tag: str = "neutral",
                 source: str | None = None) -> int:
        role = role.strip().lstrip("@").lower()
        text = _clip(rule)
        if not text:
            raise ValueError("rule must not be empty")
        if tag not in {"helpful", "harmful", "neutral"}:
            raise ValueError(f"invalid tag: {tag}")
        now = iso(utcnow())
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM playbook_rules WHERE role = ? AND rule = ?", (role, text)
            ).fetchone()
            if existing is not None:
                new_tag = tag if existing["tag"] == "neutral" and tag != "neutral" else existing["tag"]
                conn.execute(
                    "UPDATE playbook_rules SET tag = ?, active = 1, updated_at = ? WHERE id = ?",
                    (new_tag, now, existing["id"]),
                )
                rule_id = int(existing["id"])
            else:
                initial_score = 1 if tag == "helpful" else (-1 if tag == "harmful" else 0)
                cursor = conn.execute(
                    """INSERT INTO playbook_rules (role, rule, tag, score, active, source, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
                    (role, text, tag, initial_score, source, now, now),
                )
                rule_id = int(cursor.lastrowid)
        self.curate(role)
        self.db.audit("ace.rule_added", actor="curator", target=role,
                      detail={"rule_id": rule_id, "tag": tag, "source": source})
        return rule_id

    # ------------------------------------------------------------ reflector
    def reflect(
        self,
        role: str,
        *,
        outcome: str,
        error_tail: str = "",
        rules_applied: Iterable[int] = (),
        insight: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Tag applied rules from an outcome and curate deterministic deltas."""
        if outcome not in {"success", "failure"}:
            raise ValueError("outcome must be 'success' or 'failure'")
        role = role.strip().lstrip("@").lower()
        now = iso(utcnow())
        tagged: list[dict[str, Any]] = []
        pruned: list[int] = []
        applied = [int(rule_id) for rule_id in rules_applied]

        with self.db.transaction() as conn:
            for rule_id in applied:
                row = conn.execute("SELECT * FROM playbook_rules WHERE id = ?", (rule_id,)).fetchone()
                if row is None:
                    continue
                delta = 1 if outcome == "success" else -1
                tag = "helpful" if outcome == "success" else "harmful"
                score = int(row["score"]) + delta
                active = 1 if (outcome == "success" or score > -2) else 0
                conn.execute(
                    "UPDATE playbook_rules SET score = ?, tag = ?, active = ?, updated_at = ? WHERE id = ?",
                    (score, tag, active, now, rule_id),
                )
                tagged.append({"rule_id": rule_id, "tag": tag, "score": score, "active": bool(active)})
                if not active:
                    pruned.append(rule_id)

        added_id: int | None = None
        if outcome == "success":
            if insight:
                added_id = self.add_rule(role, insight, tag="helpful", source=source)
        else:
            derived = insight or rule_from_failure(error_tail)
            added_id = self.add_rule(role, derived, tag="helpful" if insight else "neutral", source=source)

        curation = self.curate(role)
        pruned.extend(item for item in curation["pruned"] if item not in pruned)
        event = {
            "role": role,
            "outcome": outcome,
            "tagged": tagged,
            "added_rule_id": added_id,
            "pruned_rule_ids": sorted(set(pruned)),
            "active_count": curation["active_count"],
        }
        self.db.audit("ace.reflect", actor="reflector", target=role, detail=event)
        return event

    def deactivate_rule(self, rule_id: int, role: str | None = None) -> bool:
        """Human prune: deactivate one playbook rule without deleting history."""
        now = iso(utcnow())
        with self.db.transaction() as conn:
            if role is not None:
                clean_role = role.strip().lstrip("@").lower()
                row = conn.execute(
                    "SELECT id, role FROM playbook_rules WHERE id = ? AND role = ?",
                    (rule_id, clean_role),
                ).fetchone()
            else:
                row = conn.execute("SELECT id, role FROM playbook_rules WHERE id = ?", (rule_id,)).fetchone()
            if row is None:
                return False
            conn.execute(
                "UPDATE playbook_rules SET active = 0, updated_at = ? WHERE id = ?", (now, rule_id)
            )
            target_role = row["role"]
        self.db.audit("ace.rule_pruned", actor="human", target=target_role, detail={"rule_id": rule_id})
        return True

    def tag_rule(self, rule_id: int, tag: str) -> None:
        if tag not in {"helpful", "harmful", "neutral"}:
            raise ValueError(f"invalid tag: {tag}")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE playbook_rules SET tag = ?, updated_at = ? WHERE id = ?",
                (tag, iso(utcnow()), rule_id),
            )

    # --------------------------------------------------------------- curator
    def curate(self, role: str) -> dict[str, Any]:
        """Deactivate lowest-value rules until <= max_active_rules are active."""
        role = role.strip().lstrip("@").lower()
        now = iso(utcnow())
        pruned: list[int] = []
        with self.db.transaction() as conn:
            rows = conn.execute(
                """SELECT id FROM playbook_rules WHERE role = ? AND active = 1
                   ORDER BY score ASC, updated_at ASC, id ASC""",
                (role,),
            ).fetchall()
            excess = len(rows) - self.max_active_rules
            for row in rows[: max(0, excess)]:
                conn.execute(
                    "UPDATE playbook_rules SET active = 0, updated_at = ? WHERE id = ?",
                    (now, row["id"]),
                )
                pruned.append(int(row["id"]))
            active_count = conn.execute(
                "SELECT COUNT(*) AS c FROM playbook_rules WHERE role = ? AND active = 1", (role,)
            ).fetchone()["c"]
        if pruned:
            self.db.audit("ace.pruned", actor="curator", target=role,
                          detail={"pruned_rule_ids": pruned, "active_count": active_count})
        return {"pruned": pruned, "active_count": int(active_count)}

    # ----------------------------------------------------------------- query
    def list_rules(self, role: str, *, active_only: bool = True) -> list[PlaybookRule]:
        role = role.strip().lstrip("@").lower()
        query = "SELECT * FROM playbook_rules WHERE role = ?"
        params: list[Any] = [role]
        if active_only:
            query += " AND active = 1"
        query += " ORDER BY score DESC, id ASC"
        with self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [PlaybookRule.from_row(row) for row in rows]

    def playbook_text(self, role: str) -> str:
        rules = self.list_rules(role)
        helpful = [rule for rule in rules if rule.tag == "helpful" or rule.score > 0]
        harmful = [rule for rule in rules if rule.tag == "harmful" and rule.score < 0]
        neutral = [rule for rule in rules if rule not in helpful and rule not in harmful]
        lines: list[str] = [f"# ACE Playbook for {role} ({len(rules)} active rules)"]
        if helpful:
            lines.append("## Helpful")
            lines.extend(f"- {rule.rule}" for rule in helpful)
        if harmful:
            lines.append("## Harmful (avoid)")
            lines.extend(f"- {rule.rule}" for rule in harmful)
        if neutral:
            lines.append("## Notes")
            lines.extend(f"- {rule.rule}" for rule in neutral)
        return "\n".join(lines)
