"""Pytest suite for OmniAI Hub v2.1.0 — Autonomous Scheduler Daemon & Daily Executive Digest."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, daily_digest, followup_engine
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_2_1_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 1, 0)


def test_collect_and_format_bengali_daily_digest(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "digest.db"))
    c1 = db.upsert_contact("whatsapp", "8801711000111", "Sajjad")
    c2 = db.upsert_contact("messenger", "psid_998877", "Farhan")

    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="in1",
        content="ডিভাইস খতনার খরচ কত?",
    )
    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        external_msg_id="out1",
        content="আসসালামু আলাইকুম, আমাদের কাটখাল সেন্টারে আধুনিক ডিভাইস খতনা করা হয়।",
        status="sent",
        latency_ms=420,
    )
    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id="out2",
        content="ভাইয়া আপনার বাবুর জন্য ৩৫০০ টাকা রাখবো ইনশাআল্লাহ।",
        status="sent",
    )
    db.record_message(
        contact_id=c2["id"],
        platform="messenger",
        direction="inbound",
        sender_type="customer",
        external_msg_id="in2",
        content="ঠিকানা দিন",
    )
    db.record_message(
        contact_id=c2["id"],
        platform="messenger",
        direction="outbound",
        sender_type="ai",
        content="failed msg",
        status="failed",
        error_detail="timeout",
    )
    db.upsert_captured_lead(
        contact_id=c1["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Sajjad",
        phone="01711000111",
        address="কাটখাল, মিঠামইন",
        product="Device Circumcision",
        notes="Friday morning",
    )
    db.add_webhook_log("whatsapp", "guardrail_applied", 200, "location_corrected")
    db.add_webhook_log("whatsapp", "rich_media_enriched", 200, "location_map")
    db.add_webhook_log("whatsapp", "auto_handoff", 200, "urgent medical")
    db.log_llm_usage(
        contact_id=c1["id"],
        platform="whatsapp",
        route_used="text",
        provider_used="fallback",
        model_used="gemini-flash",
        status="fallback",
        tokens_used=100,
        latency_ms=500,
        fallback_reason="429",
    )

    metrics = daily_digest.collect_daily_metrics(db, tz_name="Asia/Dhaka")
    assert metrics.inbound_total == 2
    assert metrics.inbound_whatsapp == 1
    assert metrics.inbound_messenger == 1
    assert metrics.ai_replies == 1
    assert metrics.admin_replies == 1
    assert metrics.failed_deliveries == 1
    assert metrics.avg_ai_latency_ms == 420
    assert metrics.new_leads == 1
    assert metrics.guardrail_saves == 1
    assert metrics.rich_media_sent == 1
    assert metrics.handoffs_triggered == 1
    assert metrics.llm_fallbacks == 1

    text = daily_digest.format_bengali_digest(metrics, business_name="কাটখাল ডিভাইস সেন্টার")
    assert "কাটখাল ডিভাইস সেন্টার" in text
    assert "WhatsApp: 1, Messenger: 1" in text
    assert "Human Handoff: 1টি" in text
    assert "Failed Delivery: 1টি" in text
    assert "Sajjad" in text


def test_digest_hour_gating_and_once_per_day_idempotency(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "digest_gate.db"))
    db.update_settings(
        {
            "business_name": "Katkhal Clinic",
            "daily_digest_enabled": "true",
            "daily_digest_hour": "21",
            "business_timezone": "Asia/Dhaka",
            "telegram_alerts_enabled": "true",
            "telegram_bot_token": "bot_tok",
            "telegram_chat_id": "123456",
        }
    )

    # 2:00 PM Asia/Dhaka (08:00 UTC) -> before 9 PM target hour
    afternoon = datetime(2026, 6, 15, 8, 0, tzinfo=timezone.utc)
    with patch("app.daily_digest.telegram_client.send_telegram_alert", new=AsyncMock(return_value=True)) as mock_tg:
        r1 = asyncio.run(daily_digest.send_daily_digest_if_due(db, now_utc=afternoon))
        assert r1["sent"] is False
        assert r1["reason"] == "before_target_hour"
        assert mock_tg.await_count == 0

        # 9:30 PM Asia/Dhaka (15:30 UTC) -> sends once
        evening = datetime(2026, 6, 15, 15, 30, tzinfo=timezone.utc)
        r2 = asyncio.run(daily_digest.send_daily_digest_if_due(db, now_utc=evening))
        assert r2["sent"] is True
        assert mock_tg.await_count == 1

        # 9:45 PM same day -> skipped (idempotent)
        r3 = asyncio.run(daily_digest.send_daily_digest_if_due(db, now_utc=evening + timedelta(minutes=15)))
        assert r3["sent"] is False
        assert r3["reason"] == "already_sent_today"
        assert mock_tg.await_count == 1

        # Force flag overrides idempotency for manual testing
        r4 = asyncio.run(daily_digest.send_daily_digest_if_due(db, now_utc=evening + timedelta(minutes=20), force=True))
        assert r4["sent"] is True
        assert mock_tg.await_count == 2


def test_run_v2_automations_cycle_end_to_end(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "cycle.db"))
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "followup_enabled": "true",
            "followup_delay_hours": "1",
            "telegram_alerts_enabled": "true",
            "telegram_bot_token": "bot_tok",
            "telegram_chat_id": "123456",
        }
    )
    contact = db.upsert_contact("whatsapp", "8801711998877", "Kamal")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="q1",
        content="শুক্রবার সিরিয়াল বুক করবো, খরচ কত?",
    )
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id="a1",
        content="ভাইয়া আপনার জন্য ৩৫০০ টাকা ফিক্সড।",
    )

    past = datetime.now(timezone.utc) - timedelta(hours=3)
    followup_engine.schedule_followup_if_eligible(
        db,
        contact=contact,
        messages=db.get_contact_messages(contact["id"], limit=20),
        leads=[],
        settings=db.get_all_settings(masked=False),
        now_utc=past,
    )

    with (
        patch("app.followup_engine.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_f1"])),
        patch("app.daily_digest.telegram_client.send_telegram_alert", new=AsyncMock(return_value=True)),
    ):
        report = asyncio.run(
            run_cycle(
                db,
                do_sync_memory=True,
                do_followups=True,
                do_digest=True,
                force_digest=True,
                ignore_quiet_hours=True,
            )
        )

    assert report["followups"]["sent"] == 1
    assert report["daily_digest"]["sent"] is True
