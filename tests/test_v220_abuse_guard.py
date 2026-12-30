"""Pytest suite for OmniAI Hub v2.2.0 — Anti-Spam Flood Circuit Breaker & Bot-Loop Guard."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, abuse_guard, llm_client, processor
from app.database import Database


def test_version_is_2_2_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 2, 0)


def test_bot_loop_detection_english_and_bengali() -> None:
    assert abuse_guard.is_automated_bot_message("Thanks for contacting us! We're currently away and will reply soon.") is True
    assert abuse_guard.is_automated_bot_message("This is an automated reply. Out of office until Monday.") is True
    assert abuse_guard.is_automated_bot_message("ধন্যবাদ, আমাদের অফিস টাইম এখন শেষ।") is True
    assert abuse_guard.is_automated_bot_message("ডিভাইস খতনার খরচ কত ভাইয়া?") is False


def test_duplicate_spam_and_burst_circuit_breaker(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "abuse.db"))
    db.update_settings(
        {
            "abuse_guard_enabled": "true",
            "contact_burst_max_per_5min": "3",
            "contact_max_ai_replies_per_hour": "10",
        }
    )
    settings = db.get_all_settings(masked=False)
    contact = db.upsert_contact("whatsapp", "8801711888999", "Spammer")

    # 1. Duplicate identical inbound spam (>= 3 times in 3 minutes)
    for i in range(3):
        db.record_message(
            contact_id=contact["id"],
            platform="whatsapp",
            direction="inbound",
            sender_type="customer",
            external_msg_id=f"dup_{i}",
            content="hello test",
        )
    res_dup = abuse_guard.evaluate_inbound_guard(
        db, contact_id=contact["id"], user_text="hello test", settings=settings
    )
    assert res_dup.allowed is False
    assert res_dup.category == "duplicate_spam"
    assert res_dup.notify_cooldown is False

    # 2. Burst flood limit (3 AI replies in 5 minutes)
    c2 = db.upsert_contact("whatsapp", "8801711777666", "FloodUser")
    for i in range(3):
        db.record_message(
            contact_id=c2["id"],
            platform="whatsapp",
            direction="outbound",
            sender_type="ai",
            external_msg_id=f"ai_{i}",
            content=f"Reply number {i}",
            status="sent",
        )
    res_burst = abuse_guard.evaluate_inbound_guard(
        db, contact_id=c2["id"], user_text="আরেকটা প্রশ্ন", settings=settings
    )
    assert res_burst.allowed is False
    assert res_burst.category == "burst_flood"
    assert res_burst.notify_cooldown is True

    # After cooldown notice is recorded, notify_cooldown becomes False (no cooldown spam)
    db.record_message(
        contact_id=c2["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content=settings["abuse_cooldown_message"],
        status="sent",
    )
    res_burst2 = abuse_guard.evaluate_inbound_guard(
        db, contact_id=c2["id"], user_text="আবার প্রশ্ন", settings=settings
    )
    assert res_burst2.allowed is False
    assert res_burst2.notify_cooldown is False


def test_duplicate_recent_ai_reply_echo_shield(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "echo.db"))
    c = db.upsert_contact("messenger", "psid_555", "Rafi")
    db.record_message(
        contact_id=c["id"],
        platform="messenger",
        direction="outbound",
        sender_type="ai",
        content="আসসালামু আলাইকুম! আমাদের ঠিকানা কাটখাল বাজার।",
        status="sent",
    )
    assert abuse_guard.is_duplicate_recent_ai_reply(
        db, contact_id=c["id"], candidate_reply="আসসালামু আলাইকুম! আমাদের ঠিকানা কাটখাল বাজার।"
    ) is True
    assert abuse_guard.is_duplicate_recent_ai_reply(
        db, contact_id=c["id"], candidate_reply="খরচ ৩৫০০ টাকা।"
    ) is False


def test_processor_skips_llm_on_bot_loop_and_suppresses_echo(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "proc_abuse.db"))
    db.update_settings({"ai_master_enabled": "true", "abuse_guard_enabled": "true"})
    contact = db.upsert_contact("whatsapp", "8801711333444", "OtherPageBot")

    bot_item = processor.InboundMessage(
        platform="whatsapp",
        sender_id=contact["external_id"],
        sender_name=contact["display_name"],
        external_msg_id="bot_1",
        text="This is an automated response. We are currently away.",
    )
    with (
        patch("app.processor.llm_client.generate_ai_reply", new=AsyncMock()) as mock_llm,
        patch("app.processor.meta_client.send_whatsapp_text", new=AsyncMock()) as mock_send,
    ):
        asyncio.run(processor.dispatch_ai_reply(db, contact["id"], bot_item))
        assert mock_llm.await_count == 0
        assert mock_send.await_count == 0

    # Verify duplicate echo suppression inside dispatch_ai_reply
    c2 = db.upsert_contact("whatsapp", "8801711222111", "Sami")
    same_reply = "আসসালামু আলাইকুম! আমাদের ঠিকানা কাটখাল, মিঠামইন, কিশোরগঞ্জ।"
    db.record_message(
        contact_id=c2["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content=same_reply,
        status="sent",
    )
    fake_res = llm_client.LLMResult(reply_text=same_reply, tokens_used=20, latency_ms=50, matched_kb_titles=[])
    item2 = processor.InboundMessage(
        platform="whatsapp",
        sender_id=c2["external_id"],
        sender_name=c2["display_name"],
        external_msg_id="msg_2",
        text="কখন খোলা থাকে?",
    )
    with (
        patch("app.processor.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_res)),
        patch("app.processor.meta_client.send_whatsapp_text", new=AsyncMock()) as mock_send2,
    ):
        asyncio.run(processor.dispatch_ai_reply(db, c2["id"], item2))
        assert mock_send2.await_count == 0


def test_ubuntu_installer_enables_followup_timer() -> None:
    script = Path("deploy/install_ubuntu.sh").read_text(encoding="utf-8")
    assert "omni-ai-hub-followup.service" in script
    assert "omni-ai-hub-followup.timer" in script
