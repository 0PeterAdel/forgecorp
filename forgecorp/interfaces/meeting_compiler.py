"""Compile bilingual (Arabic + English) voice-meeting transcripts into tasks.

The deterministic offline compiler extracts role mentions, action verbs, and
review assignments, then produces dependency-linked Fixed Task Contracts and
a 1-tap approval card. A custom ``planner`` callable can replace/extend the
heuristic parser when a live model is available.
"""

from __future__ import annotations

import re
import uuid
import asyncio
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from forgecorp.core.contract import AcceptanceCriterion, TaskContract, freeze_contract, layer1_json
from forgecorp.core.db import Database, iso, utcnow
from forgecorp.routing.ladder import CapabilityRouter, RoleRegistry, load_roles

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
LATIN_RE = re.compile(r"[A-Za-z]{2,}")
SENTENCE_SPLIT_RE = re.compile(r"[.!?؟\n;؛]+")

ROLE_ALIASES: dict[str, list[str]] = {
    "cto": [r"(?<![\w])@?cto(?![\w])", r"(?<![\w])@?architect(?![\w])", r"المدير\s+التقني", r"معماري"],
    "backend": [r"(?<![\w])@?backend(?![\w])", r"\bback[-\s]?end\b", r"(?<![\w])@?devops(?![\w])", r"(?<![\w])@?security(?![\w])", r"الباك\s*اند", r"(?<!ال)باك\s*اند", r"أمن"],
    "frontend": [r"(?<![\w])@?frontend(?![\w])", r"\bfront[-\s]?end\b", r"الفرونت\s*اند", r"الفرونت"],
    "analyst": [r"(?<![\w])@?analyst(?![\w])", r"(?<![\w])@?pm(?![\w])", r"المحلل", r"(?<!ال)محلل", r"مدير\s+المنتج"],
    "qa": [r"(?<![\w])@?qa(?![\w])", r"الجودة", r"(?<![\w])quality(?![\w])"],
}

ACTION_PATTERNS: list[tuple[str, list[str]]] = [
    ("review", [r"(?<![\w])(review|audit)(?![\w])", r"مراجعة|يراجع|تراجع|راجع|راجعي|نعتمد|اعتمد"]),
    ("test", [r"(?<![\w])(test|verify|check)(?![\w])", r"اختبر|يختبر|اختبار|تختبر|فحص|تشغيل"]),
    ("design", [r"(?<![\w])(design|architect\w*|plan)(?![\w])", r"صمم|يصمم|تصميم|خطط|خطة|التصميم"]),
    (
        "build",
        [
            r"(?<![\w])(build|implement|create|write|code|develop)(?![\w])",
            r"ابن|ابني|يبني|أنشئ|انشئ|ينفذ|نفذ|طور|يطور|تنفيذ|بناء|جهز|عدل|ربط",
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
    compiled_by: str = "deterministic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "title": self.title,
            "summary": self.summary,
            "tasks": [task.to_dict() for task in self.tasks],
            "segments": self.segments,
            "created_at": self.created_at,
            "compiled_by": self.compiled_by,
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
        self.last_planner_error: str | None = None

    def compile(
        self,
        transcript: str | Sequence[dict[str, Any]],
        *,
        title: str | None = None,
        plan_id: str | None = None,
        compiled_by: str | None = None,
    ) -> MeetingPlan:
        segments = split_segments(transcript)
        plan_id = plan_id or f"sprint-{uuid.uuid4().hex[:8]}"
        raw_tasks: list[dict[str, Any]] = []
        role_names = list(self.roles.roles)
        all_worker_roles = [name for name in ("cto", "backend", "frontend", "analyst", "qa") if name in self.roles.roles]

        if self.planner is not None:
            try:
                planned = self.planner("\n".join(segment["text"] for segment in segments), segments)
            except Exception as exc:  # noqa: BLE001 - planner failure falls back to deterministic parsing
                self.last_planner_error = str(exc)
                planned = None
            if isinstance(planned, dict):
                raw_tasks = list(planned.get("tasks") or [])
                title = title or planned.get("title")
            elif planned:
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
        seen_task_ids: set[str] = set()
        for index, raw in enumerate(raw_tasks, start=1):
            role_name = str(raw.get("role", "backend")).lower().lstrip("@")
            action = str(raw.get("action", "build")).lower()
            goal = _clean_goal(str(raw.get("goal", "")))
            if not goal:
                continue
            base_task_id = str(raw.get("task_id") or f"{plan_id}-{index:02d}-{role_name}")
            task_id = base_task_id
            suffix = 2
            while task_id in seen_task_ids:
                task_id = f"{base_task_id}-{suffix}"
                suffix += 1
            seen_task_ids.add(task_id)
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
        joined_text = " ".join(seg.get("text", "") for seg in segments)
        lang = detect_language(joined_text)
        if title:
            default_title = title
        elif lang == "ar":
            default_title = "خطة السبرنت من الاجتماع"
        elif lang == "mixed":
            default_title = "خطة السبرنت · Sprint Contract"
        else:
            default_title = "Sprint Contract from meeting"
        if lang == "ar":
            summary = (
                f"{len(compiled)} مهام: "
                + ", ".join(f"{role}={count}" for role, count in sorted(role_counts.items()))
                + f"؛ {len(design_ids)} تصميم، {len(build_ids)} تنفيذ، المراجعة تعتمد على كل المهام."
            )
        else:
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
            compiled_by=compiled_by or ("planner" if raw_tasks and self.planner is not None else "deterministic"),
        )


def _store_plan(db: Database, plan: MeetingPlan) -> dict[str, Any]:
    if not plan.tasks:
        raise ValueError("No actionable role assignments found in transcript")
    card_id = f"card-{plan.plan_id}"
    payload = plan.to_dict()
    db.save_approval_card(card_id, plan.title, payload, status="pending")
    db.audit(
        "meeting.compiled",
        actor="meeting-compiler",
        target=card_id,
        detail={
            "tasks": len(plan.tasks),
            "roles": sorted({task.role for task in plan.tasks}),
            "compiled_by": plan.compiled_by,
        },
    )
    card = db.get_approval_card(card_id)
    assert card is not None
    return card


def submit_meeting(
    db: Database,
    transcript: str | Sequence[dict[str, Any]],
    *,
    title: str | None = None,
    acceptance_commands: Mapping[str, Sequence[str]] | None = None,
    roles: RoleRegistry | None = None,
    plan_id: str | None = None,
    compiled_by: str | None = None,
) -> dict[str, Any]:
    """Compile a meeting deterministically and store a pending 1-tap approval card."""
    compiler = MeetingCompiler(roles=roles, acceptance_commands=acceptance_commands)
    plan = compiler.compile(transcript, title=title, plan_id=plan_id, compiled_by=compiled_by)
    return _store_plan(db, plan)


# --------------------------------------------------------------- LLM planner
class PlannedTaskModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: str = Field(min_length=1)
    action: str = "build"
    goal: str = Field(min_length=3)
    title: str | None = None
    task_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    participants: list[str] = Field(default_factory=list)
    language: str | None = None
    acceptance_criteria: list[Any] | None = None


class PlannedSprintModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    summary: str | None = None
    tasks: list[PlannedTaskModel] = Field(default_factory=list)


PLANNER_SYSTEM_PROMPT = (
    "You convert bilingual Arabic/English engineering meeting transcripts into a sprint plan. "
    "Return ONLY strict JSON matching this schema: "
    '{"title": string, "summary": string, "tasks": [{"role": one of cto|backend|frontend|analyst|qa, '
    '"action": one of design|build|test|review|analyze, "goal": string, '
    '"task_id": short slug, "depends_on": [task_id], "participants": [role], '
    '"language": "ar"|"en"|"mixed"}]}. '
    "Keep every concrete assignment from the transcript. Use the transcript language for goals. "
    "Do not invent tasks that nobody asked for. Do not wrap JSON in prose."
)


def parse_planner_json(text: str) -> dict[str, Any]:
    """Validate strict JSON from a planner model with Pydantic."""
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("planner response contained no JSON object")
    payload = json.loads(cleaned[start : end + 1])
    model = PlannedSprintModel.model_validate(payload)
    return model.model_dump()


class LLMPlanner:
    """Async planner backed by the capability router (strict JSON + validation)."""

    def __init__(self, router: CapabilityRouter, roles: RoleRegistry | None = None, role: str = "cto") -> None:
        self.router = router
        self.roles = roles or router.registry
        self.role = role if role in self.roles.roles else next(iter(self.roles.roles))

    async def plan(
        self, transcript: str, segments: Sequence[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        role_names = sorted(self.roles.roles)
        lines = [
            f"Role for this planning call: {self.role}. Available roles: {', '.join(role_names)}.",
            "Transcript:",
            transcript,
        ]
        if segments:
            lines.append("Segments:")
            lines.extend(f"{seg.get('speaker', 'human')}: {seg.get('text', '')}" for seg in segments)
        planner_timeout = float(os.environ.get("FORGECORP_PLANNER_TIMEOUT", "8"))
        prompt_messages = [
            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
            {"role": "user", "content": "\n".join(lines)},
        ]
        fast_complete = getattr(self.router, "complete_floor_coordinator", None)
        if fast_complete is not None:
            result = await fast_complete(
                prompt_messages,
                attempt_timeout=planner_timeout,
                total_timeout=min(planner_timeout + 2.0, 10.0),
                temperature=0.1,
                max_tokens=2000,
            )
        else:
            result = await asyncio.wait_for(
                self.router.complete(
                    self.role,
                    prompt_messages,
                    temperature=0.1,
                    max_tokens=2500,
                ),
                timeout=planner_timeout,
            )
        planned = parse_planner_json(result.content)
        valid_roles = set(self.roles.roles)
        valid_actions = {"design", "build", "test", "review", "analyze"}
        tasks: list[dict[str, Any]] = []
        for task in planned.get("tasks", []):
            role_name = str(task.get("role", "")).lower().lstrip("@")
            action = str(task.get("action", "build")).lower()
            goal = _clean_goal(str(task.get("goal", "")))
            if role_name not in valid_roles or action not in valid_actions or not goal:
                continue
            item = dict(task)
            item.update(role=role_name, action=action, goal=goal)
            item.setdefault("participants", [])
            tasks.append(item)
        if not tasks:
            raise ValueError("planner produced no valid tasks")
        return {"title": planned.get("title"), "summary": planned.get("summary"), "tasks": tasks}


async def submit_meeting_async(
    db: Database,
    transcript: str | Sequence[dict[str, Any]],
    *,
    title: str | None = None,
    acceptance_commands: Mapping[str, Sequence[str]] | None = None,
    roles: RoleRegistry | None = None,
    plan_id: str | None = None,
    router: CapabilityRouter | None = None,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """Compile with the LLM planner when configured, then validate/fallback.

    The deterministic bilingual parser is always the fallback when no router is
    available, the model errors, or the planner output fails validation.
    """
    registry = roles or load_roles()
    planned: dict[str, Any] | None = None
    planner_error: str | None = None
    if use_llm is None:
        use_llm = bool(router) and os.environ.get("FORGECORP_DISABLE_LLM_PLANNER", "") not in {"1", "true", "yes"}
    if use_llm and router is not None:
        try:
            planned = await LLMPlanner(router, registry).plan(
                "\n".join(segment["text"] for segment in split_segments(transcript))
            )
        except Exception as exc:  # noqa: BLE001 - deterministic fallback is mandatory
            planner_error = f"{type(exc).__name__}: {exc}"[:300]
            planned = None
    compiler = MeetingCompiler(
        roles=registry,
        acceptance_commands=acceptance_commands,
        planner=(lambda *_args: planned) if planned else None,
    )
    compiled_by = "llm" if planned else "deterministic"
    plan = compiler.compile(
        transcript,
        title=title,
        plan_id=plan_id,
        compiled_by=compiled_by,
    )
    if planned:
        errors = validate_contracts(plan)
        if errors or not plan.tasks:
            planner_error = planner_error or "; ".join(errors[:3]) or "empty plan"
            planned = None
            fallback_compiler = MeetingCompiler(roles=registry, acceptance_commands=acceptance_commands)
            plan = fallback_compiler.compile(
                transcript, title=title, plan_id=plan_id, compiled_by="deterministic"
            )
    if not plan.tasks:
        plan = compiler.compile(transcript, title=title, plan_id=plan_id, compiled_by="deterministic")
    card = _store_plan(db, plan)
    if planner_error:
        card["planner_error"] = planner_error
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
    id_map: dict[str, str] = {}
    plan_suffix = plan["plan_id"].split("-", 1)[-1][:8]
    for index, task in enumerate(plan["tasks"]):
        original_id = str(task["task_id"])
        target_id = original_id
        try:
            db.get_task(target_id)
        except KeyError:
            pass
        else:
            candidate = f"{original_id}-{plan_suffix}"
            counter = 2
            while True:
                try:
                    db.get_task(candidate)
                except KeyError:
                    break
                candidate = f"{original_id}-{plan_suffix}-{counter}"
                counter += 1
            target_id = candidate
        id_map[original_id] = target_id
        db.add_task(
            target_id,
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
        created.append(target_id)
    for task in plan["tasks"]:
        mapped_task_id = id_map[str(task["task_id"])]
        for dependency in task.get("depends_on", []):
            db.add_dependency(mapped_task_id, id_map.get(dependency, dependency))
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
    "LLMPlanner",
    "MeetingCompiler",
    "MeetingPlan",
    "PlannedSprintModel",
    "PlannedTaskModel",
    "approve_meeting",
    "detect_language",
    "parse_planner_json",
    "reject_meeting",
    "submit_meeting",
    "submit_meeting_async",
    "validate_contracts",
]
