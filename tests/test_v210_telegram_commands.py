"""Pytest suite for OmniAI Hub v2.10.0 — Two-Way Telegram Remote Admin Command Center."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, telegram_commands
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_10_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 10, 0)


def test_unauthorized_chat_id_is_strictly_ignored(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "tg_unauth.db"))
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "telegram_bot_token": "123:secret",
            "telegram_chat_id": "999000",
        }
    )

    fake_updates = [
        {"update_id": 50, "message": {"chat": {"id": 111222}, "text": "/ai_off"}},
    ]

    with (
        patch("app.telegram_commands.fetch_telegram_updates", new=AsyncMock(return_value=fake_updates)),
        patch("app.telegram_commands.telegram_client.send_telegram_alert", new=AsyncMock()) as mock_send,
    ):
        res = asyncio.run(telegram_commands.process_telegram_commands(db))

    assert res["executed"] == 0
    assert res["unauthorized"] == 1
    assert res["last_update_id"] == 50
    assert mock_send.await_count == 0
    assert db.get_all_settings(masked=False)["ai_master_enabled"] == "true"


def test_authorized_remote_control_commands_and_offset_persistence(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "tg_auth.db"))
    db.update_settings(
        {
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "ai_master_enabled": "true",
            "telegram_bot_token": "123:secret",
            "telegram_chat_id": "999000",
        }
    )
    c = db.upsert_contact("whatsapp", "8801711888999", "করিম")
    db.set_contact_ai_paused(c["id"], True)
    db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="করিম",
        phone="01711888999",
        product="ডিভাইস খতনা",
        address="মিঠামইন",
        notes="আগামীকাল সকালে",
    )

    fake_updates = [
        {"update_id": 101, "message": {"chat": {"id": 999000}, "text": "/status@myclinicbot"}},
        {"update_id": 102, "message": {"chat": {"id": 999000}, "text": "/paused"}},
        {"update_id": 103, "message": {"chat": {"id": 999000}, "text": "/leads"}},
        {"update_id": 104, "message": {"chat": {"id": 999000}, "text": f"/resume {c['id']}"}},
        {"update_id": 105, "message": {"chat": {"id": 999000}, "text": "/ai_off"}},
    ]

    with (
        patch("app.telegram_commands.fetch_telegram_updates", new=AsyncMock(return_value=fake_updates)) as mock_fetch,
        patch("app.telegram_commands.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_send,
    ):
        r1 = asyncio.run(telegram_commands.process_telegram_commands(db))
        assert r1["executed"] == 5
        assert r1["unauthorized"] == 0
        assert r1["last_update_id"] == 105
        assert r1["actions"] == ["status", "paused", "leads", "resume", "ai_off"]
        assert mock_send.await_count == 5
        assert db.get_contact(c["id"])["ai_paused"] == 0
        assert db.get_all_settings(masked=False)["ai_master_enabled"] == "false"

        # Next poll must request offset=106 so already-processed commands never replay
        mock_fetch.return_value = []
        r2 = asyncio.run(telegram_commands.process_telegram_commands(db))
        assert mock_fetch.await_args.kwargs["offset"] == 106
        assert r2["executed"] == 0


def test_pause_and_ai_on_commands(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "tg_toggle.db"))
    db.update_settings({"ai_master_enabled": "false"})
    c = db.upsert_contact("messenger", "psid_55", "রহিম")
    assert db.get_contact(c["id"])["ai_paused"] == 0

    act1, txt1 = asyncio.run(telegram_commands.handle_admin_command(db, f"/pause {c['id']}"))
    assert act1 == "pause"
    assert "পজ" in txt1
    assert db.get_contact(c["id"])["ai_paused"] == 1

    act2, txt2 = asyncio.run(telegram_commands.handle_admin_command(db, "/ai_on"))
    assert act2 == "ai_on"
    assert "চালু" in txt2
    assert db.get_all_settings(masked=False)["ai_master_enabled"] == "true"


def test_run_cycle_includes_telegram_commands(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "tg_cycle.db"))
    report = asyncio.run(
        run_cycle(
            db,
            do_telegram_commands=True,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=False,
            do_post_visit_care=False,
            do_sla_monitor=False,
            do_digest=False,
            do_weekly_report=False,
            do_ops_watchdog=False,
        )
    )
    assert "telegram_commands" in report
    assert report["telegram_commands"]["enabled"] is True
    assert report["telegram_commands"]["configured"] is False
