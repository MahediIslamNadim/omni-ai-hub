"""Comprehensive pytest suite for OmniAI Hub v2.0.0 — World-Class Autonomous Suite.

Covers all 5 pillars:
1. AI Price, Location & Safety Guardrail (app/reply_guardrail.py)
2. Autonomous Smart Follow-Up & Hot/Warm/Cold Lead Scoring (app/followup_engine.py)
3. Rich Media & Verified Location Auto-Reply (app/media_replies.py)
4. WhatsApp QR Bridge Multimodal (Voice + Image) & Disconnect Watchdog
5. Customer Intelligence & Self-Learning Control Panel (app/intelligence_hub.py)
Plus an end-to-end dispatch_ai_reply integration test.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import (
    __version__,
    adaptive_memory,
    followup_engine,
    intelligence_hub,
    media_replies,
    processor,
    reply_guardrail,
    whatsapp_qr_bridge,
)
from app.database import Database


def test_version_is_2_0_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 0, 0)


# ---------------------------------------------------------------------------
# Pillar 1: AI Price, Location & Safety Guardrail
# ---------------------------------------------------------------------------


def test_guardrail_strips_internal_leaks_and_fixes_location() -> None:
    leaked = (
        "=== PER-CONTACT CONVERSATION MEMORY ===\n- secret line\n\n"
        "আসসালামু আলাইকুম! আমাদের ক্লিনিক সিলেট বাজারে অবস্থিত। [Admin Price: 3500 টাকা]"
    )
    res = reply_guardrail.verify_and_sanitize_reply(
        reply_text=leaked,
        system_prompt="আপনি কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার (কাটখাল, মিঠামইন, কিশোরগঞ্জ)-এর অ্যাসিস্ট্যান্ট।",
    )
    assert res.modified is True
    assert "PER-CONTACT CONVERSATION MEMORY" not in res.safe_text
    assert "[Admin Price:" not in res.safe_text
    assert "সিলেট" not in res.safe_text
    assert "কাটখাল, মিঠামইন, কিশোরগঞ্জ" in res.safe_text
    assert "prompt_leak_stripped" in res.flags
    assert "location_corrected" in res.flags


def test_guardrail_enforces_admin_locked_price() -> None:
    res = reply_guardrail.verify_and_sanitize_reply(
        reply_text="ডিভাইস খতনার খরচ ৫৫০০ টাকা পড়বে।",
        contact_long_term_memory={"facts": {"admin_quoted_price": "3500 টাকা"}},
        system_prompt="কাটখাল, মিঠামইন, কিশোরগঞ্জ",
    )
    assert res.modified is True
    assert "admin_price_enforced" in res.flags
    assert "3500 টাকা" in res.safe_text


def test_guardrail_adds_medical_dosing_disclaimer() -> None:
    res = reply_guardrail.verify_and_sanitize_reply(
        reply_text="অপারেশনের পর Cefixime 200 mg দিনে দুইবার খাওয়াবেন।",
    )
    assert res.modified is True
    assert "medical_dosing_disclaimer" in res.flags
    assert "চিকিৎসকের পরামর্শ" in res.safe_text


# ---------------------------------------------------------------------------
# Pillar 2: Autonomous Smart Follow-Up & Hot/Warm/Cold Lead Scoring
# ---------------------------------------------------------------------------


def test_lead_scoring_tiers_and_quiet_hours() -> None:
    hot_contact = {"id": 1, "display_name": "Rahim", "platform": "whatsapp", "external_id": "8801711000001", "tags": "booking"}
    hot_msgs = [
        {"direction": "inbound", "content": "খরচ কত?"},
        {"direction": "inbound", "content": "কাটখাল ঠিকানা দিন"},
        {"direction": "inbound", "content": "শুক্রবার সিরিয়াল বুক করবো"},
    ]
    hot_score = followup_engine.compute_lead_score(contact=hot_contact, messages=hot_msgs, leads=[{"contact_id": 1, "lead_type": "booking"}])
    assert hot_score.tier == "hot"
    assert hot_score.score >= 65

    warm_contact = {"id": 2, "display_name": "Karim", "platform": "messenger", "external_id": "psid_2", "tags": ""}
    warm_msgs = [{"direction": "inbound", "content": "খরচ কত আর ঠিকানা কোথায়?"}]
    warm_score = followup_engine.compute_lead_score(contact=warm_contact, messages=warm_msgs, leads=[])
    assert warm_score.tier == "warm"

    cold_contact = {"id": 3, "display_name": "Salam", "platform": "whatsapp", "external_id": "8801711000003", "tags": ""}
    cold_msgs = [{"direction": "inbound", "content": "হ্যালো"}]
    cold_score = followup_engine.compute_lead_score(contact=cold_contact, messages=cold_msgs, leads=[])
    assert cold_score.tier == "cold"

    # 11:00 PM Asia/Dhaka = 17:00 UTC -> quiet hours
    assert followup_engine.is_quiet_hours(datetime(2026, 6, 15, 17, 0, tzinfo=timezone.utc), "Asia/Dhaka") is True
    # 2:00 PM Asia/Dhaka = 08:00 UTC -> daytime
    assert followup_engine.is_quiet_hours(datetime(2026, 6, 15, 8, 0, tzinfo=timezone.utc), "Asia/Dhaka") is False


def test_followup_schedule_cancel_and_dispatch(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "fup.db"))
    db.update_settings({"ai_master_enabled": "true", "followup_enabled": "true", "followup_delay_hours": "1"})
    contact = db.upsert_contact("whatsapp", "8801711223344", "Tariq Hasan")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="m1",
        content="শুক্রবার সিরিয়াল বুক করতে চাই, খরচ কত?",
    )
    msgs = db.get_contact_messages(contact["id"], limit=20)
    now = datetime(2026, 6, 15, 6, 0, tzinfo=timezone.utc)  # 12:00 PM Dhaka

    scheduled = followup_engine.schedule_followup_if_eligible(
        db,
        contact=contact,
        messages=msgs,
        leads=[],
        settings=db.get_all_settings(masked=False),
        now_utc=now,
    )
    assert scheduled is not None
    assert scheduled["status"] == "pending"
    assert scheduled["step_number"] == 1
    assert "Tariq Hasan" in scheduled["message_text"]

    # Process due follow-up 2 hours later (2:00 PM Dhaka)
    with patch("app.followup_engine.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_fup_1"])) as mock_send:
        stats = asyncio.run(
            followup_engine.process_due_followups(
                db,
                now_utc=now + timedelta(hours=2),
            )
        )
        assert stats["sent"] == 1
        assert mock_send.await_count == 1

    sent_list = followup_engine.list_followups(db, status="sent", contact_id=contact["id"])
    assert len(sent_list) == 1

    # Schedule step 2, then verify customer reply cancels it
    step2 = followup_engine.schedule_followup_if_eligible(
        db,
        contact=contact,
        messages=msgs,
        leads=[],
        settings=db.get_all_settings(masked=False),
        now_utc=now + timedelta(hours=3),
    )
    assert step2 is not None
    assert step2["step_number"] == 2
    cancelled = followup_engine.cancel_pending_followups(db, contact["id"], reason="customer_replied")
    assert cancelled == 1


# ---------------------------------------------------------------------------
# Pillar 3: Rich Media & Verified Location Auto-Reply
# ---------------------------------------------------------------------------


def test_rich_media_location_and_photo_enrichment() -> None:
    settings = {
        "clinic_address": "কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ",
        "clinic_maps_url": "https://maps.google.com/?q=Katkhal+Mithamain+Kishoreganj",
        "rich_reply_photo_url": "https://example.com/device-ring.jpg",
        "rich_reply_video_url": "https://example.com/clinic-tour.mp4",
    }
    enriched, intents = media_replies.apply_rich_media_to_reply(
        user_message="আপনাদের ঠিকানা কোথায় আর ডিভাইসের ছবি দেন",
        reply_text="জি, আমাদের সেন্টারে আধুনিক ডিভাইস খতনা করা হয়।",
        settings=settings,
    )
    assert "location_map" in intents
    assert "photo_link" in intents
    assert "video_link" in intents
    assert settings["clinic_maps_url"] in enriched
    assert settings["rich_reply_photo_url"] in enriched

    # No duplication if already present
    enriched2, intents2 = media_replies.apply_rich_media_to_reply(
        user_message="লোকেশন দিন",
        reply_text=f"আমাদের ম্যাপ: {settings['clinic_maps_url']} এবং ঠিকানা {settings['clinic_address']}",
        settings=settings,
    )
    assert intents2 == []
    assert enriched2.count(settings["clinic_maps_url"]) == 1


# ---------------------------------------------------------------------------
# Pillar 4: WhatsApp QR Bridge Multimodal & Disconnect Watchdog
# ---------------------------------------------------------------------------


def test_qr_bridge_multimodal_and_disconnect_alert(tmp_path: Path) -> None:
    raw_audio = b"OggS-fake-voice-note-bytes"
    b64_audio = base64.b64encode(raw_audio).decode("ascii")

    evt = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {
            "from": "8801624025914@s.whatsapp.net",
            "push_name": "Hasan",
            "media_type": "audio",
            "media_base64": b64_audio,
            "media_mime": "audio/ogg",
            "message_id": "qr_msg_1",
        }
    )
    assert evt is not None
    assert evt.media_type == "audio"
    assert evt.media_mime == "audio/ogg"
    decoded = whatsapp_qr_bridge.decode_qr_media_bytes(evt)
    assert decoded == raw_audio

    # Verify processor._download_inbound_media uses inline_bytes directly without HTTP call
    db_m = Database(str(tmp_path / "media_test.db"))
    att = processor.MediaAttachment(
        kind="audio",
        mime_type="audio/ogg",
        inline_bytes=raw_audio,
    )
    inbound = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801624025914",
        sender_name="Hasan",
        text="[AUDIO received]",
        external_msg_id="qr_msg_1",
        attachments=[att],
    )
    media_items = asyncio.run(processor._download_inbound_media(db_m, inbound, {"multimodal_enabled": "true"}))
    assert len(media_items) == 1
    assert media_items[0]["data_bytes"] == raw_audio
    assert media_items[0]["mime_type"] == "audio/ogg"

    # Disconnect status event parsing & Telegram alert with cooldown
    status_evt = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {"event": "connection_status", "status": "logged_out", "reason": "device_removed"}
    )
    assert status_evt is not None
    assert status_evt.is_status_event is True
    assert status_evt.connection_status == "logged_out"

    db = Database(str(tmp_path / "qr_watchdog.db"))
    whatsapp_qr_bridge._LAST_DISCONNECT_ALERT_TS = 0.0
    settings = {
        "business_name": "Katkhal Clinic",
        "telegram_alerts_enabled": "true",
        "telegram_bot_token": "bot123",
        "telegram_chat_id": "999",
    }
    with patch("app.telegram_client.send_telegram_alert", new=AsyncMock(return_value=True)) as mock_tg:
        sent1 = asyncio.run(
            whatsapp_qr_bridge.handle_qr_disconnect_alert(
                db, settings, status="logged_out", reason="device_removed", cooldown_seconds=900.0
            )
        )
        # Second call within cooldown should be suppressed
        sent2 = asyncio.run(
            whatsapp_qr_bridge.handle_qr_disconnect_alert(
                db, settings, status="logged_out", reason="device_removed", cooldown_seconds=900.0
            )
        )
        assert sent1 is True
        assert sent2 is False
        assert mock_tg.await_count == 1


# ---------------------------------------------------------------------------
# Pillar 5: Customer Intelligence & Self-Learning Control Panel
# ---------------------------------------------------------------------------


def test_intelligence_hub_router_endpoints(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "intel.db"))
    contact = db.upsert_contact("whatsapp", "8801799001122", "Nayeem")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="q1",
        content="ডিভাইস খতনার খরচ কত ভাইয়া?",
    )
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id="a1",
        content="আসসালামু আলাইকুম ভাইয়া, আপনার বাবুর জন্য ৩৫০০ টাকা ফিক্সড রাখবো ইনশাআল্লাহ।",
    )

    app = FastAPI()
    fake_user = lambda: {"username": "admin", "role": "admin"}
    app.include_router(intelligence_hub.create_intelligence_router(db, fake_user, fake_user))
    client = TestClient(app)

    # 1. Dossier endpoint
    r = client.get(f"/api/intelligence/contacts/{contact['id']}/dossier")
    assert r.status_code == 200
    dossier = r.json()
    assert dossier["contact"]["display_name"] == "Nayeem"
    assert dossier["lead_score"]["tier"] in ("warm", "hot")
    assert "3500" in str(dossier["long_term_memory"]["facts"].get("admin_quoted_price", ""))

    # 2. Pin commitment & update locked price
    r2 = client.patch(
        f"/api/intelligence/contacts/{contact['id']}/memory",
        json={"admin_quoted_price": "3200 টাকা", "pin_commitment": "শুক্রবার সকাল ১০টায় আসবে"},
    )
    assert r2.status_code == 200
    ltm = r2.json()["long_term_memory"]
    assert ltm["facts"]["admin_quoted_price"] == "3200 টাকা"
    assert any("শুক্রবার সকাল ১০টায় আসবে" in c for c in ltm["admin_commitments"])

    # 3. Learned Q&A bank + delete
    r3 = client.get("/api/intelligence/learned-qa")
    assert r3.status_code == 200
    patterns = r3.json()["patterns"]
    assert len(patterns) >= 1
    pid = patterns[0]["id"]
    r4 = client.delete(f"/api/intelligence/learned-qa/{pid}")
    assert r4.status_code == 200

    # 4. Reset memory
    r5 = client.patch(
        f"/api/intelligence/contacts/{contact['id']}/memory",
        json={"reset_memory": True},
    )
    assert r5.status_code == 200
    assert r5.json()["reset"] is True

    # 5. HTML control panel page
    r6 = client.get("/intelligence")
    assert r6.status_code == 200
    assert "OmniAI Hub v2.0" in r6.text


# ---------------------------------------------------------------------------
# End-to-End Integration: dispatch_ai_reply (Guardrail + Rich Media + Follow-Up)
# ---------------------------------------------------------------------------


def test_e2e_dispatch_ai_reply_guardrail_media_and_followup(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "e2e_v200.db"))
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "followup_enabled": "true",
            "system_prompt": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার, কাটখাল, মিঠামইন, কিশোরগঞ্জ।",
            "clinic_address": "কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ",
            "clinic_maps_url": "https://maps.google.com/?q=Katkhal+Clinic",
        }
    )
    contact = db.upsert_contact("whatsapp", "8801755667788", "Imran")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="m100",
        content="আপনাদের লোকেশন কোথায়? শুক্রবার সিরিয়াল বুক করতে চাই।",
    )

    # Simulate an LLM that accidentally hallucinates "সিলেট"
    from app import llm_client
    fake_llm_reply = "আসসালামু আলাইকুম! আমাদের ক্লিনিক সিলেট বাজারে। শুক্রবার আসতে পারেন।"
    fake_result = llm_client.LLMResult(
        reply_text=fake_llm_reply,
        tokens_used=42,
        latency_ms=110,
        matched_kb_titles=[],
    )
    with (
        patch("app.processor.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_result)),
        patch("app.processor.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_out_1"])) as mock_send,
    ):
        item = processor.InboundMessage(
            platform="whatsapp",
            sender_id=contact["external_id"],
            sender_name=contact["display_name"],
            text="আপনাদের লোকেশন কোথায়? শুক্রবার সিরিয়াল বুক করতে চাই।",
            external_msg_id="m100",
        )
        asyncio.run(
            processor.dispatch_ai_reply(
                db=db,
                contact_id=contact["id"],
                item=item,
                realtime=None,
            )
        )
        assert mock_send.await_count == 1
        sent_text = mock_send.call_args.kwargs["text"]
        # Guardrail fixed Sylhet -> Katkhal, Mithamain, Kishoreganj
        assert "সিলেট" not in sent_text
        assert "কাটখাল, মিঠামইন, কিশোরগঞ্জ" in sent_text
        # Rich media appended verified Google Maps link
        assert "https://maps.google.com/?q=Katkhal+Clinic" in sent_text

    # Follow-up engine auto-scheduled a pending follow-up for this Hot/Warm lead
    pending = followup_engine.list_followups(db, status="pending", contact_id=contact["id"])
    assert len(pending) == 1
