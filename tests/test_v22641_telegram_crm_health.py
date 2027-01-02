"""Tests for v2.26.41 — Telegram Remote CRM Lookup (/find, /chat) & Live VPS Health (/health)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, telegram_commands
from app.database import Database
from app.main import create_app


def test_v22641_version_catalog_help_and_api(tmp_path: Path):
    assert __version__ >= "2.26.41"
    catalog = telegram_commands.get_command_catalog()
    cmds = [item["cmd"] for item in catalog]
    assert "/find <name|phone>" in cmds
    assert "/chat <contact_id>" in cmds
    assert "/health" in cmds

    db = Database(tmp_path / "tg41_help.db")
    act, reply = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert act == "help"
    assert "/find" in reply
    assert "/chat" in reply
    assert "/health" in reply

    app = create_app(db_path=tmp_path / "tg41_api.db")
    client = TestClient(app)
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"}).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/find <name|phone>" in api_cmds
    assert "/chat <contact_id>" in api_cmds
    assert "/health" in api_cmds


def test_telegram_find_and_chat_transcript(tmp_path: Path):
    db = Database(tmp_path / "tg41_crm.db")

    # /find validation & empty result
    act_short, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/find a"))
    assert act_short == "find_invalid"
    act_none, txt_none = asyncio.run(telegram_commands.handle_admin_command(db, "/find nobody"))
    assert act_none == "find"
    assert "কোনো কাস্টমার পাওয়া যায়নি" in txt_none

    # Seed contacts + messages
    wa = db.upsert_contact("whatsapp", "8801711556677", "Tariqul Islam")
    db.update_contact_tags(wa["id"], "VIP,Booking")
    db.update_contact_notes(wa["id"], "Prefers Friday afternoon slot")
    db.record_message(
        contact_id=wa["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="আসসালামু আলাইকুম, শুক্রবার খোলা আছে?",
        status="received",
    )
    db.record_message(
        contact_id=wa["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="ওয়ালাইকুম আসসালাম, হ্যাঁ শুক্রবার বিকাল ৩টা থেকে খোলা থাকে।",
        status="sent",
    )
    db.record_message(
        contact_id=wa["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        content="আপনার সিরিয়াল কনফার্ম করেছি।",
        status="failed",
        error_detail="temp_error",
    )

    # /find by name and by phone substring
    act_find, txt_find = asyncio.run(telegram_commands.handle_admin_command(db, "/find Tariqul"))
    assert act_find == "find"
    assert f"#{wa['id']}" in txt_find
    assert "Tariqul Islam" in txt_find
    assert "WHATSAPP" in txt_find
    assert "/chat <id>" in txt_find

    act_phone, txt_phone = asyncio.run(telegram_commands.handle_admin_command(db, "/find 556677"))
    assert act_phone == "find"
    assert "Tariqul Islam" in txt_phone

    # /chat invalid & missing contact
    act_cbad, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/chat abc"))
    assert act_cbad == "chat_invalid"
    act_cnf, txt_cnf = asyncio.run(telegram_commands.handle_admin_command(db, "/chat 9999"))
    assert act_cnf == "chat"
    assert "খুঁজে পাওয়া যায়নি" in txt_cnf

    # /chat valid transcript with tags, notes, sender icons, and failed badge
    act_chat, txt_chat = asyncio.run(telegram_commands.handle_admin_command(db, f"/chat {wa['id']}"))
    assert act_chat == "chat"
    assert "Tariqul Islam" in txt_chat
    assert "VIP,Booking" in txt_chat
    assert "Prefers Friday afternoon slot" in txt_chat
    assert "👤 কাস্টমার:" in txt_chat
    assert "🤖 AI:" in txt_chat
    assert "👨‍⚕️ অ্যাডমিন:" in txt_chat
    assert "[❌ failed]" in txt_chat
    assert f"/reply {wa['id']}" in txt_chat


def test_telegram_health_command(tmp_path: Path):
    db = Database(tmp_path / "tg41_health.db")
    act, txt = asyncio.run(telegram_commands.handle_admin_command(db, "/health"))
    assert act == "health"
    assert "[VPS HEALTH]" in txt
    assert "SQLite:" in txt
    assert "DB:" in txt
    assert "ব্যাকআপ:" in txt
    assert "গত ৬০ মি. ব্যর্থ আউটবাউন্ড:" in txt
