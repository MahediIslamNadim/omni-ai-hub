"""Tests for v2.26.40 — Telegram Remote Lead Status (/lead) & Direct Customer Reply (/reply)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import __version__, meta_client, telegram_commands
from app.database import Database
from app.main import create_app


def test_v22640_version_catalog_help_and_api(tmp_path: Path):
    assert __version__ == "2.26.40"
    catalog = telegram_commands.get_command_catalog()
    cmds = [item["cmd"] for item in catalog]
    assert "/lead <id> <status> [note]" in cmds
    assert "/reply <contact_id> <msg>" in cmds

    db = Database(tmp_path / "tg40_help.db")
    act, reply = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert act == "help"
    assert "/lead" in reply
    assert "/reply" in reply

    app = create_app(db_path=tmp_path / "tg40_api.db")
    client = TestClient(app)
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"}).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/lead <id> <status> [note]" in api_cmds
    assert "/reply <contact_id> <msg>" in api_cmds


def test_telegram_lead_status_update_and_validation(tmp_path: Path):
    db = Database(tmp_path / "tg40_lead.db")
    c = db.upsert_contact("whatsapp", "8801711009988", "Kamal")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        customer_name="Kamal",
        phone="01711009988",
        address="Kishoreganj",
        product="Device Circumcision",
        notes="",
        lead_type="booking",
    )
    lid = int(lead["id"])

    # /leads includes /lead update hint
    act_list, txt_list = asyncio.run(telegram_commands.handle_admin_command(db, "/leads"))
    assert act_list == "leads"
    assert "/lead <id>" in txt_list

    # Invalid format
    act_bad, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/lead"))
    assert act_bad == "lead_invalid"

    # Invalid status
    act_st, txt_st = asyncio.run(telegram_commands.handle_admin_command(db, f"/lead {lid} bogus"))
    assert act_st == "lead_invalid_status"
    assert "confirmed" in txt_st

    # Missing lead
    act_nf, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/lead 9999 confirmed"))
    assert act_nf == "lead_not_found"

    # Valid update with note
    act_ok, txt_ok = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/lead {lid} confirmed শুক্রবার বিকাল ৪টা")
    )
    assert act_ok == "lead_updated"
    assert f"Lead #{lid}" in txt_ok
    assert "confirmed" in txt_ok
    assert "শুক্রবার বিকাল ৪টা" in txt_ok

    refreshed = db.list_leads(limit=5)[0]
    assert refreshed["status"] == "confirmed"
    assert refreshed["notes"] == "শুক্রবার বিকাল ৪টা"

    # Status update without overwriting existing note
    act_done, _ = asyncio.run(telegram_commands.handle_admin_command(db, f"/lead {lid} completed"))
    assert act_done == "lead_updated"
    refreshed2 = db.list_leads(limit=5)[0]
    assert refreshed2["status"] == "completed"
    assert refreshed2["notes"] == "শুক্রবার বিকাল ৪টা"

    logs = db.list_webhook_logs(limit=10)
    assert any(l.get("event_type") == "telegram_cmd_lead_update" for l in logs)


def test_telegram_direct_reply_whatsapp_messenger_and_failure_scrub(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "tg40_reply.db")
    wa = db.upsert_contact("whatsapp", "8801712345678", "Rahim")
    fb = db.upsert_contact("messenger", "psid_112233", "Tania")

    # Invalid format & missing contact
    act_bad, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/reply 1"))
    assert act_bad == "reply_invalid"
    act_nf, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/reply 9999 Hello"))
    assert act_nf == "reply_not_found"

    wa_mock = AsyncMock(return_value=["wamid.direct1"])
    fb_mock = AsyncMock(return_value=["mid.direct1"])
    monkeypatch.setattr(meta_client, "send_whatsapp_text", wa_mock)
    monkeypatch.setattr(meta_client, "send_messenger_text", fb_mock)

    # WhatsApp direct reply -> records human message + pauses AI
    act_wa, txt_wa = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/reply {wa['id']} আসসালামু আলাইকুম, আপনার সিরিয়াল কনফার্ম।")
    )
    assert act_wa == "reply_sent"
    assert "WHATSAPP" in txt_wa
    assert f"/resume {wa['id']}" in txt_wa
    assert db.get_contact(wa["id"])["ai_paused"] == 1
    wa_msgs = db.get_contact_messages(wa["id"], limit=5)
    assert len(wa_msgs) == 1
    assert wa_msgs[0]["sender_type"] == "human"
    assert wa_msgs[0]["status"] == "sent"

    # Messenger direct reply
    act_fb, txt_fb = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/reply {fb['id']} Hello Tania, please call us.")
    )
    assert act_fb == "reply_sent"
    assert "MESSENGER" in txt_fb
    assert db.get_contact(fb["id"])["ai_paused"] == 1

    # Delivery failure -> records failed outbound message + scrubs secret token in Telegram reply
    wa_fail = AsyncMock(side_effect=RuntimeError("HTTP 401 Bearer EAAverySecretToken9876543210"))
    monkeypatch.setattr(meta_client, "send_whatsapp_text", wa_fail)
    act_err, txt_err = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/reply {wa['id']} Retry test")
    )
    assert act_err == "reply_failed"
    assert "EAAverySecretToken9876543210" not in txt_err
    assert "[REDACTED]" in txt_err
    assert "/retry_failed" in txt_err

    failed_rows = db.list_failed_messages(limit=10)
    assert len(failed_rows) == 1
    assert failed_rows[0]["content"] == "Retry test"

    logs = db.list_webhook_logs(limit=10)
    assert any(l.get("event_type") == "telegram_cmd_reply" for l in logs)
