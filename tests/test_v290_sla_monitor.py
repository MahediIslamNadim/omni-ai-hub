"""Pytest suite for OmniAI Hub v2.9.0 — Human-Takeover SLA Watchdog & Stale-Pause Auto-Resume."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, sla_monitor
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_9_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 9, 0)


def test_sla_breach_alerts_once_and_respects_cooldown(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "sla_breach.db"))
    db.update_settings(
        {
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "sla_handoff_wait_minutes": "30",
            "sla_alert_cooldown_minutes": "120",
        }
    )

    now = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    c = db.upsert_contact("whatsapp", "8801711777888", "তারেক")
    db.set_contact_ai_paused(c["id"], True)
    m = db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="ভাই জরুরি কথা বলবো, কেউ রিপ্লাই দিচ্ছেন না কেন?",
    )
    waited_45m = (now - timedelta(minutes=45)).isoformat(timespec="seconds")
    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (waited_45m, m["id"]))

    with patch("app.sla_monitor.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        r1 = asyncio.run(sla_monitor.run_sla_monitor(db, now_utc=now))
        assert r1["sla_breaches"] == 1
        assert r1["alerted"] == 1
        assert r1["telegram_sent"] is True
        assert mock_tg.await_count == 1
        assert "SLA ALERT" in mock_tg.await_args.kwargs["text"]
        assert "তারেক" in mock_tg.await_args.kwargs["text"]

        # 10 minutes later (within 120m cooldown) -> suppressed, no Telegram spam
        r2 = asyncio.run(sla_monitor.run_sla_monitor(db, now_utc=now + timedelta(minutes=10)))
        assert r2["sla_breaches"] == 1
        assert r2["alerted"] == 0
        assert r2["suppressed_by_cooldown"] == 1
        assert r2["telegram_sent"] is False
        assert mock_tg.await_count == 1


def test_stale_resolved_human_takeover_auto_resumes_ai(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "sla_resume.db"))
    db.update_settings({"sla_auto_resume_enabled": "true", "sla_auto_resume_hours": "24"})

    now = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    c1 = db.upsert_contact("messenger", "psid_resolved", "সাকিব")
    db.set_contact_ai_paused(c1["id"], True)
    m_human = db.record_message(
        contact_id=c1["id"],
        platform="messenger",
        direction="outbound",
        sender_type="human",
        content="জি ভাই আপনার বিষয়টি সমাধান করে দিয়েছি।",
        status="sent",
    )

    # Another contact answered only 2 hours ago -> must stay paused
    c2 = db.upsert_contact("whatsapp", "8801811222444", "রাকিব")
    db.set_contact_ai_paused(c2["id"], True)
    m_recent = db.record_message(
        contact_id=c2["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        content="একটু অপেক্ষা করুন দেখছি।",
        status="sent",
    )

    with db.connect() as conn:
        conn.execute(
            "UPDATE messages SET created_at = ? WHERE id = ?",
            ((now - timedelta(hours=30)).isoformat(timespec="seconds"), m_human["id"]),
        )
        conn.execute(
            "UPDATE messages SET created_at = ? WHERE id = ?",
            ((now - timedelta(hours=2)).isoformat(timespec="seconds"), m_recent["id"]),
        )

    res = asyncio.run(sla_monitor.run_sla_monitor(db, now_utc=now))
    assert res["auto_resumed"] == 1
    assert db.get_contact(c1["id"])["ai_paused"] == 0
    assert db.get_contact(c2["id"])["ai_paused"] == 1


def test_run_cycle_includes_sla_monitor(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "sla_cycle.db"))
    report = asyncio.run(
        run_cycle(
            db,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=False,
            do_post_visit_care=False,
            do_sla_monitor=True,
            do_digest=False,
            do_weekly_report=False,
            do_ops_watchdog=False,
        )
    )
    assert "sla_monitor" in report
    assert report["sla_monitor"]["enabled"] is True
    assert report["sla_monitor"]["sla_breaches"] == 0
