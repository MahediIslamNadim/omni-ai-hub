"""Tests for v2.26.30 — Auto Welcome Message (First SMS) for New Customers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import __version__, llm_client, processor
from app.database import DEFAULT_SETTINGS, Database
from app.main import create_app


def test_v22630_version_and_default_settings(tmp_path: Path):
    assert __version__.startswith("2.26.")
    assert "welcome_message_enabled" in DEFAULT_SETTINGS
    assert "welcome_message_text" in DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["welcome_message_enabled"] == "false"

    db = Database(tmp_path / "welcome_settings.db")
    db.update_settings(
        {
            "welcome_message_enabled": "true",
            "welcome_message_text": "আসসালামু আলাইকুম! স্বাগতম।",
        }
    )
    settings = db.get_all_settings()
    assert settings["welcome_message_enabled"] == "true"
    assert settings["welcome_message_text"] == "আসসালামু আলাইকুম! স্বাগতম।"


def test_welcome_message_sent_verbatim_on_first_sms_and_not_repeated(tmp_path: Path):
    db = Database(tmp_path / "welcome_flow.db")
    exact_welcome = "আসসালামু আলাইকুম! আমাদের সেন্টারে আপনাকে স্বাগতম। কল: ০১৭৪৩-৯৪৫৯২৬"
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_provider": "qr_bridge",
            "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",
            "welcome_message_enabled": "true",
            "welcome_message_text": exact_welcome,
            "debounce_seconds": "0",
        }
    )

    first_item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000111",
        sender_name="Rahim",
        external_msg_id="wamid.first.1",
        text="Assalamu Alaikum",
    )
    second_item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000111",
        sender_name="Rahim",
        external_msg_id="wamid.second.2",
        text="ঠিকানা কোথায়?",
    )

    mock_wa = AsyncMock(return_value=["wamid.out.welcome"])
    mock_llm = AsyncMock(
        return_value=llm_client.LLMResult(
            reply_text="আমাদের ঠিকানা কাটখাল নতুন বাজার।",
            tokens_used=20,
            latency_ms=50,
            matched_kb_titles=[],
            model_used="test-model",
        )
    )

    with (
        patch("app.processor.meta_client.send_whatsapp_text", new=mock_wa),
        patch("app.processor.meta_client.mark_whatsapp_read", new=AsyncMock()),
        patch("app.processor.llm_client.generate_ai_reply", new=mock_llm),
    ):
        asyncio.run(processor.process_inbound_message(db, first_item))
        assert mock_wa.await_count == 1
        assert mock_wa.await_args.kwargs["text"] == exact_welcome
        assert mock_llm.await_count == 0

        asyncio.run(processor.process_inbound_message(db, second_item))
        assert mock_wa.await_count == 2
        assert mock_llm.await_count == 1
        assert "কাটখাল" in mock_wa.await_args.kwargs["text"]


def test_welcome_message_disabled_falls_through_to_llm(tmp_path: Path):
    db = Database(tmp_path / "welcome_off.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_provider": "qr_bridge",
            "welcome_message_enabled": "false",
            "welcome_message_text": "Should not be sent",
            "debounce_seconds": "0",
        }
    )
    item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000222",
        sender_name="Karim",
        external_msg_id="wamid.off.1",
        text="Hello",
    )
    mock_wa = AsyncMock(return_value=["wamid.out.ai"])
    mock_llm = AsyncMock(
        return_value=llm_client.LLMResult(
            reply_text="হ্যালো, কীভাবে সাহায্য করতে পারি?",
            tokens_used=15,
            latency_ms=40,
            matched_kb_titles=[],
            model_used="test-model",
        )
    )

    with (
        patch("app.processor.meta_client.send_whatsapp_text", new=mock_wa),
        patch("app.processor.meta_client.mark_whatsapp_read", new=AsyncMock()),
        patch("app.processor.llm_client.generate_ai_reply", new=mock_llm),
    ):
        asyncio.run(processor.process_inbound_message(db, item))
        assert mock_llm.await_count == 1
        assert "হ্যালো" in mock_wa.await_args.kwargs["text"]


def test_welcome_message_ui_controls_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initWelcomeMessageSection()" in pjs
    assert "welcome-message-section" in pjs
    assert '"welcome_message_enabled"' in pjs
    assert '"welcome_message_text"' in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "welcome_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Auto Welcome Message (First SMS)" in resp.text
    assert "নতুন কাস্টমারের অটো স্বাগতম মেসেজ (First SMS)" in resp.text
