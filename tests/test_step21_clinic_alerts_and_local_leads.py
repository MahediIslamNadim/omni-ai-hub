"""Tests for Step 21: Clinic appointment Telegram alerts, urgent medical handoff priority, Telegram retries, and local address capture."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app import lead_extractor, llm_client, meta_client, processor, telegram_client
from app.database import Database


def test_local_katkhal_mithamain_address_and_appointment_extraction() -> None:
    lead = lead_extractor.extract_lead_from_chat(
        current_message="আসসালামু আলাইকুম, সিরিয়াল নিতে চাই। ছেলের বয়স ৫ বছর, শুক্রবার। ঠিকানা কাটখাল, মিঠামইন, কিশোরগঞ্জ। ফোন ০১৭১২৩৪৫৬৭৮",
        contact_display_name="রফিকুল ইসলাম",
    )
    assert lead is not None
    assert lead.lead_type == "appointment"
    assert lead.phone == "01712345678"
    assert "কাটখাল" in lead.address
    assert "মিঠামইন" in lead.address
    assert "বয়স: 5 বছর" in lead.product
    assert "তারিখ: শুক্রবার" in lead.product


def test_local_fallback_address_line_without_prefix() -> None:
    lead = lead_extractor.extract_lead_from_chat(
        current_message="মুসলমানি বুকিং দিব\nকাটখাল বাজার, মিঠামইন\n01811223344",
        contact_display_name="সাজ্জাদ ভাই",
    )
    assert lead is not None
    assert lead.lead_type == "appointment"
    assert lead.phone == "01811223344"
    assert "কাটখাল" in lead.address


def test_appointment_triggers_telegram_alert_once_without_duplicate(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "step21_appt.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "business_hours_enabled": "false",
            "auto_handoff_enabled": "false",
            "lead_capture_enabled": "true",
            "telegram_alerts_enabled": "true",
            "telegram_alert_on_order": "true",
            "telegram_bot_token": "123456:TEST_TOKEN",
            "telegram_chat_id": "987654",
        }
    )

    alerts: list[str] = []

    async def fake_mark_read(**kwargs):
        return True

    async def fake_llm(**kwargs):
        return llm_client.LLMResult(
            reply_text="জি ভাই, আপনার সিরিয়াল নোট করা হয়েছে।",
            tokens_used=20,
            latency_ms=80,
            matched_kb_titles=[],
        )

    async def fake_send_wa(**kwargs):
        return ["wamid.out.21"]

    async def fake_send_tg(**kwargs):
        alerts.append(kwargs["text"])
        return {"ok": True}

    monkeypatch.setattr(meta_client, "mark_whatsapp_read", fake_mark_read)
    monkeypatch.setattr(llm_client, "generate_ai_reply", fake_llm)
    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_send_wa)
    monkeypatch.setattr(telegram_client, "send_telegram_alert", fake_send_tg)

    # First appointment booking message -> must send Telegram alert with [NEW APPOINTMENT]
    asyncio.run(
        processor.process_inbound_message(
            db,
            processor.InboundMessage(
                platform="whatsapp",
                sender_id="8801712345678",
                sender_name="মো. করিম",
                external_msg_id="wamid.in.appt1",
                text="সিরিয়াল নিতে চাই, ছেলের বয়স ৬ বছর, শুক্রবার, কাটখাল মিঠামইন, 01712345678",
            ),
        )
    )
    assert len(alerts) == 1
    assert "🩺 [NEW APPOINTMENT]" in alerts[0]
    assert "Service / Details:" in alerts[0]
    assert "01712345678" in alerts[0]

    # Follow-up appointment update from same customer -> updates lead but does not spam duplicate Telegram alert
    asyncio.run(
        processor.process_inbound_message(
            db,
            processor.InboundMessage(
                platform="whatsapp",
                sender_id="8801712345678",
                sender_name="মো. করিম",
                external_msg_id="wamid.in.appt2",
                text="শনিবার সকালে সিরিয়ালটা রাখবেন, 01712345678",
            ),
        )
    )
    assert len(alerts) == 1


def test_medical_urgent_handoff_sends_urgent_telegram_header(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "step21_med.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "business_hours_enabled": "false",
            "auto_handoff_enabled": "true",
            "handoff_ack_message": "জরুরি মেসেজ পাওয়া গেছে, ডাক্তার সাহেব দ্রুত যোগাযোগ করবেন।",
            "telegram_alerts_enabled": "true",
            "telegram_alert_on_handoff": "true",
            "telegram_bot_token": "123456:TEST_TOKEN",
            "telegram_chat_id": "987654",
        }
    )

    alerts: list[str] = []

    async def fake_mark_read(**kwargs):
        return True

    async def fake_send_wa(**kwargs):
        return ["wamid.ack.med"]

    async def fake_send_tg(**kwargs):
        alerts.append(kwargs["text"])
        return {"ok": True}

    monkeypatch.setattr(meta_client, "mark_whatsapp_read", fake_mark_read)
    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_send_wa)
    monkeypatch.setattr(telegram_client, "send_telegram_alert", fake_send_tg)

    asyncio.run(
        processor.process_inbound_message(
            db,
            processor.InboundMessage(
                platform="whatsapp",
                sender_id="8801911223344",
                sender_name="হাবিব ভাই",
                external_msg_id="wamid.in.med1",
                text="মুসলমানির জায়গা থেকে হালকা রক্ত পড়ছে, কী করবো?",
            ),
        )
    )
    assert len(alerts) == 1
    assert "🩺🚨 [URGENT MEDICAL HANDOFF]" in alerts[0]
    assert "রক্ত পড়ছে" in alerts[0]


def test_send_telegram_alert_retries_429_and_sanitizes_token_on_error() -> None:
    attempts = {"count": 0}

    def retry_handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="Too Many Requests")
        if attempts["count"] == 2:
            raise httpx.ReadTimeout("temporary timeout")
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}})

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="Bad Request for SECRET_BOT_TOKEN_999")

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as c1:
            res = await telegram_client.send_telegram_alert(
                bot_token="SECRET_BOT_TOKEN_999",
                chat_id="12345",
                text="Test alert",
                http_client=c1,
                max_retries=2,
                base_delay=0.0,
            )
            assert res["ok"] is True
            assert attempts["count"] == 3

        async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as c2:
            with pytest.raises(RuntimeError) as exc_info:
                await telegram_client.send_telegram_alert(
                    bot_token="SECRET_BOT_TOKEN_999",
                    chat_id="12345",
                    text="Test alert",
                    http_client=c2,
                    max_retries=2,
                    base_delay=0.0,
                )
            assert "SECRET_BOT_TOKEN_999" not in str(exc_info.value)
            assert "***" in str(exc_info.value)

    asyncio.run(_run())
