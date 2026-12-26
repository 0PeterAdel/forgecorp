"""Fixed Task Contract and 4-layer progressive context recovery.

Layer 1 (always injected): deterministic task_contract.json, <= 3,000 chars.
Layer 2 (on resume): deterministic recovery package, <= 12,000 chars.
Layer 3 (on demand): session_read pages, <= 8,000 chars per page.
Layer 4 (handoff prompt): short instruction (~450 chars) telling the next
harness to verify real repository state and continue.

No LLM summarization is used at any layer. Secrets are redacted before output.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from pydantic import BaseModel, Field, field_validator

from forgecorp.core.db import Database, iso, utcnow
from forgecorp.routing.secret_proxy import redact_secrets

LAYER1_MAX_CHARS = 3000
LAYER2_MAX_CHARS = 12000
LAYER3_PAGE_CHARS = 8000
ERROR_TAIL_MAX_CHARS = 400


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[: limit - 3].rstrip() + "..."


class AcceptanceCriterion(BaseModel):
    command: str
    cwd: str | None = None
    timeout_seconds: int = 300

    @field_validator("command")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("acceptance criterion command must not be empty")
        return value


class GitState(BaseModel):
    branch: str | None = None
    commit: str | None = None
    file_leases: list[str] = Field(default_factory=list)


class DeltaState(BaseModel):
    done: list[str] = Field(default_factory=list)
    in_progress: list[str] = Field(default_factory=list)
    last_error_tail: str = ""

    @field_validator("last_error_tail")
    @classmethod
    def _cap_error(cls, value: str) -> str:
        return _truncate(redact_secrets(value or ""), ERROR_TAIL_MAX_CHARS)


class TaskContract(BaseModel):
    task_id: str
    goal: str
    goal_ancestry: list[str] = Field(default_factory=list)
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    git: GitState = Field(default_factory=GitState)
    delta_state: DeltaState = Field(default_factory=DeltaState)
    preferred_role_tier: str = "strong"
    role: str = "backend"
    updated_at: str = Field(default_factory=lambda: iso(utcnow()))

    @field_validator("acceptance_criteria", mode="before")
    @classmethod
    def _coerce_criteria(cls, value: Any) -> Any:
        if value is None:
            return []
        result = []
        for item in value:
            if isinstance(item, str):
                result.append({"command": item})
            elif isinstance(item, dict) and "command" in item:
                result.append(item)
            else:
                raise ValueError(f"Unsupported acceptance criterion: {item!r}")
        return result


def evaluate_contract(contract: TaskContract) -> str:
    """Serialize Layer 1 deterministically (compact JSON)."""
    return json.dumps(contract.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def enforce_layer1_budget(contract: TaskContract, max_chars: int = LAYER1_MAX_CHARS) -> TaskContract:
    """Trim optional verbose fields deterministically until Layer 1 fits."""
    data = contract.model_dump(mode="json")

    def size() -> int:
        return len(json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True))

    if size() > max_chars:
        data["goal"] = _truncate(data["goal"], 600)
    while size() > max_chars and data["goal_ancestry"]:
        data["goal_ancestry"] = data["goal_ancestry"][: max(0, len(data["goal_ancestry"]) - 1)]
    while size() > max_chars and data["git"]["file_leases"]:
        data["git"]["file_leases"] = data["git"]["file_leases"][: max(0, len(data["git"]["file_leases"]) - 1)]
    while size() > max_chars and len(data["acceptance_criteria"]) > 1:
        data["acceptance_criteria"] = data["acceptance_criteria"][: -1]
    if size() > max_chars:
        data["acceptance_criteria"] = data["acceptance_criteria"][:1]
        if data["acceptance_criteria"]:
            data["acceptance_criteria"][0]["command"] = _truncate(data["acceptance_criteria"][0]["command"], 200)
    if size() > max_chars:
        data["goal"] = _truncate(data["goal"], 120)
    if size() > max_chars:
        data["delta_state"]["done"] = data["delta_state"]["done"][:3]
        data["delta_state"]["in_progress"] = data["delta_state"]["in_progress"][:3]
        data["delta_state"]["last_error_tail"] = _truncate(data["delta_state"]["last_error_tail"], 120)
    if size() > max_chars:
        data["delta_state"]["done"] = []
        data["delta_state"]["in_progress"] = []
        data["delta_state"]["last_error_tail"] = ""
    if size() > max_chars:
        data["task_id"] = _truncate(data["task_id"], 64)
        data["role"] = _truncate(data["role"], 24)
        data["preferred_role_tier"] = _truncate(data["preferred_role_tier"], 24)
    if size() > max_chars:
        data["acceptance_criteria"] = []
    if size() > max_chars:
        data["goal"] = _truncate(data["goal"], 20)
    if size() > max_chars:
        data["goal_ancestry"] = []
        data["git"]["file_leases"] = []
    return TaskContract.model_validate(data)


def freeze_contract(
    *,
    task_id: str,
    goal: str,
    goal_ancestry: Sequence[str] | None = None,
    acceptance_criteria: Sequence[str | dict[str, Any]] | None = None,
    branch: str | None = None,
    commit: str | None = None,
    file_leases: Sequence[str] | None = None,
    done: Sequence[str] | None = None,
    in_progress: Sequence[str] | None = None,
    last_error_tail: str = "",
    preferred_role_tier: str = "strong",
    role: str = "backend",
) -> TaskContract:
    contract = TaskContract(
        task_id=task_id,
        goal=redact_secrets(goal),
        goal_ancestry=list(goal_ancestry or []),
        acceptance_criteria=list(acceptance_criteria or []),
        git=GitState(branch=branch, commit=commit, file_leases=list(file_leases or [])),
        delta_state=DeltaState(
            done=list(done or []),
            in_progress=list(in_progress or []),
            last_error_tail=redact_secrets(last_error_tail),
        ),
        preferred_role_tier=preferred_role_tier,
        role=role,
    )
    return enforce_layer1_budget(contract)


def layer1_json(contract: TaskContract) -> str:
    """Return the Layer 1 payload, guaranteed <= 3,000 characters."""
    bounded = enforce_layer1_budget(contract)
    payload = evaluate_contract(bounded)
    if len(payload) > LAYER1_MAX_CHARS:  # pragma: no cover - guard against future fields
        raise ValueError(f"Layer 1 payload exceeds {LAYER1_MAX_CHARS} chars")
    return payload


def write_contract_file(contract: TaskContract, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(layer1_json(contract), encoding="utf-8")
    return target


def load_contract_file(path: str | Path) -> TaskContract:
    return TaskContract.model_validate_json(Path(path).read_text(encoding="utf-8"))


def _clip_lines(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 20:
        return text[:limit]
    head = text[: limit - 40]
    return head + "\n...[section truncated to fit budget]"


def build_recovery_package(
    contract: TaskContract,
    *,
    git_status: str = "",
    git_diff: str = "",
    tool_events: Iterable[str | dict[str, Any]] = (),
    session_hint: str | None = None,
    max_chars: int = LAYER2_MAX_CHARS,
    extra_secrets: Iterable[str] = (),
) -> str:
    """Build Layer 2 deterministically, redacted and capped at 12,000 chars."""
    events: list[str] = []
    for event in tool_events:
        text = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False, sort_keys=True)
        events.append(redact_secrets(text, extra_secrets))
    status_text = redact_secrets(git_status.strip(), extra_secrets)
    diff_text = redact_secrets(git_diff.strip(), extra_secrets)
    contract_text = layer1_json(contract)

    header = f"# ForgeCorp recovery package\nlayer1_contract:\n{contract_text}\n"
    tail_hint = session_hint or (
        "Layer 3: call session_read(session_id, page) for raw logs if more context is needed."
    )

    def assemble(status: str, diff: str, event_text: str) -> str:
        return (
            header
            + "\n## git status\n"
            + (status or "(clean)")
            + "\n## git diff\n"
            + (diff or "(no diff)")
            + "\n## recent tool events\n"
            + (event_text or "(none)")
            + "\n## next step\n"
            + tail_hint
            + "\n"
        )

    event_text = "\n".join(events)
    package = assemble(status_text, diff_text, event_text)
    if len(package) <= max_chars:
        return package

    # Deterministic budget order: drop older events, then trim diff, then status.
    events = events[-20:]
    event_text = "\n".join(events)
    status_text = _clip_lines(status_text, 1500)
    package = assemble(status_text, "", event_text)
    remaining = max_chars - len(package)
    if remaining > 100:
        diff_text = _clip_lines(diff_text, remaining)
    else:
        diff_text = ""
    package = assemble(status_text, diff_text, event_text)
    if len(package) > max_chars:
        # Keep at least the Layer 1 contract and truncate the rest hard.
        overflow = len(package) - max_chars
        event_text = _clip_lines(event_text, max(0, len(event_text) - overflow - 30))
        package = assemble(status_text, diff_text, event_text)
    if len(package) > max_chars:
        package = package[: max_chars - 24] + "\n...[recovery truncated]"
    return package


def build_handoff_prompt(contract: TaskContract) -> str:
    """Layer 4: short prompt for the next harness (~450 chars)."""
    branch = contract.git.branch or "the task branch"
    command = contract.acceptance_criteria[0].command if contract.acceptance_criteria else "the acceptance commands"
    prompt = (
        f"You are taking over task {contract.task_id} on branch {branch}.\n"
        "A previous harness stopped. No LLM summary is trusted.\n"
        "1. Read task_contract.json and the recovery package.\n"
        "2. Check the real repo state: git status, git diff, recent files.\n"
        f"3. Continue the unfinished work and run: {command}.\n"
        "Do not ask for confirmation. Leave the repo clean and report evidence."
    )
    return _truncate(prompt, 480)


def session_read(
    db: Database,
    session_id: str,
    *,
    page: int = 1,
    page_chars: int = LAYER3_PAGE_CHARS,
    extra_secrets: Iterable[str] = (),
) -> dict[str, Any]:
    """Layer 3: read raw session logs in deterministic pages."""
    if page < 1:
        raise ValueError("page must be >= 1")
    events = db.session_events(session_id)
    lines: list[str] = []
    for event in events:
        payload = redact_secrets(str(event["payload"]), extra_secrets)
        lines.append(f"[{event['id']}] {event['ts']} {event['kind']}: {payload}")
    full = "\n".join(lines)
    pages = [full[i : i + page_chars] for i in range(0, len(full), page_chars)] or [""]
    if page > len(pages):
        return {"session_id": session_id, "page": page, "total_pages": len(pages), "content": ""}
    return {
        "session_id": session_id,
        "page": page,
        "total_pages": len(pages),
        "content": pages[page - 1],
    }


def resume_context(
    db: Database,
    contract: TaskContract,
    *,
    git_status: str = "",
    git_diff: str = "",
    tool_events: Iterable[str | dict[str, Any]] = (),
    session_id: str | None = None,
    extra_secrets: Iterable[str] = (),
) -> dict[str, str]:
    """Assemble all layers for a handoff to a new harness."""
    layer1 = layer1_json(contract)
    layer2 = build_recovery_package(
        contract,
        git_status=git_status,
        git_diff=git_diff,
        tool_events=tool_events,
        extra_secrets=extra_secrets,
    )
    layer4 = build_handoff_prompt(contract)
    result = {
        "layer1_contract_json": layer1,
        "layer2_recovery": layer2,
        "layer4_handoff_prompt": layer4,
        "frozen_at": iso(datetime.now(timezone.utc)),
    }
    if session_id:
        page = session_read(db, session_id, page=1, extra_secrets=extra_secrets)
        result["layer3_session_hint"] = (
            f"session_read('{session_id}', page=1) -> {page['total_pages']} page(s) available"
        )
    return result
