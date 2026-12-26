"""Tests for Telegram commands/approvals and ntfy alerts (offline dry-run)."""

from __future__ import annotations

from pathlib import Path

from forgecorp.core.db import Database
from forgecorp.interfaces.meeting_compiler import submit_meeting
from forgecorp.interfaces.telegram_bot import (
    NtfyNotifier,
    TelegramBot,
    format_approval_card,
    make_bot,
)

TRANSCRIPT = "Human: Backend build the export endpoint. QA test the export."


async def test_dry_run_bot_authorization_and_commands(tmp_path: Path) -> None:
    db = Database(tmp_path / "bot.db")
    card = submit_meeting(db, TRANSCRIPT, plan_id="sprint-bot")
    bot = make_bot(db, dry_run=True, notifier=NtfyNotifier(dry_run=True))
    bot.allowed_chat_ids = ["42"]

    unauthorized = await bot.send_message("99", "should not send")
    assert unauthorized["sent"] is False
    assert bot.outbox == []

    sent = await bot.send_message("42", "hello")
    assert sent["sent"] is True and sent["dry_run"] is True
    assert bot.outbox[-1]["text"] == "hello"

    help_result = await bot.handle_update({"message": {"chat": {"id": 42}, "text": "/help"}})
    assert help_result["ok"] and "/approve" in help_result["response"]
    blocked = await bot.handle_update({"message": {"chat": {"id": 99}, "text": "/status"}})
    assert blocked["ok"] is False and "Unauthorized" in blocked["response"]

    status = await bot.handle_update({"message": {"chat": {"id": 42}, "text": "/status"}})
    assert status["ok"] and "Tasks: 0" in status["response"]

    tasks_before = await bot.handle_update({"message": {"chat": {"id": 42}, "text": "/tasks"}})
    assert tasks_before["ok"] and "No tasks" in tasks_before["response"]

    text, buttons = format_approval_card(card)
    assert "Approve & Launch" in text
    assert "backend" in text and "qa" in text
    assert buttons[0][0]["callback_data"] == f"approve:{card['card_id']}"

    card_message = await bot.send_approval_card(card, "42")
    assert card_message["sent"] is True
    assert card_message["buttons"][0][0]["callback_data"] == f"approve:{card['card_id']}"

    # 1-tap inline button approval materializes tasks and triggers ntfy.
    approved = await bot.handle_update({
        "callback_query": {
            "data": f"approve:{card['card_id']}",
            "message": {"chat": {"id": 42}},
        }
    })
    assert approved["ok"] is True and approved["action"] == "approve"
    assert approved["result"]["created_tasks"]
    assert "Approved and launched" in approved["response"]
    assert db.get_approval_card(card["card_id"])["status"] == "approved"
    assert len(db.list_tasks()) == 2

    tasks_after = await bot.handle_update({"message": {"chat": {"id": 42}, "text": "/tasks"}})
    assert "build" in tasks_after["response"].lower() or "export" in tasks_after["response"]

    unauthorized_callback = await bot.handle_update({
        "callback_query": {"data": f"approve:{card['card_id']}", "message": {"chat": {"id": 99}}}
    })
    assert unauthorized_callback["ok"] is False


async def test_command_reject_and_ntfy_dry_run(tmp_path: Path) -> None:
    db = Database(tmp_path / "bot.db")
    card = submit_meeting(db, TRANSCRIPT, plan_id="sprint-reject-bot")
    notifier = NtfyNotifier(dry_run=True)
    bot = make_bot(db, dry_run=True, notifier=notifier)

    rejected = await bot.handle_update({"message": {"chat": {"id": 1}, "text": f"/reject {card['card_id']}"}})
    assert rejected["ok"] and rejected["action"] == "reject"
    assert db.get_approval_card(card["card_id"])["status"] == "rejected"
    assert db.list_tasks() == []

    alert = await notifier.send("Needs human", "Task T-1 is blocked", priority="high", tags=["warning"])
    assert alert["sent"] is True and alert["dry_run"] is True
    assert notifier.outbox[-1]["title"] == "Needs human"
    assert notifier.outbox[-1]["priority"] == "high"

    unknown = await bot.handle_update({"message": {"chat": {"id": 1}, "text": "/nope"}})
    assert unknown["ok"] is False


async def test_real_transport_not_used_in_dry_run() -> None:
    bot = TelegramBot(token="", dry_run=True)
    receipt = await bot.send_message("owner", "hello", [[{"text": "Go", "callback_data": "approve:x"}]])
    assert receipt["dry_run"] is True
    assert receipt["buttons"][0][0]["text"] == "Go"
