"""Tests for v2.26.36 — Telegram Remote Control v2 (Bulk Resume, Auto-Resume, Language & Price Call)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, telegram_commands
from app.database import Database
from app.main import create_app


def _make_admin_client(tmp_path: Path, name: str = "tg_v2.db") -> tuple[TestClient, Database]:
    app = create_app(db_path=tmp_path / name)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"})
    assert resp.status_code == 200
    return client, app.state.db


def test_v22636_version_status_and_paused_countdown(tmp_path: Path):
    assert __version__.startswith("2.26.")
    db = Database(tmp_path / "tg_status.db")
    db.update_settings(
        {
            "business_name": "Katkhal Clinic",
            "auto_resume_enabled": "true",
            "auto_resume_minutes": "30",
            "reply_language": "bn",
            "price_call_redirect_enabled": "true",
            "price_call_redirect_phone": "01743-945926",
            "welcome_message_enabled": "true",
        }
    )

    c1 = db.upsert_contact("whatsapp", "8801711111111", "Karim")
    db.set_contact_ai_paused(c1["id"], True)
    # Set last_message_at 10 mins ago -> ~20m remaining
    ten_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with db.connect() as conn:
        conn.execute("UPDATE contacts SET last_message_at = ? WHERE id = ?", (ten_min_ago, c1["id"]))

    act_st, txt_st = asyncio.run(telegram_commands.handle_admin_command(db, "/status"))
    assert act_st == "status"
    assert "Auto-Resume: ✅ 30m" in txt_st
    assert "Language: বাংলা (bn)" in txt_st
    assert "Price Call: ✅ 01743-945926" in txt_st
    assert "Welcome SMS: ✅ ON" in txt_st

    act_p, txt_p = asyncio.run(telegram_commands.handle_admin_command(db, "/paused"))
    assert act_p == "paused"
    assert "Karim" in txt_p
    assert "[Auto " in txt_p
    assert "/resume_all" in txt_p


def test_telegram_resume_all_auto_resume_lang_and_price_call(tmp_path: Path):
    db = Database(tmp_path / "tg_cmds.db")
    wa = db.upsert_contact("whatsapp", "8801711000201", "Rahim")
    fb = db.upsert_contact("messenger", "psid_55501", "Nadia")
    db.set_contact_ai_paused(wa["id"], True)
    db.set_contact_ai_paused(fb["id"], True)

    # 1. /resume_all whatsapp -> only WhatsApp resumed
    a1, t1 = asyncio.run(telegram_commands.handle_admin_command(db, "/resume_all whatsapp"))
    assert a1 == "resume_all"
    assert "1 জন" in t1
    assert db.get_contact(wa["id"])["ai_paused"] == 0
    assert db.get_contact(fb["id"])["ai_paused"] == 1

    # 2. /resume_all -> remaining Messenger resumed
    a2, t2 = asyncio.run(telegram_commands.handle_admin_command(db, "/resume_all"))
    assert a2 == "resume_all"
    assert "1 জন" in t2
    assert db.get_contact(fb["id"])["ai_paused"] == 0

    # 3. /resume_all invalid platform
    a_inv, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/resume_all telegram"))
    assert a_inv == "resume_all_invalid"

    # 4. /auto_resume 45 -> enables and sets 45m
    a_ar, t_ar = asyncio.run(telegram_commands.handle_admin_command(db, "/auto_resume 45"))
    assert a_ar == "auto_resume_set"
    assert "45" in t_ar
    assert db.get_all_settings(masked=False).get("auto_resume_enabled") == "true"
    assert db.get_all_settings(masked=False).get("auto_resume_minutes") == "45"

    # 5. /auto_resume off & invalid range
    a_ar_off, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/auto_resume off"))
    assert a_ar_off == "auto_resume_off"
    assert db.get_all_settings(masked=False).get("auto_resume_enabled") == "false"

    a_ar_bad, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/auto_resume 2"))
    assert a_ar_bad == "auto_resume_invalid"

    # 6. /lang en & /lang bn & invalid
    a_l1, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/lang en"))
    assert a_l1 == "lang_set"
    assert db.get_all_settings(masked=False).get("reply_language") == "en"

    a_l2, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/lang bn"))
    assert a_l2 == "lang_set"
    assert db.get_all_settings(masked=False).get("reply_language") == "bn"

    a_lbad, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/lang fr"))
    assert a_lbad == "lang_invalid"

    # 7. /price_call off, on, and phone update
    a_p1, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/price_call off"))
    assert a_p1 == "price_call_off"
    assert db.get_all_settings(masked=False).get("price_call_redirect_enabled") == "false"

    a_p2, t_p2 = asyncio.run(telegram_commands.handle_admin_command(db, "/price_call 01743-945926"))
    assert a_p2 == "price_call_phone"
    assert "01743-945926" in t_p2
    assert db.get_all_settings(masked=False).get("price_call_redirect_enabled") == "true"
    assert db.get_all_settings(masked=False).get("price_call_redirect_phone") == "01743-945926"


def test_telegram_commands_api_and_ui_strict_csp(tmp_path: Path):
    client, db = _make_admin_client(tmp_path, "tg_api.db")
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    data = r.json()
    assert data["enabled"] is True
    cmds = [item["cmd"] for item in data["commands"]]
    assert "/resume_all [whatsapp|messenger]" in cmds
    assert "/auto_resume <min|on|off>" in cmds
    assert "/lang <bn|en|auto>" in cmds
    assert "/price_call <on|off|phone>" in cmds

    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initTelegramCommandsCheatSheet()" in pjs
    assert "telegram-commands-cheatsheet" in pjs
    assert "টেলিগ্রাম রিমোট অ্যাডমিন কমান্ড তালিকা" in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs
