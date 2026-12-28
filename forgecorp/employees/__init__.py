"""ORX AI Employees Hub: role packs, default seeding, and spend guardrails."""

from forgecorp.employees.budget import (
    BudgetExceededError,
    check_spend_guardrails,
    compute_alert_level,
    estimate_call_cost_usd,
    evaluate_employee_budget,
    record_llm_spend,
)
from forgecorp.employees.role_packs import (
    CORE_SEED_SLUGS,
    DEPARTMENTS,
    ROLE_PACKS,
    get_role_pack,
    seed_default_employees,
)

__all__ = [
    "BudgetExceededError",
    "CORE_SEED_SLUGS",
    "DEPARTMENTS",
    "ROLE_PACKS",
    "check_spend_guardrails",
    "compute_alert_level",
    "estimate_call_cost_usd",
    "evaluate_employee_budget",
    "get_role_pack",
    "record_llm_spend",
    "seed_default_employees",
]
