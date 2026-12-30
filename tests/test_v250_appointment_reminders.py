"""Pytest suite for OmniAI Hub v2.5.0 — Smart Appointment Pre-Visit Reminder & No-Show Prevention."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from app import __version__, appointment_reminders
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_5_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 5, 0)


def test_parse_visit_date_supports_bengali_banglish_and_explicit_dates() -> None:
    dhaka = ZoneInfo("Asia/Dhaka")
    # 2026-12-30 is Wednesday (weekday=2)
    ref = datetime(2026, 12, 30, 14, 0, tzinfo=dhaka)

    assert appointment_reminders.parse_visit_date("আগামীকাল সকাল ১০টায় আসবো", ref) == date(2026, 12, 31)
    assert appointment_reminders.parse_visit_date("পরশু সিরিয়াল দিন", ref) == date(2027, 1, 1)
    assert appointment_reminders.parse_visit_date("আজকে বিকেলে", ref) == date(2026, 12, 30)
    assert appointment_reminders.parse_visit_date("৩১/১২/২০২৬ তারিখে", ref) == date(2026, 12, 31)
    assert appointment_reminders.parse_visit_date("Preferred: 2027-01-05", ref) == date(2027, 1, 5)
    assert appointment_reminders.parse_visit_date("শুক্রবার আসবো", ref) == date(2027, 1, 1)


def test_same_day_reminder_dispatches_once_and_sends_morning_telegram_roster(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "appt_same_day.db"))
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "appointment_reminder_hour": "9",
        }
    )

    c = db.upsert_contact("whatsapp", "8801711223344", "রহিম উদ্দিন")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="রহিম উদ্দিন",
        phone="01711223344",
        address="মিঠামইন",
        product="ডিভাইস কসমেটিক খতনা",
        notes="তারিখ: 2026-12-31 সকাল ১০টা",
    )
    db.update_lead(lead["id"], status="confirmed")

    # 2026-12-31 10:00 Asia/Dhaka == 04:00 UTC
    now_utc = datetime(2026, 12, 31, 4, 0, tzinfo=timezone.utc)

    with (
        patch("app.appointment_reminders.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_rem_1"])) as mock_wa,
        patch("app.appointment_reminders.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg,
    ):
        r1 = asyncio.run(appointment_reminders.process_appointment_reminders(db, now_utc=now_utc))
        assert r1["sent"] == 1
        assert r1["todays_count"] == 1
        assert r1["roster_sent"] is True
        assert mock_wa.await_count == 1
        assert "কাটখাল, মিঠামইন, কিশোরগঞ্জ" in mock_wa.await_args.kwargs["text"]
        assert mock_tg.await_count == 1
        assert "TODAY'S APPOINTMENTS" in mock_tg.await_args.kwargs["text"]

        # Running again 10 minutes later is strictly idempotent (0 duplicate reminders, 0 duplicate roster)
        r2 = asyncio.run(appointment_reminders.process_appointment_reminders(db, now_utc=now_utc))
        assert r2["sent"] == 0
        assert r2["roster_sent"] is False
        assert mock_wa.await_count == 1
        assert mock_tg.await_count == 1


def test_day_before_reminder_skips_paused_and_cancelled_and_respects_quiet_hours(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "appt_guards.db"))
    db.update_settings({"ai_master_enabled": "true"})

    # Active lead for tomorrow
    c1 = db.upsert_contact("messenger", "psid_101", "করিম")
    db.upsert_captured_lead(
        contact_id=c1["id"],
        platform="messenger",
        lead_type="appointment",
        customer_name="করিম",
        phone="01811000111",
        address="",
        product="অ্যাপয়েন্টমেন্ট",
        notes="Visit 2027-01-01",
    )

    # Human-Takeover paused contact
    c2 = db.upsert_contact("whatsapp", "8801911000222", "PausedUser")
    db.set_contact_ai_paused(c2["id"], True)
    db.upsert_captured_lead(
        contact_id=c2["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="PausedUser",
        phone="01911000222",
        address="",
        product="অ্যাপয়েন্টমেন্ট",
        notes="Visit 2027-01-01",
    )

    # Cancelled appointment
    c3 = db.upsert_contact("whatsapp", "8801911000333", "CancelledUser")
    cancelled_lead, _ = db.upsert_captured_lead(
        contact_id=c3["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="CancelledUser",
        phone="01911000333",
        address="",
        product="অ্যাপয়েন্টমেন্ট",
        notes="Visit 2027-01-01",
    )
    db.update_lead(cancelled_lead["id"], status="cancelled")

    # 1. Quiet hours: 23:00 Asia/Dhaka on 2026-12-31 == 17:00 UTC
    quiet_utc = datetime(2026, 12, 31, 17, 0, tzinfo=timezone.utc)
    with patch("app.appointment_reminders.meta_client.send_messenger_text", new=AsyncMock(return_value=["m1"])) as mock_msg:
        rq = asyncio.run(appointment_reminders.process_appointment_reminders(db, now_utc=quiet_utc))
        assert rq["sent"] == 0
        assert mock_msg.await_count == 0

    # 2. Evening 18:00 Asia/Dhaka on 2026-12-31 == 12:00 UTC -> sends day_before reminder ONLY to c1
    evening_utc = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    with patch("app.appointment_reminders.meta_client.send_messenger_text", new=AsyncMock(return_value=["m2"])) as mock_msg:
        re_res = asyncio.run(appointment_reminders.process_appointment_reminders(db, now_utc=evening_utc))
        assert re_res["sent"] == 1
        assert mock_msg.await_count == 1
        assert "আগামীকাল" in mock_msg.await_args.kwargs["text"]


def test_run_cycle_includes_appointment_reminders(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "appt_cycle.db"))
    db.update_settings({"ai_master_enabled": "true"})
    report = asyncio.run(
        run_cycle(
            db,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=True,
            do_digest=False,
            do_ops_watchdog=False,
            ignore_quiet_hours=True,
        )
    )
    assert "appointment_reminders" in report
    assert report["appointment_reminders"]["sent"] == 0
