"""Tests for v2.26.32 — AI Reply Language Lock (Auto / Always Bengali / Always English)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import __version__, llm_client
from app.database import DEFAULT_SETTINGS, Database
from app.main import create_app


def test_v22632_version_and_default_settings(tmp_path: Path):
    assert __version__.startswith("2.26.")
    assert DEFAULT_SETTINGS["reply_language"] == "auto"

    db = Database(tmp_path / "lang_settings.db")
    db.update_settings({"reply_language": "bn"})
    assert db.get_all_settings()["reply_language"] == "bn"


def test_build_reply_language_directive_and_system_prompt():
    assert llm_client.build_reply_language_directive("auto") == ""
    assert llm_client.build_reply_language_directive("") == ""
    assert llm_client.build_reply_language_directive("unknown") == ""

    bn_dir = llm_client.build_reply_language_directive("bn")
    assert "Bengali" in bn_dir
    assert "বাংলা" in bn_dir

    en_dir = llm_client.build_reply_language_directive("en")
    assert "English" in en_dir

    prompt_bn = llm_client.build_system_prompt("Be helpful.", "Katkhal Center", [], reply_language="bn")
    assert "STRICT REPLY LANGUAGE RULE" in prompt_bn
    assert "বাংলা" in prompt_bn

    prompt_auto = llm_client.build_system_prompt("Be helpful.", "Katkhal Center", [], reply_language="auto")
    assert "STRICT REPLY LANGUAGE RULE" not in prompt_auto


def test_generate_ai_reply_injects_bengali_lock_into_llm_payload():
    captured_messages: list[dict] = []

    async def fake_post_chat(**kwargs):
        captured_messages.clear()
        captured_messages.extend(kwargs["messages"])
        return ("আসসালামু আলাইকুম! আমাদের ঠিকানা কাটখাল নতুন বাজার।", 22)

    settings = {
        "business_name": "Katkhal Center",
        "system_prompt": "Reply politely.",
        "reply_language": "bn",
        "llm_base_url": "https://api.example.com/v1",
        "llm_api_key": "test-key",
        "llm_model": "test-model",
        "reply_cache_enabled": "false",
    }

    with patch("app.llm_client._call_openai_compatible", new=AsyncMock(side_effect=fake_post_chat)):
        res = asyncio.run(
            llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[],
                history=[],
                user_message="Where is your clinic?",
            )
        )
    assert "কাটখাল" in res.reply_text
    assert captured_messages and captured_messages[0]["role"] == "system"
    assert "STRICT REPLY LANGUAGE RULE" in captured_messages[0]["content"]
    assert "বাংলা" in captured_messages[0]["content"]


def test_reply_language_ui_controls_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initReplyLanguageSection()" in pjs
    assert "reply-language-section" in pjs
    assert '"reply_language"' in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "lang_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "AI Reply Language Lock" in resp.text
    assert "সব সময় বাংলা (Always Bengali)" in resp.text
