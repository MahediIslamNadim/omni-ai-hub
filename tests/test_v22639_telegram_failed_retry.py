"""Tests for v2.26.39 — Telegram Remote Failed-Message Recovery (/failed & /retry_failed) + Shared Bulk Retry Engine."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import __version__, delivery_dlq_audit, meta_client, telegram_commands
from app.database import Database
from app.main import create_app


def _insert_failed(db: Database, contact_id: int, platform: str, content: str, err: str = "network_timeout") -> int:
    msg = db.record_message(
        contact_id=contact_id,
        platform=platform,
        direction="outbound",
        sender_type="ai",
        content=content,
        status="failed",
        error_detail=err,
    )
    return int(msg["id"])


def test_v22639_version_catalog_and_help(tmp_path: Path):
    assert __version__ >= "2.26.39"
    catalog = telegram_commands.get_command_catalog()
    cmds = [item["cmd"] for item in catalog]
    assert "/failed" in cmds
    assert "/retry_failed [whatsapp|messenger]" in cmds

    db = Database(tmp_path / "tg_help.db")
    action, reply = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert action == "help"
    assert "/failed" in reply
    assert "/retry_failed" in reply

    # Also verify /api/telegram/commands returns the new commands
    app = create_app(db_path=tmp_path / "tg_api.db")
    client = TestClient(app)
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"}).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/failed" in api_cmds
    assert "/retry_failed [whatsapp|messenger]" in api_cmds


def test_telegram_failed_list_sanitizes_secrets_and_shows_breakdown(tmp_path: Path):
    db = Database(tmp_path / "tg_failed.db")

    # Empty state
    act_empty, txt_empty = asyncio.run(telegram_commands.handle_admin_command(db, "/failed"))
    assert act_empty == "failed"
    assert "কোনো ব্যর্থ আউটবাউন্ড মেসেজ নেই" in txt_empty

    wa = db.upsert_contact("whatsapp", "8801711223344", "Rafiq")
    fb = db.upsert_contact("messenger", "psid_554433", "Sumi")
    _insert_failed(db, wa["id"], "whatsapp", "অ্যাপয়েন্টমেন্ট কনফার্ম", err="Bearer EAAsuperSecretToken1234567890 failed")
    _insert_failed(db, fb["id"], "messenger", "লোকেশন ম্যাপ লিংক", err="503 Service Unavailable")

    act, txt = asyncio.run(telegram_commands.handle_admin_command(db, "/failed"))
    assert act == "failed"
    assert "মোট 2টি" in txt
    assert "WhatsApp: 1 | Messenger: 1" in txt
    assert "Rafiq" in txt
    assert "Sumi" in txt
    assert "EAAsuperSecretToken1234567890" not in txt
    assert "[REDACTED]" in txt
    assert "/retry_failed" in txt

    # /status should also surface total failed count and /retry_failed hint
    act_st, txt_st = asyncio.run(telegram_commands.handle_admin_command(db, "/status"))
    assert act_st == "status"
    assert "ব্যর্থ আউটবাউন্ড (আজ / মোট):" in txt_st
    assert "/retry_failed" in txt_st


def test_telegram_retry_failed_filters_validation_and_audit(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "tg_retry.db")
    wa = db.upsert_contact("whatsapp", "8801799001122", "Hasan")
    fb = db.upsert_contact("messenger", "psid_778899", "Mina")

    m_wa = _insert_failed(db, wa["id"], "whatsapp", "WA retry msg")
    m_fb = _insert_failed(db, fb["id"], "messenger", "FB retry msg")

    # Invalid platform rejected cleanly
    act_bad, txt_bad = asyncio.run(telegram_commands.handle_admin_command(db, "/retry_failed instagram"))
    assert act_bad == "retry_failed_invalid"
    assert "/retry_failed whatsapp" in txt_bad

    wa_mock = AsyncMock(return_value=["wamid.tg_ok"])
    fb_mock = AsyncMock(return_value=["mid.tg_ok"])
    monkeypatch.setattr(meta_client, "send_whatsapp_text", wa_mock)
    monkeypatch.setattr(meta_client, "send_messenger_text", fb_mock)

    # Retry only WhatsApp
    act_wa, txt_wa = asyncio.run(telegram_commands.handle_admin_command(db, "/retry_failed whatsapp"))
    assert act_wa == "retry_failed"
    assert "WHATSAPP" in txt_wa
    assert "চেষ্টা: 1 | সফল: 1 | ব্যর্থ: 0" in txt_wa
    assert "বাকি (মোট): 1টি" in txt_wa
    assert db.get_message(m_wa)["status"] == "sent"
    assert db.get_message(m_fb)["status"] == "failed"

    # Retry remaining (all platforms)
    act_all, txt_all = asyncio.run(telegram_commands.handle_admin_command(db, "/retry_failed"))
    assert act_all == "retry_failed"
    assert "সফল: 1 | ব্যর্থ: 0" in txt_all
    assert "বাকি (মোট): 0টি" in txt_all
    assert db.get_message(m_fb)["status"] == "sent"

    # Now queue is empty
    act_zero, txt_zero = asyncio.run(telegram_commands.handle_admin_command(db, "/retry_failed"))
    assert act_zero == "retry_failed"
    assert "কোনো ব্যর্থ আউটবাউন্ড মেসেজ নেই" in txt_zero

    # Audit log recorded
    logs = db.list_webhook_logs(limit=10)
    assert any(l.get("event_type") == "telegram_cmd_retry_failed" for l in logs)


def test_shared_retry_failed_messages_batch_validation(tmp_path: Path):
    db = Database(tmp_path / "dlq_batch.db")
    try:
        asyncio.run(delivery_dlq_audit.retry_failed_messages_batch(db, platform="sms"))
        raise AssertionError("Expected ValueError for unsupported platform")
    except ValueError as exc:
        assert "whatsapp" in str(exc).lower()
