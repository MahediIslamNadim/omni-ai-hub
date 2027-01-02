"""Tests for v2.26.42 — Unified CRM Search Engine & Telegram /search, /canned, /reply /shortcut."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, meta_client, search_engine, telegram_commands
from app.database import Database
from app.main import create_app


def _seed_crm_data(db: Database) -> dict[str, int]:
    wa = db.upsert_contact("whatsapp", "8801711998877", "Tariqul Islam")
    db.update_contact_tags(wa["id"], "VIP,Katkhal")
    db.update_contact_notes(wa["id"], "Asked about painless device circumcision")

    fb = db.upsert_contact("messenger", "psid_990011", "Rafiqul Hasan")
    db.update_contact_tags(fb["id"], "Inquiry")

    db.record_message(
        contact_id=wa["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="আসসালামু আলাইকুম, কাটখাল ক্লিনিকে শুক্রবার সিরিয়াল পাওয়া যাবে?",
        status="received",
    )
    db.record_message(
        contact_id=fb["id"],
        platform="messenger",
        direction="inbound",
        sender_type="customer",
        content="Hello, I want to know 100% safe recovery_time details.",
        status="received",
    )

    lead, _ = db.upsert_captured_lead(
        contact_id=wa["id"],
        platform="whatsapp",
        lead_type="order",
        customer_name="Tariqul Islam",
        phone="01711998877",
        address="Mithamain, Kishoreganj",
        product="Device Circumcision",
        notes="Friday afternoon slot",
    )

    kb = db.create_kb(
        title="Clinic Location & Friday Hours",
        category="Clinic",
        keywords="katkhal,mithamain,friday,address",
        content="Katkhal Device Cosmetic Circumcision Center is open Friday 3 PM to 9 PM in Mithamain.",
        enabled=True,
    )

    canned = db.create_canned_reply(
        shortcut="location",
        title="Katkhal Clinic Address",
        content="আমাদের ঠিকানা: কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ।",
        category="Clinic",
    )

    return {
        "wa_id": wa["id"],
        "fb_id": fb["id"],
        "lead_id": lead["id"],
        "kb_id": kb["id"],
        "canned_id": canned["id"],
    }


def test_unified_search_core_and_edge_cases(tmp_path: Path):
    assert __version__ == "2.26.42"
    db = Database(tmp_path / "search_unit.db")
    ids = _seed_crm_data(db)

    # Empty / too-short queries return zero results cleanly
    short = search_engine.unified_search(db, "a")
    assert short["total"] == 0
    assert short["min_length"] == 2
    assert short["counts"] == {
        "contacts": 0,
        "leads": 0,
        "kb": 0,
        "canned_replies": 0,
        "messages": 0,
    }

    # Cross-entity search ("Katkhal" matches contact tag, KB, canned reply)
    res = search_engine.unified_search(db, "Katkhal", limit=5)
    assert res["counts"]["contacts"] == 1
    assert res["results"]["contacts"][0]["id"] == ids["wa_id"]
    assert res["counts"]["kb"] == 1
    assert res["results"]["kb"][0]["id"] == ids["kb_id"]
    assert res["counts"]["canned_replies"] == 1
    assert res["results"]["canned_replies"][0]["shortcut"] == "location"
    assert res["total"] == sum(res["counts"].values())

    # Bengali Unicode search across messages & canned replies
    bn = search_engine.unified_search(db, "কাটখাল", limit=5)
    assert bn["counts"]["messages"] == 1
    assert bn["results"]["messages"][0]["contact_id"] == ids["wa_id"]
    assert bn["counts"]["canned_replies"] == 1

    # include_messages=False skips message history
    no_msg = search_engine.unified_search(db, "কাটখাল", include_messages=False)
    assert no_msg["counts"]["messages"] == 0
    assert no_msg["counts"]["canned_replies"] == 1

    # SQLite LIKE wildcard escaping (% and _ treated as literals, not wildcards)
    wild_pct = search_engine.unified_search(db, "%%")
    assert wild_pct["total"] == 0
    literal_pct = search_engine.unified_search(db, "100%")
    assert literal_pct["counts"]["messages"] == 1
    assert literal_pct["results"]["messages"][0]["contact_id"] == ids["fb_id"]
    literal_under = search_engine.unified_search(db, "recovery_time")
    assert literal_under["counts"]["messages"] == 1

    # Snippet centering on long text
    long_text = ("A" * 80) + " TARGET_TOKEN " + ("B" * 80)
    snippet = search_engine._extract_snippet(long_text, "TARGET_TOKEN", max_len=60)
    assert "TARGET_TOKEN" in snippet
    assert snippet.startswith("…") and snippet.endswith("…")


def test_telegram_search_canned_and_reply_shortcut(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "tg42.db")

    # Catalog & /help expose new commands
    cmds = [item["cmd"] for item in telegram_commands.get_command_catalog()]
    assert "/search <query>" in cmds
    assert "/canned [query]" in cmds
    assert "/reply <contact_id> <msg>" in cmds

    act_help, help_txt = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert act_help == "help"
    assert "/search" in help_txt
    assert "/canned" in help_txt

    # /canned when empty
    act_c0, txt_c0 = asyncio.run(telegram_commands.handle_admin_command(db, "/canned"))
    assert act_c0 == "canned"
    assert "কোনো কুইক রিপ্লাই সেভ করা নেই" in txt_c0

    # Seed CRM data
    ids = _seed_crm_data(db)

    # /search validation & empty & multi-entity match
    act_inv, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/search a"))
    assert act_inv == "search_invalid"

    act_none, txt_none = asyncio.run(telegram_commands.handle_admin_command(db, "/search zzz_missing"))
    assert act_none == "search"
    assert "কিছু পাওয়া যায়নি" in txt_none

    act_s, txt_s = asyncio.run(telegram_commands.handle_admin_command(db, "/search Tariqul"))
    assert act_s == "search"
    assert "👤 কন্টাক্ট:" in txt_s
    assert "📋 লিড / অর্ডার:" in txt_s
    assert "Tariqul Islam" in txt_s

    act_s_bn, txt_s_bn = asyncio.run(telegram_commands.handle_admin_command(db, "/search কাটখাল"))
    assert act_s_bn == "search"
    assert "💬 মেসেজ হিস্ট্রি:" in txt_s_bn
    assert "⚡ কুইক রিপ্লাই:" in txt_s_bn
    assert "/location" in txt_s_bn

    # /canned list & filtered search
    act_c1, txt_c1 = asyncio.run(telegram_commands.handle_admin_command(db, "/canned"))
    assert act_c1 == "canned"
    assert "/location" in txt_c1
    assert "Katkhal Clinic Address" in txt_c1

    act_c2, txt_c2 = asyncio.run(telegram_commands.handle_admin_command(db, "/canned nonexistent"))
    assert act_c2 == "canned"
    assert "পাওয়া যায়নি" in txt_c2

    # /reply with unknown shortcut
    act_bad_sc, txt_bad_sc = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/reply {ids['wa_id']} /unknown_sc")
    )
    assert act_bad_sc == "reply_shortcut_not_found"
    assert "/canned" in txt_bad_sc

    # /reply with valid /location shortcut expands content & increments usage_count
    sent_payloads: list[str] = []

    async def _fake_wa_send(**kwargs):
        sent_payloads.append(kwargs["text"])
        return ["wamid.canned.1"]

    monkeypatch.setattr(meta_client, "send_whatsapp_text", _fake_wa_send)

    act_ok, txt_ok = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/reply {ids['wa_id']} /location")
    )
    assert act_ok == "reply_sent"
    assert "/location" in txt_ok
    assert sent_payloads == ["আমাদের ঠিকানা: কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ।"]

    # Usage count incremented and contact AI paused
    updated_canned = db.list_canned_replies(search="location")[0]
    assert updated_canned["usage_count"] == 1
    assert db.get_contact(ids["wa_id"])["ai_paused"] == 1

    # Verify /api/telegram/commands exposes new commands
    app = create_app(db_path=tmp_path / "tg42_api.db")
    client = TestClient(app)
    assert client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    ).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/search <query>" in api_cmds
    assert "/canned [query]" in api_cmds
