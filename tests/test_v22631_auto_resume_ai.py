"""Tests for v2.26.31 — 30-Minute Auto-Resume AI after Human Takeover."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import __version__, llm_client, processor
from app.database import DEFAULT_SETTINGS, Database
from app.main import create_app


def _iso_ago(minutes: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_v22631_version_and_default_settings(tmp_path: Path):
    assert __version__.startswith("2.26.")
    assert DEFAULT_SETTINGS["auto_resume_enabled"] == "true"
    assert DEFAULT_SETTINGS["auto_resume_minutes"] == "30"

    db = Database(tmp_path / "resume_settings.db")
    db.update_settings({"auto_resume_enabled": "true", "auto_resume_minutes": "45"})
    settings = db.get_all_settings()
    assert settings["auto_resume_enabled"] == "true"
    assert settings["auto_resume_minutes"] == "45"


def test_auto_resume_stays_paused_before_30_minutes_and_resumes_after_30_minutes(tmp_path: Path):
    db = Database(tmp_path / "resume_flow.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_provider": "qr_bridge",
            "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",
            "auto_resume_enabled": "true",
            "auto_resume_minutes": "30",
            "debounce_seconds": "0",
        }
    )

    contact = db.upsert_contact("whatsapp", "8801711000333", "Kamal")
    human_msg = db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        content="জি ভাই বলুন, আমি আছি।",
        status="sent",
    )
    db.set_contact_ai_paused(contact["id"], True)

    # 10 minutes ago -> should stay paused
    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (_iso_ago(10), human_msg["id"]))

    early_item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000333",
        sender_name="Kamal",
        external_msg_id="wamid.early.1",
        text="ধন্যবাদ ভাই",
    )
    mock_wa = AsyncMock(return_value=["wamid.out.1"])
    mock_llm = AsyncMock(
        return_value=llm_client.LLMResult(
            reply_text="আসসালামু আলাইকুম, আবার সাহায্য করতে প্রস্তুত।",
            tokens_used=18,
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
        asyncio.run(processor.process_inbound_message(db, early_item))
        assert mock_llm.await_count == 0
        assert db.get_contact(contact["id"])["ai_paused"] == 1

        # Push all prior messages back 35 minutes -> should auto-resume and reply immediately
        with db.connect() as conn:
            conn.execute("UPDATE messages SET created_at = ? WHERE contact_id = ?", (_iso_ago(35), contact["id"]))

        late_item = processor.InboundMessage(
            platform="whatsapp",
            sender_id="8801711000333",
            sender_name="Kamal",
            external_msg_id="wamid.late.2",
            text="আগামীকাল কি খোলা থাকবে?",
        )
        asyncio.run(processor.process_inbound_message(db, late_item))
        assert db.get_contact(contact["id"])["ai_paused"] == 0
        assert mock_llm.await_count == 1
        assert mock_wa.await_count == 1


def test_auto_resume_disabled_stays_paused_indefinitely(tmp_path: Path):
    db = Database(tmp_path / "resume_off.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_provider": "qr_bridge",
            "auto_resume_enabled": "false",
            "auto_resume_minutes": "30",
            "debounce_seconds": "0",
        }
    )
    contact = db.upsert_contact("whatsapp", "8801711000444", "Jamal")
    human_msg = db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        content="আমি পরে কল দিচ্ছি।",
        status="sent",
    )
    db.set_contact_ai_paused(contact["id"], True)
    with db.connect() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", (_iso_ago(120), human_msg["id"]))

    item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000444",
        sender_name="Jamal",
        external_msg_id="wamid.off.99",
        text="হ্যালো?",
    )
    mock_llm = AsyncMock()
    with (
        patch("app.processor.meta_client.send_whatsapp_text", new=AsyncMock()),
        patch("app.processor.meta_client.mark_whatsapp_read", new=AsyncMock()),
        patch("app.processor.llm_client.generate_ai_reply", new=mock_llm),
    ):
        asyncio.run(processor.process_inbound_message(db, item))
        assert mock_llm.await_count == 0
        assert db.get_contact(contact["id"])["ai_paused"] == 1


def test_auto_resume_ui_controls_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initAutoResumeSection()" in pjs
    assert "auto-resume-section" in pjs
    assert '"auto_resume_enabled"' in pjs
    assert '"auto_resume_minutes"' in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "resume_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Auto-Resume AI after Human Takeover" in resp.text
    assert "হিউম্যান টেকওভারের পর AI অটো-অন (Auto-Resume)" in resp.text
