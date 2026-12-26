"""Telegram mobile control (commands + 1-tap approvals) and ntfy push alerts.

Both classes use real async ``httpx`` transports by default. ``dry_run=True``
is a test-only flag that records messages in ``outbox`` instead of sending
them. When credentials are missing, methods return an explicit
``*_not_configured`` error instead of pretending to send.
"""

from __future__ import annotations

import asyncio
import inspect
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Sequence

import httpx

from forgecorp.core.db import Database

Callback = Callable[..., Any]


def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return value
    return value


class NtfyNotifier:
    """Push alerts to an ntfy topic with priority, tags, click, and actions."""

    def __init__(
        self,
        *,
        topic: str | None = None,
        server: str | None = None,
        dry_run: bool = False,
        timeout: float = 5.0,
        token: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.topic = topic if topic is not None else os.environ.get("NTFY_TOPIC", "")
        self.server = (server or os.environ.get("NTFY_SERVER", "https://ntfy.sh")).rstrip("/")
        self.dry_run = bool(dry_run)
        self.token = token if token is not None else os.environ.get("NTFY_TOKEN", "")
        self.timeout = timeout
        self._client = client
        self.outbox: list[dict[str, Any]] = []

    async def send(
        self,
        title: str,
        message: str,
        *,
        priority: str = "default",
        tags: Sequence[str] | None = None,
        actions: Sequence[Mapping[str, str]] | None = None,
        click: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "title": title,
            "message": message,
            "priority": priority,
            "tags": list(tags or []),
            "actions": [dict(action) for action in (actions or [])],
        }
        if self.dry_run:
            self.outbox.append(payload)
            return {"sent": True, "dry_run": True, **payload}
        if not self.topic:
            return {"sent": False, "dry_run": False, "error": "ntfy_not_configured", **payload}
        headers: dict[str, str] = {"Title": title, "Priority": str(priority)}
        if tags:
            headers["Tags"] = ",".join(tags)
        if click:
            headers["Click"] = click
        if actions:
            # ntfy Actions header: "action, label, url; action, label, url"
            headers["Actions"] = "; ".join(
                ", ".join(
                    part for part in (
                        str(action.get("action", "view")),
                        str(action.get("label", "Open")),
                        str(action.get("url", "")),
                    ) if part
                )
                for action in actions
            )
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        client = self._client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.post(
                f"{self.server}/{self.topic}",
                content=message.encode("utf-8"),
                headers=headers,
            )
            return {
                "sent": response.status_code < 400,
                "dry_run": False,
                "status": response.status_code,
                **payload,
            }
        except httpx.HTTPError as exc:
            return {"sent": False, "dry_run": False, "error": str(exc), **payload}
        finally:
            if owned:
                await client.aclose()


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
    """Telegram command + callback handler with real Bot API transport."""

    def __init__(
        self,
        *,
        token: str | None = None,
        allowed_chat_ids: Sequence[str] | None = None,
        dry_run: bool = False,
        on_approve: Callback | None = None,
        on_reject: Callback | None = None,
        on_status: Callback | None = None,
        on_tasks: Callback | None = None,
        on_voice: Callback | None = None,
        timeout: float = 15.0,
        api_base: str = "https://api.telegram.org",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.token = token if token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")
        env_allowed = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
        if allowed_chat_ids is None:
            allowed_chat_ids = [item.strip() for item in env_allowed.split(",") if item.strip()]
        self.allowed_chat_ids = [str(item) for item in allowed_chat_ids]
        self.dry_run = bool(dry_run)
        self.on_approve = on_approve
        self.on_reject = on_reject
        self.on_status = on_status
        self.on_tasks = on_tasks
        self.on_voice = on_voice
        self.timeout = timeout
        self.api_base = api_base.rstrip("/")
        self._client = client
        self.outbox: list[dict[str, Any]] = []
        self._offset: int | None = None

    def is_authorized(self, chat_id: str) -> bool:
        if not self.allowed_chat_ids:
            return True
        return str(chat_id) in self.allowed_chat_ids

    @property
    def _api(self) -> str:
        return f"{self.api_base}/bot{self.token}"

    async def _request(
        self,
        http_method: str,
        tg_method: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        client = self._client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.request(
                http_method,
                f"{self._api}/{tg_method}",
                json=json,
                params=params,
                data=data,
                files=files,
            )
            try:
                body = response.json() if response.content else {}
            except ValueError:
                body = {"raw": response.text[:300]}
            return response.status_code, body
        finally:
            if owned:
                await client.aclose()

    async def send_message(
        self,
        chat_id: str,
        text: str,
        buttons: Sequence[Sequence[Mapping[str, str]]] | None = None,
    ) -> dict[str, Any]:
        if not self.is_authorized(chat_id):
            return {"sent": False, "error": "unauthorized", "chat_id": str(chat_id)}
        payload = {
            "chat_id": str(chat_id),
            "text": text,
            "buttons": [list(row) for row in (buttons or [])],
        }
        if self.dry_run:
            self.outbox.append(payload)
            return {"sent": True, "dry_run": True, "receipt": f"dry-{len(self.outbox)}", **payload}
        if not self.token:
            return {"sent": False, "dry_run": False, "error": "telegram_not_configured", **payload}
        body: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": text,
            "disable_web_page_preview": True,
        }
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [list(row) for row in buttons]}
        try:
            status, data = await self._request("POST", "sendMessage", json=body)
        except httpx.HTTPError as exc:
            return {"sent": False, "dry_run": False, "error": str(exc), **payload}
        result = data.get("result") if isinstance(data, dict) else {}
        return {
            "sent": status == 200 and bool(data.get("ok", status == 200)),
            "dry_run": False,
            "status": status,
            "receipt": str((result or {}).get("message_id", "")),
            "error": None if status == 200 else str(data.get("description", f"http_{status}"))[:200],
            **payload,
        }

    async def edit_message_reply_markup(
        self, chat_id: str, message_id: int | str, buttons: Sequence[Sequence[Mapping[str, str]]] | None = None
    ) -> dict[str, Any]:
        if self.dry_run:
            self.outbox.append({"edit_reply_markup": True, "chat_id": str(chat_id), "message_id": message_id})
            return {"ok": True, "dry_run": True}
        if not self.token:
            return {"ok": False, "error": "telegram_not_configured"}
        body = {
            "chat_id": str(chat_id),
            "message_id": int(message_id),
            "reply_markup": {"inline_keyboard": [list(row) for row in (buttons or [])]},
        }
        try:
            status, data = await self._request("POST", "editMessageReplyMarkup", json=body)
        except httpx.HTTPError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": status == 200 and bool(data.get("ok", True))}

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None, *, show_alert: bool = False
    ) -> dict[str, Any]:
        if self.dry_run:
            self.outbox.append({"answer_callback_query": True, "id": callback_query_id, "text": text})
            return {"ok": True, "dry_run": True}
        if not self.token:
            return {"ok": False, "error": "telegram_not_configured"}
        body: dict[str, Any] = {"callback_query_id": callback_query_id, "show_alert": show_alert}
        if text:
            body["text"] = text[:190]
        try:
            status, data = await self._request("POST", "answerCallbackQuery", json=body)
        except httpx.HTTPError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": status == 200 and bool(data.get("ok", True))}

    async def get_updates(self, *, timeout: int = 25, offset: int | None = None) -> list[dict[str, Any]]:
        """Long-poll Telegram ``getUpdates``."""
        if self.dry_run or not self.token:
            return []
        params = {"timeout": int(timeout), "allowed_updates": '["message","callback_query"]'}
        if offset is not None:
            params["offset"] = offset
        elif self._offset is not None:
            params["offset"] = self._offset
        try:
            status, data = await self._request("GET", "getUpdates", params=params)
        except httpx.HTTPError:
            return []
        if status != 200 or not isinstance(data, dict):
            return []
        updates = data.get("result") or []
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                self._offset = update_id + 1
        return list(updates)

    async def get_file(self, file_id: str) -> str | None:
        if self.dry_run or not self.token:
            return None
        status, data = await self._request("GET", "getFile", params={"file_id": file_id})
        if status != 200 or not isinstance(data, dict):
            return None
        return (data.get("result") or {}).get("file_path")

    async def download_file(self, file_path: str) -> bytes:
        client = self._client
        owned = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await client.get(f"{self.api_base}/file/bot{self.token}/{file_path}")
            response.raise_for_status()
            return response.content
        finally:
            if owned:
                await client.aclose()

    async def download_voice(self, file_id: str, destination: str | Path | None = None) -> dict[str, Any]:
        """Download a Telegram voice note via getFile into a local file."""
        if self.dry_run:
            self.outbox.append({"download_voice": True, "file_id": file_id})
            return {"ok": True, "dry_run": True, "file_id": file_id}
        file_path = await self.get_file(file_id)
        if not file_path:
            return {"ok": False, "error": "get_file_failed", "file_id": file_id}
        content = await self.download_file(file_path)
        target = Path(destination) if destination else Path(f"/tmp/forgecorp-telegram-{file_id[:24]}.ogg")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return {"ok": True, "file_id": file_id, "file_path": file_path, "local_path": str(target), "bytes": len(content)}

    async def send_approval_card(self, card: dict[str, Any], chat_id: str = "owner") -> dict[str, Any]:
        text, buttons = format_approval_card(card)
        return await self.send_message(chat_id, text, buttons)

    async def _call(self, callback: Callback | None, *args: Any) -> Any:
        if callback is None:
            return None
        result = callback(*args)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def handle_update(self, update: Mapping[str, Any]) -> dict[str, Any]:
        """Handle a Telegram update (message command, voice note, or callback)."""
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
        if not self.is_authorized(chat_id):
            return {"ok": False, "response": "Unauthorized chat."}
        voice = message.get("voice") or message.get("audio")
        if isinstance(voice, Mapping) and voice.get("file_id"):
            file_id = str(voice["file_id"])
            result: Any
            if self.on_voice is not None:
                result = await self._call(self.on_voice, file_id, chat_id, update)
            else:
                result = await self.download_voice(file_id)
            return {"ok": True, "voice": True, "file_id": file_id, "result": result,
                    "response": "Voice note received."}
        text = str(message.get("text", "")).strip()
        if not text:
            return {"ok": False, "response": "Empty message."}
        command, _, argument = text.partition(" ")
        command = command.split("@")[0].lower()
        argument = argument.strip()

        if command in {"/start", "/help"}:
            return {"ok": True, "response": "Commands: /status, /tasks, /approve <card_id>, /reject <card_id>. Voice notes are accepted."}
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

    async def process_update(self, update: Mapping[str, Any]) -> dict[str, Any]:
        """Handle one update and send replies / callback answers through the API."""
        result = await self.handle_update(update)
        callback_query = update.get("callback_query")
        message = update.get("message") or {}
        chat_id = str(
            ((callback_query or {}).get("message") or {}).get("chat", {}).get("id")
            if callback_query is not None
            else (message.get("chat") or {}).get("id", "")
        )
        if callback_query is not None and callback_query.get("id"):
            await self.answer_callback_query(str(callback_query["id"]), result.get("response", ""))
        if chat_id and result.get("response"):
            await self.send_message(chat_id, str(result["response"]))
        return result

    async def run_polling(self, *, poll_timeout: int = 25, once: bool = False) -> int:
        """Long-poll Telegram updates forever (or for one batch when ``once``)."""
        handled = 0
        while True:
            updates = await self.get_updates(timeout=poll_timeout)
            for update in updates:
                await self.process_update(update)
                handled += 1
            if once:
                return handled
            if not updates:
                await asyncio.sleep(0.1)
            elif handled == 0:
                await asyncio.sleep(0.05)


def make_bot(db: Database, *, dry_run: bool = False, notifier: NtfyNotifier | None = None) -> TelegramBot:
    """Wire a TelegramBot to the local database approval flow."""
    from forgecorp.interfaces.meeting_compiler import approve_meeting, reject_meeting

    notifier = notifier or NtfyNotifier()

    async def on_approve(card_id: str, approver: str) -> dict[str, Any]:
        result = approve_meeting(db, card_id, approver=approver)
        await notifier.send(
            "Sprint approved",
            f"{card_id}: {len(result.get('created_tasks', []))} tasks",
            tags=["white_check_mark"],
        )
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
