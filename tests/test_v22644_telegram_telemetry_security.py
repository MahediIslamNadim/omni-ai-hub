"""Tests for v2.26.44 — Telegram AI Telemetry (/ai_stats), Security Audit (/security), Weekly Report (/weekly) & Cache Control (/cache_clear)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, reply_cache, telegram_commands
from app.database import Database
from app.main import create_app


def test_v22644_version_catalog_help_and_api(tmp_path: Path):
    assert __version__ == "2.26.44"
    cmds = [item["cmd"] for item in telegram_commands.get_command_catalog()]
    assert "/ai_stats [hours]" in cmds
    assert "/security [hours]" in cmds
    assert "/cache_clear" in cmds
    assert "/weekly" in cmds

    db = Database(tmp_path / "tg44_help.db")
    act, reply = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert act == "help"
    assert "/ai_stats" in reply
    assert "/security" in reply
    assert "/cache_clear" in reply
    assert "/weekly" in reply

    app = create_app(db_path=tmp_path / "tg44_api.db")
    client = TestClient(app)
    assert client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    ).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/ai_stats [hours]" in api_cmds
    assert "/security [hours]" in api_cmds
    assert "/cache_clear" in api_cmds
    assert "/weekly" in api_cmds


def test_telegram_ai_stats_and_cache_clear(tmp_path: Path):
    db = Database(tmp_path / "tg44_ai.db")
    reply_cache.faq_reply_cache.reset()

    # Put a cached FAQ reply
    reply_cache.faq_reply_cache.put(
        "key_test_1",
        reply_text="ক্লিনিক প্রতিদিন বিকাল ৩টা থেকে রাত ৯টা খোলা।",
        matched_kb_titles=["Clinic Hours"],
        model_used="test-model",
        tokens_used=120,
        ttl_seconds=600,
    )
    assert reply_cache.faq_reply_cache.get("key_test_1") is not None

    act_s, txt_s = asyncio.run(telegram_commands.handle_admin_command(db, "/ai_stats 48"))
    assert act_s == "ai_stats"
    assert "গত 48 ঘণ্টা" in txt_s
    assert "FAQ ক্যাশ: 1 এন্ট্রি" in txt_s
    assert "হিট: 1" in txt_s
    assert "আজকের কোটা:" in txt_s

    # Window clamping (999 -> 168)
    act_clamp, txt_clamp = asyncio.run(telegram_commands.handle_admin_command(db, "/ai_stats 999"))
    assert act_clamp == "ai_stats"
    assert "গত 168 ঘণ্টা" in txt_clamp

    # /cache_clear invalidates cached entries
    act_clr, txt_clr = asyncio.run(telegram_commands.handle_admin_command(db, "/cache_clear"))
    assert act_clr == "cache_clear"
    assert "1টি এন্ট্রি মুছে ফেলা হয়েছে" in txt_clr
    assert reply_cache.faq_reply_cache.snapshot()["active_entries"] == 0


def test_telegram_security_and_weekly_commands(tmp_path: Path):
    db = Database(tmp_path / "tg44_sec.db")
    db.add_webhook_log("whatsapp", "webhook_verify", 403, "Invalid verify token")
    db.add_webhook_log("whatsapp", "webhook_post", 500, "Upstream timeout")

    act_sec, txt_sec = asyncio.run(telegram_commands.handle_admin_command(db, "/security 12"))
    assert act_sec == "security"
    assert "[SECURITY & WEBHOOK AUDIT — গত 12 ঘণ্টা]" in txt_sec
    assert "401/403: 1" in txt_sec
    assert "5xx: 1" in txt_sec

    # /weekly returns Bengali 7-day executive report
    act_wk, txt_wk = asyncio.run(telegram_commands.handle_admin_command(db, "/weekly"))
    assert act_wk == "weekly"
    assert len(txt_wk) > 80
    assert "[WEEKLY GROWTH REPORT]" in txt_wk
