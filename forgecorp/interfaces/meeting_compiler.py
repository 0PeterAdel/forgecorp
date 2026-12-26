"""Compile bilingual (Arabic + English) voice-meeting transcripts into tasks.

The deterministic offline compiler extracts role mentions, action verbs, and
review assignments, then produces dependency-linked Fixed Task Contracts and
a 1-tap approval card. A custom ``planner`` callable can replace/extend the
heuristic parser when a live model is available.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping, Sequence

from forgecorp.core.contract import AcceptanceCriterion, TaskContract, freeze_contract, layer1_json
from forgecorp.core.db import Database, iso, utcnow
from forgecorp.routing.ladder import RoleRegistry, load_roles

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
LATIN_RE = re.compile(r"[A-Za-z]{2,}")
SENTENCE_SPLIT_RE = re.compile(r"[.!?؟\n;؛]+")

ROLE_ALIASES: dict[str, list[str]] = {
    "cto": [r"(?<![\w])@?cto(?![\w])", r"المدير\s+التقني"],
    "backend": [r"(?<![\w])@?backend(?![\w])", r"\bback[-\s]?end\b", r"الباك\s*اند", r"(?<!ال)باك\s*اند"],
    "frontend": [r"(?<![\w])@?frontend(?![\w])", r"\bfront[-\s]?end\b", r"الفرونت\s*اند", r"الفرونت"],
    "analyst": [r"(?<![\w])@?analyst(?![\w])", r"المحلل", r"(?<!ال)محلل"],
    "qa": [r"(?<![\w])@?qa(?![\w])", r"الجودة", r"(?<![\w])quality(?![\w])"],
}

ACTION_PATTERNS: list[tuple[str, list[str]]] = [
    ("review", [r"(?<![\w])(review|audit)(?![\w])", r"مراجعة|يراجع|تراجع|راجع|راجعي"]),
    ("test", [r"(?<![\w])(test|verify|check)(?![\w])", r"اختبر|يختبر|اختبار|تختبر|فحص"]),
    ("design", [r"(?<![\w])(design|architect\w*|plan)(?![\w])", r"صمم|يصمم|تصميم|خطط|خطة|التصميم"]),
    (
        "build",
        [
            r"(?<![\w])(build|implement|create|write|code|develop)(?![\w])",
            r"ابن|ابني|يبني|أنشئ|انشئ|ينفذ|نفذ|طور|يطور|تنفيذ|بناء",
        ],
    ),
    ("analyze", [r"(?<![\w])(analy[sz]\w*|research)(?![\w])", r"حلل|يحلل|تحليل"]),
]

ALL_MARKERS = [
    r"all\s+four", r"all\s+roles", r"everyone", r"all\s+of\s+you", r"the\s+whole\s+team",
    r"الكل", r"كل\s+الفريق", r"جميع\s+الأدوار", r"الأربعة", r"كل\s+الأدوار",
]

ACTION_TITLES = {
    "design": "Design",
    "build": "Build",
    "test": "Test",
    "review": "Review",
    "analyze": "Analyze",
}

DEFAULT_ACCEPTANCE: dict[str, list[str]] = {
    "design": ["test -s docs/design.md"],
    "build": ["pytest -q"],
    "test": ["pytest -q"],
    "review": ["pytest -q"],
    "analyze": ["pytest -q"],
}


def _matches_any(text: str, patterns: Sequence[str]) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def detect_roles(text: str, roles: Sequence[str] | None = None) -> list[str]:
    found: list[tuple[int, str]] = []
    for role_name, patterns in ROLE_ALIASES.items():
        if roles is not None and role_name not in roles:
            continue
        positions = [
            match.start()
            for pattern in patterns
            for match in re.finditer(pattern, text, flags=re.IGNORECASE)
        ]
        if positions:
            found.append((min(positions), role_name))
    found.sort()
    return [role_name for _, role_name in found]


def detect_action(text: str) -> str | None:
    for action, patterns in ACTION_PATTERNS:
        if _matches_any(text, patterns):
            return action
    return None


def detect_language(text: str) -> str:
    has_ar = bool(ARABIC_RE.search(text))
    has_en = bool(LATIN_RE.search(text))
    if has_ar and has_en:
        return "mixed"
    if has_ar:
        return "ar"
    return "en"


def split_segments(transcript: str | Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    if isinstance(transcript, str):
        segments: list[dict[str, str]] = []
        for line in transcript.splitlines():
            line = line.strip()
            if not line:
                continue
            speaker = "human"
            text = line
            if ":" in line:
                prefix, rest = line.split(":", 1)
                if len(prefix) <= 32 and " " not in prefix.strip() or prefix.strip().startswith("@"):
                    speaker, text = prefix.strip(), rest.strip()
            segments.append({"speaker": speaker, "text": text})
        return segments
    return [
        {"speaker": str(item.get("speaker", "human")), "text": str(item.get("text", ""))}
        for item in transcript
    ]


def _clean_goal(text: str) -> str:
    return " ".join(text.split()).strip()


@dataclass(slots=True)
class CompiledTask:
    task_id: str
    title: str
    goal: str
    role: str
    action: str
    depends_on: list[str]
    acceptance_criteria: list[dict[str, Any]]
    branch: str
    language: str
    participants: list[str] = field(default_factory=list)
    contract: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MeetingPlan:
    plan_id: str
    title: str
    summary: str
    tasks: list[CompiledTask]
    segments: list[dict[str, str]]
    created_at: str = field(default_factory=lambda: iso(utcnow()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "title": self.title,
            "summary": self.summary,
            "tasks": [task.to_dict() for task in self.tasks],
            "segments": self.segments,
            "created_at": self.created_at,
        }


Planner = Callable[[str, list[dict[str, str]]], dict[str, Any] | list[dict[str, Any]]]


class MeetingCompiler:
    """Turns a meeting transcript into dependency-linked Task Contracts."""

    def __init__(
        self,
        roles: RoleRegistry | None = None,
        *,
        acceptance_commands: Mapping[str, Sequence[str]] | None = None,
        planner: Planner | None = None,
    ) -> None:
        self.roles = roles or load_roles()
        self.acceptance_commands = {
            **DEFAULT_ACCEPTANCE,
            **{key: list(value) for key, value in (acceptance_commands or {}).items()},
        }
        self.planner = planner

    def compile(
        self,
        transcript: str | Sequence[dict[str, Any]],
        *,
        title: str | None = None,
        plan_id: str | None = None,
    ) -> MeetingPlan:
        segments = split_segments(transcript)
        plan_id = plan_id or f"sprint-{uuid.uuid4().hex[:8]}"
        raw_tasks: list[dict[str, Any]] = []
        role_names = list(self.roles.roles)
        all_worker_roles = [name for name in ("cto", "backend", "frontend", "analyst", "qa") if name in self.roles.roles]

        if self.planner is not None:
            planned = self.planner("\n".join(segment["text"] for segment in segments), segments)
            if isinstance(planned, dict):
                raw_tasks = list(planned.get("tasks") or [])
                title = title or planned.get("title")
            else:
                raw_tasks = list(planned)

        if not raw_tasks:
            for segment in segments:
                text = segment["text"]
                for sentence in SENTENCE_SPLIT_RE.split(text):
                    sentence = _clean_goal(sentence)
                    if len(sentence) < 4:
                        continue
                    action = detect_action(sentence)
                    if action is None:
                        continue
                    roles_in_sentence = [role for role in detect_roles(sentence, role_names)]
                    all_flag = _matches_any(sentence, ALL_MARKERS)
                    if not roles_in_sentence and all_flag and action == "review":
                        roles_in_sentence = list(all_worker_roles)
                    if not roles_in_sentence:
                        continue

                    if action == "review" and (all_flag or len(roles_in_sentence) > 1):
                        participants = (
                            [role for role in all_worker_roles if role in roles_in_sentence or all_flag]
                            if all_flag
                            else list(roles_in_sentence)
                        )
                        owner = "qa" if ("qa" in roles_in_sentence or all_flag) and "qa" in role_names else roles_in_sentence[0]
                        raw_tasks.append({
                            "role": owner,
                            "action": action,
                            "goal": sentence,
                            "participants": participants,
                        })
                    else:
                        for role_name in roles_in_sentence:
                            raw_tasks.append({"role": role_name, "action": action, "goal": sentence})

        compiled: list[CompiledTask] = []
        for index, raw in enumerate(raw_tasks, start=1):
            role_name = str(raw.get("role", "backend")).lower().lstrip("@")
            action = str(raw.get("action", "build")).lower()
            goal = _clean_goal(str(raw.get("goal", "")))
            if not goal:
                continue
            task_id = str(raw.get("task_id") or f"{plan_id}-{index:02d}-{role_name}")
            commands = raw.get("acceptance_criteria") or self.acceptance_commands.get(action) or ["pytest -q"]
            criteria = [
                {"command": item} if isinstance(item, str) else dict(item) for item in commands
            ]
            branch_source = re.sub(r"[^a-z0-9-]+", "-", f"{plan_id}-{index:02d}-{role_name}".lower()).strip("-")
            role_cfg = self.roles.roles.get(role_name)
            contract = freeze_contract(
                task_id=task_id,
                goal=goal,
                goal_ancestry=[plan_id],
                acceptance_criteria=criteria,
                branch=f"feat/{branch_source}",
                preferred_role_tier=role_cfg.preferred_tier if role_cfg else "strong",
                role=role_name,
                in_progress=[f"{action}: {goal[:120]}"],
            )
            compiled.append(
                CompiledTask(
                    task_id=task_id,
                    title=f"{ACTION_TITLES.get(action, action.title())}: {goal[:80]}",
                    goal=goal,
                    role=role_name,
                    action=action,
                    depends_on=[str(dep) for dep in raw.get("depends_on") or []],
                    acceptance_criteria=criteria,
                    branch=f"feat/{branch_source}",
                    language=str(raw.get("language") or detect_language(goal)),
                    participants=[str(p) for p in raw.get("participants") or []],
                    contract=contract.model_dump(mode="json"),
                )
            )

        # Deterministic dependency edges by work phase:
        # design -> build -> test -> review.
        design_ids = [task.task_id for task in compiled if task.action == "design"]
        build_ids = [task.task_id for task in compiled if task.action == "build"]
        non_review_ids = [task.task_id for task in compiled if task.action != "review"]
        for task in compiled:
            deps = list(task.depends_on)
            if task.action == "build":
                deps.extend(design_ids)
            elif task.action == "test":
                deps.extend(build_ids or design_ids)
            elif task.action == "review":
                deps.extend(non_review_ids)
            task.depends_on = sorted({dep for dep in deps if dep != task.task_id and dep not in {t.task_id for t in compiled if t.task_id == dep and dep == task.task_id}})
            # Drop references to tasks that do not exist in this plan.
            valid_ids = {t.task_id for t in compiled}
            task.depends_on = [dep for dep in task.depends_on if dep in valid_ids]

        role_counts: dict[str, int] = {}
        for task in compiled:
            role_counts[task.role] = role_counts.get(task.role, 0) + 1
        default_title = title or "Sprint Contract from meeting"
        summary = (
            f"{len(compiled)} tasks: "
            + ", ".join(f"{role}={count}" for role, count in sorted(role_counts.items()))
            + f"; {len(design_ids)} design, {len(build_ids)} build, reviews depend on all work."
        )
        return MeetingPlan(
            plan_id=plan_id,
            title=default_title,
            summary=summary,
            tasks=compiled,
            segments=segments,
        )


def submit_meeting(
    db: Database,
    transcript: str | Sequence[dict[str, Any]],
    *,
    title: str | None = None,
    acceptance_commands: Mapping[str, Sequence[str]] | None = None,
    roles: RoleRegistry | None = None,
    plan_id: str | None = None,
) -> dict[str, Any]:
    """Compile a meeting and store a pending 1-tap approval card."""
    compiler = MeetingCompiler(roles=roles, acceptance_commands=acceptance_commands)
    plan = compiler.compile(transcript, title=title, plan_id=plan_id)
    if not plan.tasks:
        raise ValueError("No actionable role assignments found in transcript")
    card_id = f"card-{plan.plan_id}"
    payload = plan.to_dict()
    db.save_approval_card(card_id, plan.title, payload, status="pending")
    db.audit(
        "meeting.compiled",
        actor="meeting-compiler",
        target=card_id,
        detail={"tasks": len(plan.tasks), "roles": sorted({task.role for task in plan.tasks})},
    )
    card = db.get_approval_card(card_id)
    assert card is not None
    return card


def approve_meeting(db: Database, card_id: str, approver: str = "human") -> dict[str, Any]:
    """1-tap approval: materialize the plan into DB tasks + dependency edges."""
    card = db.get_approval_card(card_id)
    if card is None:
        raise KeyError(card_id)
    if card["status"] != "pending":
        return {
            "card_id": card_id,
            "status": card["status"],
            "already_decided": True,
            "created_tasks": [],
            "plan": card["plan"],
        }
    plan = card["plan"]
    if not db.decide_approval_card(card_id, "approved", approver):
        return {"card_id": card_id, "status": "approved", "already_decided": True, "created_tasks": [], "plan": plan}
    created: list[str] = []
    for index, task in enumerate(plan["tasks"]):
        db.add_task(
            task["task_id"],
            task["title"],
            task["goal"],
            role=task["role"],
            parent_id=None,
            goal_ancestry=[plan["plan_id"]],
            priority=100 - index,
            acceptance_criteria=task["acceptance_criteria"],
            branch=task["branch"],
            status="ready",
        )
        created.append(task["task_id"])
    for task in plan["tasks"]:
        for dependency in task.get("depends_on", []):
            db.add_dependency(task["task_id"], dependency)
    db.refresh_blocked_tasks()
    db.audit(
        "meeting.approved",
        actor=approver,
        target=card_id,
        detail={"created_tasks": created, "plan_id": plan["plan_id"]},
    )
    return {"card_id": card_id, "status": "approved", "created_tasks": created, "plan": plan, "already_decided": False}


def reject_meeting(db: Database, card_id: str, approver: str = "human") -> dict[str, Any]:
    card = db.get_approval_card(card_id)
    if card is None:
        raise KeyError(card_id)
    decided = db.decide_approval_card(card_id, "rejected", approver)
    db.audit("meeting.rejected", actor=approver, target=card_id, detail={"decided": decided})
    return {"card_id": card_id, "status": "rejected", "already_decided": not decided, "created_tasks": []}


def validate_contracts(plan: MeetingPlan) -> list[str]:
    """Return validation errors for the plan's frozen Task Contracts."""
    errors: list[str] = []
    ids = {task.task_id for task in plan.tasks}
    for task in plan.tasks:
        try:
            contract = TaskContract.model_validate(task.contract)
            payload = layer1_json(contract)
            if len(payload) > 3000:
                errors.append(f"{task.task_id}: layer1 too large")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{task.task_id}: invalid contract: {exc}")
        for dependency in task.depends_on:
            if dependency not in ids:
                errors.append(f"{task.task_id}: unknown dependency {dependency}")
    return errors


__all__ = [
    "AcceptanceCriterion",
    "CompiledTask",
    "MeetingCompiler",
    "MeetingPlan",
    "approve_meeting",
    "detect_language",
    "reject_meeting",
    "submit_meeting",
    "validate_contracts",
]
