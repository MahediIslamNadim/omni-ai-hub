"""Pytest suite for OmniAI Hub v2.12.0 — Automated Knowledge-Gap & Unanswered-Question Detector."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, knowledge_gaps
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_at_least_2_12_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 12, 0)


def test_knowledge_gap_clustering_incremental_scan_and_cooldown(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "kg_scan.db"))
    db.update_settings(
        {
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "knowledge_gap_min_occurrences": "2",
            "knowledge_gap_alert_cooldown_hours": "24",
        }
    )

    now = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    c1 = db.upsert_contact("whatsapp", "8801711000111", "নাসিম")
    c2 = db.upsert_contact("messenger", "psid_nasim2", "ফাহিম")

    # Two customers ask the same missing-KB question -> AI responds with uncertainty
    db.record_message(contact_id=c1["id"], platform="whatsapp", direction="inbound", sender_type="customer", content="আপনাদের ক্লিনিকে গাড়ি পার্কিং সুবিধা আছে কি?")
    db.record_message(contact_id=c1["id"], platform="whatsapp", direction="outbound", sender_type="ai", content="দুঃখিত, এই বিষয়ে আমার সঠিক তথ্য জানা নেই।", status="sent")

    db.record_message(contact_id=c2["id"], platform="messenger", direction="inbound", sender_type="customer", content="ভাই ক্লিনিকে গাড়ি পার্কিং সুবিধা আছে?")
    db.record_message(contact_id=c2["id"], platform="messenger", direction="outbound", sender_type="ai", content="আমি নিশ্চিত নই, অনুগ্রহ করে সরাসরি কল করুন।", status="sent")

    # Trivial greeting should be ignored even if reply has fallback words
    db.record_message(contact_id=c2["id"], platform="messenger", direction="inbound", sender_type="customer", content="ধন্যবাদ")
    db.record_message(contact_id=c2["id"], platform="messenger", direction="outbound", sender_type="ai", content="জানা নেই", status="sent")

    with patch("app.knowledge_gaps.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        r1 = asyncio.run(knowledge_gaps.scan_and_alert_knowledge_gaps(db, now_utc=now))
        assert r1["gaps_recorded"] == 2
        assert r1["open_recurring_gaps"] == 1
        assert r1["telegram_sent"] is True
        assert mock_tg.await_count == 1
        assert "KNOWLEDGE GAP REPORT" in mock_tg.await_args.kwargs["text"]
        assert "পার্কিং" in mock_tg.await_args.kwargs["text"]

        gaps = knowledge_gaps.list_open_knowledge_gaps(db, min_occurrences=2)
        assert len(gaps) == 1
        assert gaps[0]["occurrences"] == 2

        # Second run 1h later: incremental watermark prevents double-counting, cooldown prevents repeat alert
        r2 = asyncio.run(knowledge_gaps.scan_and_alert_knowledge_gaps(db, now_utc=now + timedelta(hours=1)))
        assert r2["scanned_messages"] == 0
        assert r2["gaps_recorded"] == 0
        assert r2["telegram_sent"] is False
        assert mock_tg.await_count == 1


def test_resolve_knowledge_gap_can_publish_to_kb(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "kg_resolve.db"))
    c = db.upsert_contact("whatsapp", "8801711222333", "সজীব")
    db.record_message(contact_id=c["id"], platform="whatsapp", direction="inbound", sender_type="customer", content="ঈদের দিন কি ক্লিনিক খোলা থাকবে?")
    db.record_message(contact_id=c["id"], platform="whatsapp", direction="outbound", sender_type="ai", content="দুঃখিত, এই বিষয়ে তথ্য নেই।", status="sent")

    asyncio.run(knowledge_gaps.scan_and_alert_knowledge_gaps(db))
    open_gaps = knowledge_gaps.list_open_knowledge_gaps(db, min_occurrences=1)
    assert len(open_gaps) == 1

    res = knowledge_gaps.resolve_knowledge_gap(
        db,
        open_gaps[0]["id"],
        add_to_kb=True,
        title="ঈদের ছুটির সময়সূচী",
        answer="ঈদের দিন ক্লিনিক বন্ধ থাকবে, পরদিন সকাল ৯টা থেকে খোলা।",
    )
    assert res is not None
    assert res["gap"]["status"] == "resolved"
    assert res["kb_entry"] is not None
    assert knowledge_gaps.list_open_knowledge_gaps(db, min_occurrences=1) == []
    kb_items = db.list_kb(only_enabled=True)
    assert any(item["title"] == "ঈদের ছুটির সময়সূচী" for item in kb_items)


def test_run_cycle_includes_knowledge_gaps(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "kg_cycle.db"))
    report = asyncio.run(
        run_cycle(
            db,
            do_telegram_commands=False,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_appointment_reminders=False,
            do_post_visit_care=False,
            do_sla_monitor=False,
            do_knowledge_gaps=True,
            do_digest=False,
            do_weekly_report=False,
            do_ops_watchdog=False,
        )
    )
    assert "knowledge_gaps" in report
    assert report["knowledge_gaps"]["enabled"] is True
    assert report["knowledge_gaps"]["gaps_recorded"] == 0
