"""Telegram mobile control (commands + 1-tap approvals) and ntfy push alerts.

Both classes run fully offline in dry-run mode (default when no token/topic is
configured) so exit-gate tests never need live credentials.
"""

from __future__ import annotations

import os
from typing import Any, Awaitable, Callable, Mapping, Sequence

import httpx

from forgecorp.core.db import Database

Callback = Callable[..., Any]


def _maybe_await(value: Any) -> Any:
    import inspect

    if inspect.isawaitable(value):
        return value
    return value


class NtfyNotifier:
    """Push alerts to an ntfy topic, or record them in dry-run mode."""

    def __init__(
        self,
        *,
        topic: str | None = None,
        server: str | None = None,
        dry_run: bool | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.topic = topic if topic is not None else os.environ.get("NTFY_TOPIC", "")
        self.server = (server or os.environ.get("NTFY_SERVER", "https://ntfy.sh")).rstrip("/")
        self.dry_run = dry_run if dry_run is not None else not bool(self.topic)
        self.timeout = timeout
        self.outbox: list[dict[str, Any]] = []

    async def send(self, title: str, message: str, *, priority: str = "default",
                   tags: Sequence[str] | None = None) -> dict[str, Any]:
        payload = {"title": title, "message": message, "priority": priority, "tags": list(tags or [])}
        if self.dry_run or not self.topic:
            self.outbox.append(payload)
            return {"sent": True, "dry_run": True, **payload}
        headers = {"Title": title, "Priority": priority}
        if tags:
            headers["Tags"] = ",".join(tags)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(f"{self.server}/{self.topic}", content=message.encode("utf-8"), headers=headers)
            return {"sent": response.status_code < 400, "dry_run": False, "status": response.status_code, **payload}
        except httpx.HTTPError as exc:
            return {"sent": False, "dry_run": False, "error": str(exc), **payload}


def format_approval_card(card: dict[str, Any]) -> tuple[str, list[list[dict[str, str]]]]:
    plan = card.get("plan") or card.get("payload") or {}
    tasks = plan.get("tasks", [])
    lines = [
        f"ForgeCorp Sprint Contract — {card.get('title') or plan.get('title', 'Sprint')}",
        plan.get("summary", ""),
        "",
    ]
    for task in tasks:
        deps = f" (after {', '.join(task['depends_on'])})" if task.get("depends_on") else ""
        lines.append(f"- {task['task_id']} [{task['role']}] {task['title']}{deps}")
    lines.extend(["", "Tap Approve & Launch to start execution."])
    buttons = [[
        {"text": "✅ Approve & Launch", "callback_data": f"approve:{card['card_id']}"},
        {"text": "❌ Reject", "callback_data": f"reject:{card['card_id']}"},
    ]]
    return "\n".join(lines).strip(), buttons


class TelegramBot:
    """Telegram command + callback handler with dry-run transport."""

    def __init__(
        self,
        *,
        token: str | None = None,
        allowed_chat_ids: Sequence[str] | None = None,
        dry_run: bool | None = None,
        on_approve: Callback | None = None,
        on_reject: Callback | None = None,
        on_status: Callback | None = None,
        on_tasks: Callback | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.token = token if token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")
        env_allowed = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
        if allowed_chat_ids is None:
            allowed_chat_ids = [item.strip() for item in env_allowed.split(",") if item.strip()]
        self.allowed_chat_ids = [str(item) for item in allowed_chat_ids]
        self.dry_run = dry_run if dry_run is not None else not bool(self.token)
        self.on_approve = on_approve
        self.on_reject = on_reject
        self.on_status = on_status
        self.on_tasks = on_tasks
        self.timeout = timeout
        self.outbox: list[dict[str, Any]] = []

    def is_authorized(self, chat_id: str) -> bool:
        if not self.allowed_chat_ids:
            return True
        return str(chat_id) in self.allowed_chat_ids

    async def send_message(self, chat_id: str, text: str,
                           buttons: Sequence[Sequence[Mapping[str, str]]] | None = None) -> dict[str, Any]:
        if not self.is_authorized(chat_id):
            return {"sent": False, "error": "unauthorized", "chat_id": str(chat_id)}
        payload = {"chat_id": str(chat_id), "text": text, "buttons": [list(row) for row in (buttons or [])]}
        if self.dry_run:
            self.outbox.append(payload)
            return {"sent": True, "dry_run": True, "receipt": f"dry-{len(self.outbox)}", **payload}
        body: dict[str, Any] = {"chat_id": str(chat_id), "text": text, "disable_web_page_preview": True}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [list(row) for row in buttons]}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage", json=body
                )
            data = response.json() if response.content else {}
            return {"sent": response.status_code == 200, "dry_run": False,
                    "receipt": str((data.get("result") or {}).get("message_id", ""))}
        except (httpx.HTTPError, ValueError) as exc:
            return {"sent": False, "dry_run": False, "error": str(exc), **payload}

    async def send_approval_card(self, card: dict[str, Any], chat_id: str = "owner") -> dict[str, Any]:
        text, buttons = format_approval_card(card)
        return await self.send_message(chat_id, text, buttons)

    async def _call(self, callback: Callback | None, *args: Any) -> Any:
        if callback is None:
            return None
        result = callback(*args)
        import inspect

        if inspect.isawaitable(result):
            result = await result
        return result

    async def handle_update(self, update: Mapping[str, Any]) -> dict[str, Any]:
        """Handle a Telegram update (message command or inline callback)."""
        callback_query = update.get("callback_query")
        message = update.get("message") or {}
        if callback_query is not None:
            chat_id = str(((callback_query.get("message") or {}).get("chat") or {}).get("id", ""))
            data = str(callback_query.get("data", ""))
            if not self.is_authorized(chat_id):
                return {"ok": False, "response": "Unauthorized chat."}
            action, _, card_id = data.partition(":")
            if action == "approve":
                result = await self._call(self.on_approve, card_id, f"telegram:{chat_id}")
                response = f"Approved and launched {card_id}." if result is not None else f"Approval recorded for {card_id}."
                return {"ok": True, "action": "approve", "card_id": card_id, "response": response, "result": result}
            if action == "reject":
                result = await self._call(self.on_reject, card_id, f"telegram:{chat_id}")
                return {"ok": True, "action": "reject", "card_id": card_id,
                        "response": f"Rejected {card_id}.", "result": result}
            return {"ok": False, "response": f"Unknown action: {data}"}

        chat_id = str((message.get("chat") or {}).get("id", ""))
        text = str(message.get("text", "")).strip()
        if not self.is_authorized(chat_id):
            return {"ok": False, "response": "Unauthorized chat."}
        if not text:
            return {"ok": False, "response": "Empty message."}
        command, _, argument = text.partition(" ")
        command = command.split("@")[0].lower()
        argument = argument.strip()

        if command == "/start" or command == "/help":
            return {"ok": True, "response": "Commands: /status, /tasks, /approve <card_id>, /reject <card_id>."}
        if command == "/status":
            result = await self._call(self.on_status)
            return {"ok": True, "response": str(result or "Status unavailable."), "result": result}
        if command == "/tasks":
            result = await self._call(self.on_tasks)
            return {"ok": True, "response": str(result or "No tasks."), "result": result}
        if command == "/approve" and argument:
            result = await self._call(self.on_approve, argument, f"telegram:{chat_id}")
            return {"ok": True, "action": "approve", "card_id": argument,
                    "response": f"Approved and launched {argument}." if result is not None else f"Approval recorded for {argument}.",
                    "result": result}
        if command == "/reject" and argument:
            result = await self._call(self.on_reject, argument, f"telegram:{chat_id}")
            return {"ok": True, "action": "reject", "card_id": argument,
                    "response": f"Rejected {argument}.", "result": result}
        return {"ok": False, "response": f"Unknown command: {command}"}


def make_bot(db: Database, *, dry_run: bool | None = None, notifier: NtfyNotifier | None = None) -> TelegramBot:
    """Wire a TelegramBot to the local database approval flow."""
    from forgecorp.interfaces.meeting_compiler import approve_meeting, reject_meeting

    notifier = notifier or NtfyNotifier(dry_run=True)

    async def on_approve(card_id: str, approver: str) -> dict[str, Any]:
        result = approve_meeting(db, card_id, approver=approver)
        await notifier.send("Sprint approved", f"{card_id}: {len(result.get('created_tasks', []))} tasks")
        return result

    async def on_reject(card_id: str, approver: str) -> dict[str, Any]:
        return reject_meeting(db, card_id, approver=approver)

    def on_status() -> str:
        tasks = db.list_tasks()
        counts: dict[str, int] = {}
        for task in tasks:
            counts[task.status] = counts.get(task.status, 0) + 1
        return f"Tasks: {len(tasks)} " + " ".join(f"{key}={value}" for key, value in sorted(counts.items()))

    def on_tasks() -> str:
        lines = [f"{task.id} [{task.status}] {task.title}" for task in db.list_tasks()]
        return "\n".join(lines[:30]) or "No tasks."

    return TelegramBot(
        dry_run=dry_run,
        on_approve=on_approve,
        on_reject=on_reject,
        on_status=on_status,
        on_tasks=on_tasks,
    )
