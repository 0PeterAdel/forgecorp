"""3-layer spend guardrails (50/75/90% alerts + 100% hard-stop) for ORX AI Employees."""

from __future__ import annotations

from typing import Any

from forgecorp.core.db import Database

# Providers / model suffixes treated as $0 local or free-pool calls.
FREE_PROVIDERS: frozenset[str] = frozenset({
    "freellmapi",
    "local-ollama",
    "ollama-cloud",
    "pollinations",
    "ai-horde",
    "hal-x",
    "ai-sense",
    "classifier-dev",
    "tanod",
    "freemodel",
    "llm7",
    "opencode-zen",
    "kilo-gateway",
})

# Conservative USD per-1M-token rates (input, output) for paid fallback estimation.
_MODEL_RATES: tuple[tuple[str, float, float], ...] = (
    ("opus", 15.0, 75.0),
    ("sonnet", 3.0, 15.0),
    ("haiku", 0.8, 4.0),
    ("gpt-5", 2.5, 10.0),
    ("gpt-4o-mini", 0.15, 0.6),
    ("gpt-4o", 2.5, 10.0),
    ("gemini-2.5-pro", 1.25, 10.0),
    ("gemini-2.0-flash", 0.1, 0.4),
    ("gemini", 0.25, 1.0),
    ("llama-3.3-70b", 0.59, 0.79),
    ("llama3.1-8b", 0.1, 0.1),
    ("deepseek", 0.27, 1.1),
    ("mistral-small", 0.2, 0.6),
    ("mistral", 1.0, 3.0),
)


class BudgetExceededError(RuntimeError):
    """Raised before an LLM call when an employee or company reaches 100% hard-stop."""

    def __init__(
        self,
        message: str,
        *,
        scope: str,
        employee_id: str,
        employee_slug: str,
        utilization_pct: float,
        alert_level: str = "100",
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.scope = scope
        self.employee_id = employee_id
        self.employee_slug = employee_slug
        self.utilization_pct = utilization_pct
        self.alert_level = alert_level
        self.detail = detail or {}


def compute_alert_level(utilization_pct: float) -> str:
    """Return canonical guardrail alert bucket: ok | 50 | 75 | 90 | 100."""
    pct = float(utilization_pct or 0.0)
    if pct >= 100.0:
        return "100"
    if pct >= 90.0:
        return "90"
    if pct >= 75.0:
        return "75"
    if pct >= 50.0:
        return "50"
    return "ok"


def estimate_call_cost_usd(
    provider_slug: str,
    model_id: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """Estimate call cost in USD; local/free-pool channels always estimate to $0.00."""
    prov = (provider_slug or "").strip().lower()
    model = (model_id or "").strip().lower()
    if prov in FREE_PROVIDERS or ":free" in model or model.startswith("auto"):
        return 0.0
    in_rate, out_rate = 0.5, 1.5
    for needle, rate_in, rate_out in _MODEL_RATES:
        if needle in model:
            in_rate, out_rate = rate_in, rate_out
            break
    pt = max(0, int(prompt_tokens or 0))
    ct = max(0, int(completion_tokens or 0))
    return round((pt / 1_000_000.0) * in_rate + (ct / 1_000_000.0) * out_rate, 6)


def _lookup_employee(db: Database, role_or_employee_id: str) -> dict[str, Any] | None:
    if not role_or_employee_id:
        return None
    found = db.get_employee(role_or_employee_id)
    if found is not None:
        return found
    return db.get_employee_by_slug(role_or_employee_id)


def evaluate_employee_budget(
    db: Database,
    employee: dict[str, Any],
    *,
    company_budget: dict[str, Any] | None = None,
    company_spend: tuple[float, int] | None = None,
) -> dict[str, Any]:
    """Compute employee and company MTD utilization percentages and alert levels."""
    cap_usd = float(employee.get("monthly_budget_usd") or 0.0)
    spent_usd = float(employee.get("spent_usd_mtd") or 0.0)
    cap_tok = int(employee.get("monthly_token_cap") or 0)
    used_tok = int(employee.get("tokens_used_mtd") or 0)

    usd_pct = (spent_usd / cap_usd * 100.0) if cap_usd > 0 else 0.0
    token_pct = (used_tok / cap_tok * 100.0) if cap_tok > 0 else 0.0
    emp_pct = max(usd_pct, token_pct)
    emp_alert = compute_alert_level(emp_pct)

    comp = company_budget if company_budget is not None else db.get_company_budget()
    comp_usd_spent, comp_tok_used = company_spend if company_spend is not None else db.sum_company_spend_mtd()
    comp_cap_usd = float(comp.get("monthly_cap_usd") or 0.0)
    comp_cap_tok = int(comp.get("monthly_token_cap") or 0)
    comp_usd_pct = (comp_usd_spent / comp_cap_usd * 100.0) if comp_cap_usd > 0 else 0.0
    comp_tok_pct = (comp_tok_used / comp_cap_tok * 100.0) if comp_cap_tok > 0 else 0.0
    comp_pct = max(comp_usd_pct, comp_tok_pct)
    comp_alert = compute_alert_level(comp_pct)

    hard_stop_enabled = bool(comp.get("hard_stop_enabled", True))
    hard_stop_scope = ""
    if emp_pct >= 100.0 and hard_stop_enabled:
        hard_stop_scope = "employee"
    elif comp_pct >= 100.0 and hard_stop_enabled:
        hard_stop_scope = "company"

    return {
        "utilization_pct": round(emp_pct, 2),
        "alert_level": emp_alert,
        "usd_pct": round(usd_pct, 2),
        "token_pct": round(token_pct, 2),
        "company_spent_usd_mtd": round(comp_usd_spent, 6),
        "company_tokens_used_mtd": comp_tok_used,
        "company_utilization_pct": round(comp_pct, 2),
        "company_alert_level": comp_alert,
        "hard_stop_enabled": hard_stop_enabled,
        "hard_stopped": bool(hard_stop_scope),
        "hard_stop_scope": hard_stop_scope,
    }


def check_spend_guardrails(
    db: Database | None,
    role_or_employee_id: str,
    *,
    is_paid_call: bool = True,
) -> dict[str, Any]:
    """Pre-call guardrail check. Raises BudgetExceededError on 100% hard-stop."""
    if db is None:
        return {"enforced": False}
    employee = _lookup_employee(db, role_or_employee_id)
    if employee is None:
        return {"enforced": False}

    state = evaluate_employee_budget(db, employee)
    prev_alert = employee.get("budget_alert_level") or "ok"
    next_alert = state["alert_level"]
    emp_status = employee.get("status") or "active"

    if emp_status == "budget_capped":
        raise BudgetExceededError(
            f"Employee @{employee['slug']} is budget_capped ({state['utilization_pct']:.1f}% MTD). Raise the cap or grant an override to resume.",
            scope="employee",
            employee_id=employee["id"],
            employee_slug=employee["slug"],
            utilization_pct=state["utilization_pct"],
            alert_level="100",
            detail=state,
        )

    if is_paid_call and state["hard_stopped"]:
        scope = state["hard_stop_scope"] or "employee"
        db.update_employee(employee["id"], status="budget_capped", budget_alert_level="100")
        db.audit(
            "employee.budget_hard_stop",
            actor=employee["slug"],
            target=employee["id"],
            detail={"scope": scope, "utilization_pct": state["utilization_pct"], "company_pct": state["company_utilization_pct"]},
        )
        pct = state["company_utilization_pct"] if scope == "company" else state["utilization_pct"]
        raise BudgetExceededError(
            f"Budget hard-stop triggered ({scope} at {pct:.1f}% MTD). Further calls for @{employee['slug']} are blocked until cap is raised.",
            scope=scope,
            employee_id=employee["id"],
            employee_slug=employee["slug"],
            utilization_pct=pct,
            alert_level="100",
            detail=state,
        )

    if next_alert != prev_alert:
        db.update_employee(employee["id"], budget_alert_level=next_alert)
        if next_alert in {"50", "75", "90", "100"}:
            db.audit(
                "employee.budget_alert",
                actor=employee["slug"],
                target=employee["id"],
                detail={"alert_level": next_alert, "utilization_pct": state["utilization_pct"]},
            )
    return {"enforced": True, **state}


def record_llm_spend(
    db: Database | None,
    role_or_employee_id: str,
    *,
    provider_slug: str = "",
    model_id: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    estimated_usd: float | None = None,
) -> dict[str, Any]:
    """Record token/USD usage for an employee and update 50/75/90/100% guardrails."""
    if db is None:
        return {"recorded": False}
    employee = _lookup_employee(db, role_or_employee_id)
    if employee is None:
        return {"recorded": False}
    cost = (
        max(0.0, float(estimated_usd))
        if estimated_usd is not None
        else estimate_call_cost_usd(provider_slug, model_id, prompt_tokens, completion_tokens)
    )
    prev_alert = employee.get("budget_alert_level") or "ok"
    event = db.record_employee_spend_event(
        employee["id"],
        provider_slug=provider_slug,
        model_id=model_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_usd=cost,
    )
    updated = db.get_employee(employee["id"])
    assert updated is not None
    state = evaluate_employee_budget(db, updated)
    patch: dict[str, Any] = {}
    if state["alert_level"] != prev_alert:
        patch["budget_alert_level"] = state["alert_level"]
        if state["alert_level"] in {"50", "75", "90", "100"}:
            db.audit(
                "employee.budget_alert",
                actor=updated["slug"],
                target=updated["id"],
                detail={"alert_level": state["alert_level"], "utilization_pct": state["utilization_pct"]},
            )
    if state["hard_stopped"] and updated["status"] != "budget_capped":
        patch["status"] = "budget_capped"
        patch["budget_alert_level"] = "100"
        db.audit(
            "employee.budget_hard_stop",
            actor=updated["slug"],
            target=updated["id"],
            detail={"scope": state["hard_stop_scope"], "utilization_pct": state["utilization_pct"]},
        )
    if patch:
        updated = db.update_employee(updated["id"], **patch) or updated
    return {"recorded": True, "event": event, "employee": updated, "budget": state}
