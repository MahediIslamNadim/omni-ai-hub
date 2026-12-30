"""Pytest suite for OmniAI Hub v2.7.0 — Real-Time Inbound Reply-Loop Closure Hooks."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, appointment_reminders, inbound_hooks, post_visit_care
from app.database import Database


def test_version_is_at_least_2_7_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 7, 0)


def test_classify_appointment_reply_handles_bengali_confirm_and_cancel_precedence() -> None:
    assert inbound_hooks.classify_appointment_reply("হ্যাঁ ভাই, আগামীকাল আসবো") == "confirm"
    assert inbound_hooks.classify_appointment_reply("জি কনফার্ম") == "confirm"
    assert inbound_hooks.classify_appointment_reply("Yes, coming") == "confirm"
    # Negation / cancel must take precedence even if "আসবো" / "আসতে" appears
    assert inbound_hooks.classify_appointment_reply("আগামীকাল আসতে পারবো না, পরে আসবো") == "reschedule_or_cancel"
    assert inbound_hooks.classify_appointment_reply("বাতিল করুন") == "reschedule_or_cancel"
    assert inbound_hooks.classify_appointment_reply("না") == "reschedule_or_cancel"
    assert inbound_hooks.classify_appointment_reply("খরচ কত পড়বে?") == "none"


def test_customer_confirmation_reply_auto_confirms_reminded_appointment(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "hook_confirm.db"))
    db.update_settings(
        {
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
        }
    )
    c = db.upsert_contact("whatsapp", "8801711444555", "রফিক")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="রফিক",
        phone="01711444555",
        address="মিঠামইন",
        product="ডিভাইস খতনা",
        notes="তারিখ: 2026-12-31",
    )
    assert lead["status"] == "new"

    now = datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)
    appointment_reminders.ensure_tables(db)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO appointment_reminder_log (lead_id, contact_id, visit_date, reminder_kind, status, error_detail, sent_at)
            VALUES (?, ?, '2026-12-31', 'same_day', 'sent', '', ?)
            """,
            (lead["id"], c["id"], now.isoformat(timespec="seconds")),
        )

    settings = db.get_all_settings(masked=False)
    with patch("app.inbound_hooks.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        res = asyncio.run(
            inbound_hooks.process_inbound_lifecycle_hooks(
                db,
                contact=c,
                platform="whatsapp",
                message_text="হ্যাঁ, ইনশাআল্লাহ সকাল ১০টায় আসবো",
                settings=settings,
                now_utc=now,
            )
        )
        assert res["appointment_action"] == "confirmed"
        assert res["appointment_lead_id"] == lead["id"]
        assert mock_tg.await_count == 1
        assert "APPOINTMENT CONFIRMED" in mock_tg.await_args.kwargs["text"]

    # Verify lead status updated in DB
    refreshed = [r for r in db.list_leads(limit=10) if r["id"] == lead["id"]][0]
    assert refreshed["status"] == "confirmed"


def test_customer_cancel_reply_tags_lead_and_alerts_admin(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "hook_cancel.db"))
    db.update_settings({"telegram_bot_token": "123:tok", "telegram_chat_id": "999"})
    c = db.upsert_contact("messenger", "psid_cancel_1", "সালমান")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="messenger",
        lead_type="appointment",
        customer_name="সালমান",
        phone="01811222333",
        address="",
        product="অ্যাপয়েন্টমেন্ট",
        notes="Visit 2026-12-31",
    )

    now = datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc)
    appointment_reminders.ensure_tables(db)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO appointment_reminder_log (lead_id, contact_id, visit_date, reminder_kind, status, error_detail, sent_at)
            VALUES (?, ?, '2026-12-31', 'same_day', 'sent', '', ?)
            """,
            (lead["id"], c["id"], now.isoformat(timespec="seconds")),
        )

    settings = db.get_all_settings(masked=False)
    with patch("app.inbound_hooks.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        res = asyncio.run(
            inbound_hooks.process_inbound_lifecycle_hooks(
                db,
                contact=c,
                platform="messenger",
                message_text="ভাই আজ আসতে পারবো না, পরশু আসবো",
                settings=settings,
                now_utc=now,
            )
        )
        assert res["appointment_action"] == "reschedule_or_cancel"
        assert mock_tg.await_count == 1
        assert "APPOINTMENT RESCHEDULE/CANCEL" in mock_tg.await_args.kwargs["text"]

    refreshed = [r for r in db.list_leads(limit=10) if r["id"] == lead["id"]][0]
    assert "[Customer requested reschedule/cancel]" in refreshed["notes"]


def test_post_visit_reply_auto_captures_feedback_once(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "hook_fb.db"))
    db.update_settings({"telegram_bot_token": "123:tok", "telegram_chat_id": "999"})
    c = db.upsert_contact("whatsapp", "8801911555666", "মাসুদ")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="মাসুদ",
        phone="01911555666",
        address="",
        product="ডিভাইস খতনা",
        notes="",
    )
    db.update_lead(lead["id"], status="completed")

    now = datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc)
    post_visit_care.ensure_tables(db)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO post_visit_care_log (lead_id, contact_id, lead_type, status, error_detail, sent_at)
            VALUES (?, ?, 'appointment', 'sent', '', ?)
            """,
            (lead["id"], c["id"], now.isoformat(timespec="seconds")),
        )

    settings = db.get_all_settings(masked=False)
    r1 = asyncio.run(
        inbound_hooks.process_inbound_lifecycle_hooks(
            db,
            contact=c,
            platform="whatsapp",
            message_text="আলহামদুলিল্লাহ অনেক ভালো সেবা, ৫/৫",
            settings=settings,
            now_utc=now,
        )
    )
    assert r1["feedback_captured"] is True
    assert r1["feedback"]["rating"] == 5
    assert r1["feedback"]["sentiment"] == "positive"

    # Second reply for the same completed lead does NOT duplicate feedback
    r2 = asyncio.run(
        inbound_hooks.process_inbound_lifecycle_hooks(
            db,
            contact=c,
            platform="whatsapp",
            message_text="ধন্যবাদ",
            settings=settings,
            now_utc=now,
        )
    )
    assert r2["feedback_captured"] is False
