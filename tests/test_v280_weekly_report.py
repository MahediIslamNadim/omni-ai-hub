"""Pytest suite for OmniAI Hub v2.8.0 — Weekly Executive Growth, Conversion & Satisfaction Report."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, post_visit_care, weekly_report
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_8_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 8, 0)


def test_collect_weekly_metrics_computes_wow_growth_conversion_and_rating(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "weekly_metrics.db"))
    now = datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)  # Friday 21:00 Asia/Dhaka
    curr_ts = (now - timedelta(days=1)).isoformat(timespec="seconds")
    prev_ts = (now - timedelta(days=10)).isoformat(timespec="seconds")

    c1 = db.upsert_contact("whatsapp", "8801711000001", "আরিফ")
    c2 = db.upsert_contact("messenger", "psid_w2", "নাজমুল")

    # 2 inbound messages this week + 1 AI reply + 1 Admin reply
    m1 = db.record_message(contact_id=c1["id"], platform="whatsapp", direction="inbound", sender_type="customer", content="হ্যালো")
    m2 = db.record_message(contact_id=c2["id"], platform="messenger", direction="inbound", sender_type="customer", content="দাম কত?")
    m3 = db.record_message(contact_id=c1["id"], platform="whatsapp", direction="outbound", sender_type="ai", content="ওয়ালাইকুম আসসালাম")
    m4 = db.record_message(contact_id=c2["id"], platform="messenger", direction="outbound", sender_type="human", content="জি বলুন")
    # 1 inbound message last week (for +100% WoW growth)
    m_prev = db.record_message(contact_id=c1["id"], platform="whatsapp", direction="inbound", sender_type="customer", content="আগের সপ্তাহে")

    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id IN (?, ?, ?, ?)", (curr_ts, m1["id"], m2["id"], m3["id"], m4["id"]))
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (prev_ts, m_prev["id"]))

    # 2 leads this week (1 confirmed, 1 completed -> 100% conversion)
    l1, _ = db.upsert_captured_lead(
        contact_id=c1["id"], platform="whatsapp", lead_type="appointment",
        customer_name="আরিফ", phone="01711000001", address="", product="খতনা", notes="",
    )
    db.update_lead(l1["id"], status="confirmed")
    l2, _ = db.upsert_captured_lead(
        contact_id=c2["id"], platform="messenger", lead_type="appointment",
        customer_name="নাজমুল", phone="01811000002", address="", product="খতনা", notes="",
    )
    db.update_lead(l2["id"], status="completed")
    with db.connect() as conn:
        conn.execute("UPDATE leads SET created_at = ? WHERE id IN (?, ?)", (curr_ts, l1["id"], l2["id"]))

    # 1 positive 5-star feedback this week
    asyncio.run(
        post_visit_care.record_customer_feedback(
            db, contact_id=c2["id"], message_text="অনেক ভালো সেবা, ৫/৫", lead_id=l2["id"], now_utc=now - timedelta(hours=5)
        )
    )

    metrics = weekly_report.collect_weekly_metrics(db, now_utc=now)
    assert metrics.inbound_total == 2
    assert metrics.prev_inbound_total == 1
    assert metrics.inbound_delta_pct == 100.0
    assert metrics.unique_contacts == 2
    assert metrics.ai_automation_pct == 50.0
    assert metrics.leads_captured == 2
    assert metrics.conversion_rate_pct == 100.0
    assert metrics.avg_rating == 5.0
    assert metrics.positive_feedback == 1

    rendered = weekly_report.format_weekly_report_bn(metrics, "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার")
    assert "WEEKLY GROWTH REPORT" in rendered
    assert "↑100.0%" in rendered
    assert "5.00/5" in rendered


def test_weekly_report_respects_schedule_and_iso_week_idempotency(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "weekly_sched.db"))
    db.update_settings(
        {
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "weekly_report_weekday": "4",  # Friday
            "weekly_report_hour": "21",
        }
    )

    # Thursday 21:00 Asia/Dhaka (2026-12-31 15:00 UTC) -> NOT due
    thursday_utc = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
    # Friday 21:00 Asia/Dhaka (2027-01-01 15:00 UTC) -> DUE
    friday_utc = datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)

    with patch("app.weekly_report.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        r_thu = asyncio.run(weekly_report.send_weekly_report_if_due(db, now_utc=thursday_utc))
        assert r_thu["sent"] is False
        assert r_thu["reason"] == "not_due_yet"
        assert mock_tg.await_count == 0

        r_fri1 = asyncio.run(weekly_report.send_weekly_report_if_due(db, now_utc=friday_utc))
        assert r_fri1["sent"] is True
        assert mock_tg.await_count == 1

        # Running again same Friday evening is strictly idempotent
        r_fri2 = asyncio.run(weekly_report.send_weekly_report_if_due(db, now_utc=friday_utc + timedelta(minutes=10)))
        assert r_fri2["sent"] is False
        assert r_fri2["reason"] == "already_sent_this_week"
        assert mock_tg.await_count == 1


def test_run_cycle_includes_weekly_report(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "weekly_cycle.db"))
    report = asyncio.run(
        run_cycle(
            db,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=False,
            do_post_visit_care=False,
            do_digest=False,
            do_weekly_report=True,
            do_ops_watchdog=False,
        )
    )
    assert "weekly_report" in report
    assert report["weekly_report"]["sent"] is False
