"""Pytest suite for OmniAI Hub v2.6.0 — Post-Visit Care Check-In & Patient Feedback Collector."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, post_visit_care
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_6_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 6, 0)


def test_parse_feedback_signal_handles_bengali_and_english_ratings() -> None:
    pos = post_visit_care.parse_feedback_signal("আলহামদুলিল্লাহ বাচ্চা এখন ভালো আছে, ৫/৫")
    assert pos["rating"] == 5
    assert pos["sentiment"] == "positive"

    neg = post_visit_care.parse_feedback_signal("একটু ব্যথা ও অস্বস্তি হচ্ছে, ২ স্টার")
    assert neg["rating"] == 2
    assert neg["sentiment"] == "negative"

    neutral = post_visit_care.parse_feedback_signal("ঠিক আছে")
    assert neutral["rating"] is None
    assert neutral["sentiment"] == "neutral"


def test_post_visit_care_sends_once_after_delay_and_respects_guards(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "post_visit.db"))
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "clinic_maps_url": "https://maps.google.com/?q=Katkhal+Mithamain+Kishoreganj",
            "post_visit_delay_hours": "24",
        }
    )

    now = datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc)  # 12:00 PM Asia/Dhaka
    old_26h = (now - timedelta(hours=26)).isoformat(timespec="seconds")
    recent_2h = (now - timedelta(hours=2)).isoformat(timespec="seconds")

    # 1. Completed 26h ago -> eligible
    c1 = db.upsert_contact("whatsapp", "8801711333444", "জামাল")
    l1, _ = db.upsert_captured_lead(
        contact_id=c1["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="জামাল",
        phone="01711333444",
        address="মিঠামইন",
        product="ডিভাইস খতনা",
        notes="",
    )
    db.update_lead(l1["id"], status="completed")

    # 2. Completed only 2h ago -> too early
    c2 = db.upsert_contact("whatsapp", "8801711333555", "কামাল")
    l2, _ = db.upsert_captured_lead(
        contact_id=c2["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="কামাল",
        phone="01711333555",
        address="",
        product="ডিভাইস খতনা",
        notes="",
    )
    db.update_lead(l2["id"], status="completed")

    # 3. Completed 26h ago but AI paused -> skipped
    c3 = db.upsert_contact("messenger", "psid_paused", "Paused")
    db.set_contact_ai_paused(c3["id"], True)
    l3, _ = db.upsert_captured_lead(
        contact_id=c3["id"],
        platform="messenger",
        lead_type="order",
        customer_name="Paused",
        phone="",
        address="",
        product="প্যাকেজ",
        notes="",
    )
    db.update_lead(l3["id"], status="completed")

    with db.connect() as conn:
        conn.execute("UPDATE leads SET updated_at = ? WHERE id IN (?, ?)", (old_26h, l1["id"], l3["id"]))
        conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?", (recent_2h, l2["id"]))

    with patch("app.post_visit_care.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_care_1"])) as mock_wa:
        r1 = asyncio.run(post_visit_care.process_post_visit_care(db, now_utc=now))
        assert r1["sent"] == 1
        assert r1["skipped"] == 1
        assert mock_wa.await_count == 1
        assert "Google Maps" in mock_wa.await_args.kwargs["text"]

        # Running again is strictly idempotent
        r2 = asyncio.run(post_visit_care.process_post_visit_care(db, now_utc=now))
        assert r2["sent"] == 0
        assert mock_wa.await_count == 1


def test_negative_feedback_records_and_alerts_telegram(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "post_visit_fb.db"))
    db.update_settings({"telegram_bot_token": "123:tok", "telegram_chat_id": "999"})
    c = db.upsert_contact("whatsapp", "8801811222333", "সোহেল")

    with patch("app.post_visit_care.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        fb = asyncio.run(
            post_visit_care.record_customer_feedback(
                db,
                contact_id=c["id"],
                message_text="একটু ব্যথা ও সমস্যা হচ্ছে, ২/৫",
            )
        )
        assert fb["rating"] == 2
        assert fb["sentiment"] == "negative"
        assert fb["alert_sent"] is True
        assert mock_tg.await_count == 1
        assert "POST-VISIT NEGATIVE FEEDBACK" in mock_tg.await_args.kwargs["text"]


def test_run_cycle_includes_post_visit_care(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "post_visit_cycle.db"))
    db.update_settings({"ai_master_enabled": "true"})
    report = asyncio.run(
        run_cycle(
            db,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=False,
            do_post_visit_care=True,
            do_digest=False,
            do_ops_watchdog=False,
            ignore_quiet_hours=True,
        )
    )
    assert "post_visit_care" in report
    assert report["post_visit_care"]["sent"] == 0
