"""Tests for v2.26.33 — Price / Fee Inquiry Direct-Call Redirect."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import __version__, llm_client, price_redirect, processor
from app.database import DEFAULT_SETTINGS, Database
from app.main import create_app


def test_v22633_version_and_default_settings(tmp_path: Path):
    assert __version__.startswith("2.26.")
    assert DEFAULT_SETTINGS["price_call_redirect_enabled"] == "false"
    assert DEFAULT_SETTINGS["price_call_redirect_phone"] == ""
    assert DEFAULT_SETTINGS["price_call_redirect_message"] == ""

    db = Database(tmp_path / "price_settings.db")
    db.update_settings(
        {
            "price_call_redirect_enabled": "true",
            "price_call_redirect_phone": "01743-945926",
            "price_call_redirect_message": "ফি জানতে কল করুন: {phone}",
        }
    )
    settings = db.get_all_settings()
    assert settings["price_call_redirect_enabled"] == "true"
    assert settings["price_call_redirect_phone"] == "01743-945926"
    assert settings["price_call_redirect_message"] == "ফি জানতে কল করুন: {phone}"


def test_price_inquiry_detection_and_reply_formatting():
    # Pure price queries (Bengali, Banglish, English)
    assert price_redirect.is_pure_price_inquiry("দাম কত?")
    assert price_redirect.is_pure_price_inquiry("কত টাকা লাগবে?")
    assert price_redirect.is_pure_price_inquiry("taka koto lagbe vai?")
    assert price_redirect.is_pure_price_inquiry("How much is the fee?")
    assert price_redirect.is_pure_price_inquiry("খরচ কত পড়বে?")

    # Mixed queries should NOT trigger pure instant redirect (LLM answers location + directs call for price)
    assert price_redirect.is_price_inquiry("আপনাদের ঠিকানা কোথায় আর খরচ কত?")
    assert not price_redirect.is_pure_price_inquiry("আপনাদের ঠিকানা কোথায় আর খরচ কত?")
    assert not price_redirect.is_pure_price_inquiry("Where is your location and what is the price?")

    # Unrelated queries
    assert not price_redirect.is_price_inquiry("আসসালামু আলাইকুম")
    assert not price_redirect.is_pure_price_inquiry("আগামীকাল কয়টায় খোলা থাকে?")

    # Formatting with phone placeholder & without placeholder
    msg1 = price_redirect.format_price_call_reply(
        {"price_call_redirect_phone": "01743-945926", "price_call_redirect_message": ""}
    )
    assert "01743-945926" in msg1
    assert "কল করুন" in msg1

    msg2 = price_redirect.format_price_call_reply(
        {"price_call_redirect_phone": "01600-709450", "price_call_redirect_message": "সঠিক ফি জানতে সরাসরি কথা বলুন।"}
    )
    assert "01600-709450" in msg2
    assert "সঠিক ফি জানতে সরাসরি কথা বলুন।" in msg2


def test_processor_instant_price_redirect_and_mixed_llm_guardrail(tmp_path: Path):
    db = Database(tmp_path / "price_flow.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_provider": "qr_bridge",
            "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",
            "price_call_redirect_enabled": "true",
            "price_call_redirect_phone": "01743-945926, 01600-709450",
            "debounce_seconds": "0",
        }
    )

    mock_wa = AsyncMock(return_value=["wamid.price.1"])
    mock_llm = AsyncMock(
        return_value=llm_client.LLMResult(
            reply_text="আমাদের ঠিকানা কাটখাল নতুন বাজার। ফি জানতে সরাসরি ০১৭৪৩-৯৪৫৯২৬ নম্বরে কল করুন।",
            tokens_used=25,
            latency_ms=45,
            matched_kb_titles=[],
            model_used="test-model",
        )
    )

    pure_item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000888",
        sender_name="Hasan",
        external_msg_id="wamid.in.price.1",
        text="ভাই টাকা কত লাগবে?",
    )

    with (
        patch("app.processor.meta_client.send_whatsapp_text", new=mock_wa),
        patch("app.processor.meta_client.mark_whatsapp_read", new=AsyncMock()),
        patch("app.processor.llm_client.generate_ai_reply", new=mock_llm),
    ):
        asyncio.run(processor.process_inbound_message(db, pure_item))
        # Pure price query answered instantly with 0 LLM calls
        assert mock_llm.await_count == 0
        assert mock_wa.await_count == 1
        sent_text = mock_wa.call_args.kwargs["text"]
        assert "01743-945926, 01600-709450" in sent_text
        assert "কল করুন" in sent_text

        # Mixed query (address + price) routes to LLM so both parts are handled cleanly
        mixed_item = processor.InboundMessage(
            platform="whatsapp",
            sender_id="8801711000888",
            sender_name="Hasan",
            external_msg_id="wamid.in.price.2",
            text="আপনাদের ঠিকানা কোথায় আর খরচ কত?",
        )
        asyncio.run(processor.process_inbound_message(db, mixed_item))
        assert mock_llm.await_count == 1


def test_generate_ai_reply_injects_price_call_directive():
    captured_messages: list[dict] = []

    async def fake_post_chat(**kwargs):
        captured_messages.clear()
        captured_messages.extend(kwargs["messages"])
        return ("আমাদের ঠিকানা কাটখাল নতুন বাজার। খরচের জন্য ০১৭৪৩-৯৪৫৯২৬ নম্বরে কল করুন।", 20)

    settings = {
        "business_name": "Katkhal Center",
        "system_prompt": "Reply politely.",
        "price_call_redirect_enabled": "true",
        "price_call_redirect_phone": "01743-945926",
        "llm_base_url": "https://api.example.com/v1",
        "llm_api_key": "test-key",
        "llm_model": "test-model",
        "reply_cache_enabled": "false",
    }

    with patch("app.llm_client._call_openai_compatible", new=AsyncMock(side_effect=fake_post_chat)):
        asyncio.run(
            llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[],
                history=[],
                user_message="আপনাদের ঠিকানা কোথায় আর খরচ কত?",
            )
        )
    assert captured_messages and captured_messages[0]["role"] == "system"
    assert "STRICT PRICE / FEE INQUIRY POLICY" in captured_messages[0]["content"]
    assert "01743-945926" in captured_messages[0]["content"]


def test_price_call_redirect_ui_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initPriceCallRedirectSection()" in pjs
    assert "price-call-redirect-section" in pjs
    assert '"price_call_redirect_enabled"' in pjs
    assert '"price_call_redirect_phone"' in pjs
    assert '"price_call_redirect_message"' in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "price_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Price / Fee Inquiry Direct-Call Redirect" in resp.text
    assert "দাম বা ফি জানতে চাইলে সরাসরি কল নির্দেশনা" in resp.text
