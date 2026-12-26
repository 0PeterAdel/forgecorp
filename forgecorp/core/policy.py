"""Policy-as-Code approval gates, Directed Comms, and budget caps.

- Directed communication flows (e.g. ``cto > devs``) prevent infinite chatter
  between roles and enforce per-thread message limits.
- Policy gates are declarative (``config/policies.yaml``), and every decision
  and approval is written to the hash-chained audit log for replay.
- Budget caps follow the 80% pause / 100% stop rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from forgecorp.core.db import Database
from forgecorp.routing.ladder import RoleRegistry, config_dir, load_roles

DEFAULT_THREAD_LIMIT = 12


class CommunicationDenied(PermissionError):
    def __init__(self, sender: str, recipient: str, reason: str) -> None:
        self.sender = sender
        self.recipient = recipient
        self.reason = reason
        super().__init__(f"Communication denied: {sender} -> {recipient}: {reason}")


class ApprovalRequired(PermissionError):
    def __init__(self, action: str, gate: str, reason: str) -> None:
        self.action = action
        self.gate = gate
        self.reason = reason
        super().__init__(f"Approval required for {action} ({gate}): {reason}")


def normalize_agent(agent: str) -> str:
    return agent.strip().lstrip("@").strip().lower()


def agent_role(agent: str, roles: RoleRegistry | None = None) -> str | None:
    """Resolve an agent id or display name to a configured role name."""
    normalized = normalize_agent(agent)
    if roles is None:
        return normalized if normalized != "human" else None
    if normalized in roles.roles:
        return normalized
    for name, role in roles.roles.items():
        if normalize_agent(role.display_name) == normalized:
            return name
    # Support suffixed agent ids like "backend-1" or "backend/agent-a".
    for separator in ("-", "_", "/"):
        base = normalized.split(separator, 1)[0]
        if base in roles.roles:
            return base
    return None


@dataclass(slots=True)
class DirectedComms:
    roles: RoleRegistry
    max_messages_per_thread: int = DEFAULT_THREAD_LIMIT

    def can_message(self, sender: str, recipient: str) -> tuple[bool, str]:
        sender_role = agent_role(sender, self.roles)
        recipient_role = agent_role(recipient, self.roles)
        if normalize_agent(sender) == "human" or normalize_agent(recipient) == "human":
            return True, "human is always reachable"
        if sender_role is None:
            return False, f"unknown sender role: {sender}"
        if recipient_role is None:
            return False, f"unknown recipient role: {recipient}"
        if recipient_role == "human":
            return True, "escalation to human is allowed"
        role = self.roles.roles[sender_role]
        allowed = {normalize_agent(item) for item in role.can_message}
        if recipient_role in allowed or recipient_role == sender_role:
            return True, "directed edge allowed"
        return False, f"{sender_role} cannot message {recipient_role} (directed comms)"

    def check_thread_limit(self, db: Database, thread_id: str | None) -> None:
        if not thread_id:
            return
        with db.connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) AS c FROM agent_mail WHERE thread_id = ?", (thread_id,)
            ).fetchone()["c"]
        if count >= self.max_messages_per_thread:
            raise CommunicationDenied("*", "*", f"thread {thread_id} reached {count} messages")

    def send(
        self,
        db: Database,
        sender: str,
        recipient: str,
        subject: str,
        body: str,
        *,
        thread_id: str | None = None,
        task_id: str | None = None,
    ) -> int:
        allowed, reason = self.can_message(sender, recipient)
        if not allowed:
            db.audit(
                "communication.denied",
                actor=sender,
                target=recipient,
                detail={"reason": reason, "subject": subject},
            )
            raise CommunicationDenied(sender, recipient, reason)
        try:
            self.check_thread_limit(db, thread_id)
        except CommunicationDenied as exc:
            db.audit("communication.thread_limit", actor=sender, target=thread_id or "", detail={"reason": exc.reason})
            raise
        mail_id = db.send_mail(sender, recipient, subject, body, thread_id=thread_id, task_id=task_id)
        db.audit(
            "communication.sent",
            actor=sender,
            target=recipient,
            detail={"mail_id": mail_id, "thread_id": thread_id, "task_id": task_id},
        )
        return mail_id


@dataclass(slots=True)
class GateDecision:
    allowed: bool
    requires_approval: bool
    gate: str | None
    action: str
    reasons: list[str] = field(default_factory=list)
    budget_status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "requires_approval": self.requires_approval,
            "gate": self.gate,
            "action": self.action,
            "reasons": list(self.reasons),
            "budget_status": self.budget_status,
        }


def budget_status(spent_tokens: int, max_tokens: int, spent_cost_usd: float = 0.0,
                  max_cost_usd: float | None = None, *, pause_at_percent: float = 80.0,
                  stop_at_percent: float = 100.0) -> tuple[str, float]:
    """Return (status, usage_percent) with 80% pause and 100% stop caps."""
    ratios = []
    if max_tokens > 0:
        ratios.append(spent_tokens / max_tokens)
    if max_cost_usd and max_cost_usd > 0:
        ratios.append(spent_cost_usd / max_cost_usd)
    usage = max(ratios) * 100.0 if ratios else 0.0
    if usage >= stop_at_percent:
        return "stop_100", usage
    if usage >= pause_at_percent:
        return "pause_80", usage
    return "ok", usage


class PolicyEngine:
    """Loads declarative gates + budget caps and records approvals in the audit log."""

    def __init__(self, db: Database, path: str | Path | None = None,
                 config: Mapping[str, Any] | None = None) -> None:
        self.db = db
        if config is not None:
            self.config = dict(config)
        else:
            policy_path = Path(path) if path else config_dir() / "policies.yaml"
            self.config = yaml.safe_load(policy_path.read_text(encoding="utf-8")) or {}
        self.budget = dict(self.config.get("budget") or {})
        self.gates: dict[str, dict[str, Any]] = {
            str(gate["action"]): gate for gate in self.config.get("gates") or []
        }

    def gate_for(self, action: str) -> dict[str, Any] | None:
        return self.gates.get(action)

    def approve(self, action: str, gate: str, actor: str, *, approved: bool = True,
                detail: Mapping[str, Any] | None = None) -> int:
        return self.db.audit(
            "policy.approval",
            actor=actor,
            target=f"{gate}:{action}",
            detail={"action": action, "gate": gate, "approved": approved, "detail": dict(detail or {})},
        )

    def latest_approval(self, action: str, gate: str) -> dict[str, Any] | None:
        for entry in reversed(self.db.list_audit(limit=1000)):
            if entry["action"] == "policy.approval" and entry["target"] == f"{gate}:{action}":
                import json

                try:
                    detail = json.loads(entry["detail"] or "{}")
                except ValueError:
                    detail = {}
                return {"actor": entry["actor"], "approved": bool(detail.get("approved")), "entry": entry}
        return None

    def evaluate(
        self,
        action: str,
        *,
        approved: bool | None = None,
        spent_tokens: int | None = None,
        spent_cost_usd: float | None = None,
        context: Mapping[str, Any] | None = None,
        record: bool = True,
    ) -> GateDecision:
        reasons: list[str] = []
        budget_state = "ok"
        if spent_tokens is not None or spent_cost_usd is not None:
            budget_state, usage = budget_status(
                int(spent_tokens or 0),
                int(self.budget.get("max_tokens", 0)),
                float(spent_cost_usd or 0.0),
                float(self.budget["max_cost_usd"]) if self.budget.get("max_cost_usd") else None,
                pause_at_percent=float(self.budget.get("pause_at_percent", 80.0)),
                stop_at_percent=float(self.budget.get("stop_at_percent", 100.0)),
            )
            if budget_state == "stop_100":
                reasons.append(f"budget stop reached at {usage:.1f}%")
            elif budget_state == "pause_80":
                reasons.append(f"budget pause reached at {usage:.1f}%: approval required")

        gate = self.gate_for(action)
        gate_name = gate.get("name") if gate else None
        requires_approval = bool(gate and gate.get("requires_approval"))
        allowed = True

        if budget_state == "stop_100":
            allowed = False
        elif budget_state == "pause_80":
            requires_approval = True

        if gate is not None:
            if requires_approval and approved is None:
                approval = self.latest_approval(action, str(gate_name))
                approved = bool(approval and approval["approved"])
            if requires_approval and not approved:
                allowed = False
                reasons.append(str(gate.get("reason") or "approval required"))
        elif approved is False:
            allowed = False
            reasons.append("explicitly denied")

        decision = GateDecision(
            allowed=allowed,
            requires_approval=requires_approval,
            gate=str(gate_name) if gate_name else None,
            action=action,
            reasons=reasons,
            budget_status=budget_state,
        )
        if record:
            self.db.audit(
                "policy.decision",
                actor=str((context or {}).get("actor", "policy-engine")),
                target=action,
                detail=decision.to_dict(),
            )
        return decision

    def require(self, action: str, **kwargs: Any) -> GateDecision:
        decision = self.evaluate(action, **kwargs)
        if not decision.allowed:
            raise ApprovalRequired(action, decision.gate or action, "; ".join(decision.reasons))
        return decision

    def audit_trail(self) -> list[dict[str, Any]]:
        """Replayable policy audit entries, oldest first."""
        return [
            entry
            for entry in self.db.list_audit(limit=5000)
            if entry["action"].startswith("policy.") or entry["action"].startswith("communication.")
        ]
