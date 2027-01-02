"""Tests for v2.26.49 — Abuse-Guard Token-Flood/Bot-Loop & Log-Shield Traceback/ANSI Hardening."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from app import __version__, abuse_guard, log_shield
from app.database import Database


def test_v22649_version_and_bd_bot_loop_and_flood_spam_guard(tmp_path: Path):
    assert __version__ >= "2.26.49"
    abuse_guard.abuse_guard_metrics.reset()

    # Expanded BD WhatsApp Business / Facebook Page auto-reply patterns
    assert abuse_guard.is_automated_bot_message("আপনার মেসেজের জন্য ধন্যবাদ, আমরা শীঘ্রই উত্তর দেব।") is True
    assert abuse_guard.is_automated_bot_message("Apnar message er jonno dhonnobad, amra shighroi jogajog korbo.") is True
    assert abuse_guard.is_automated_bot_message("We have received your message and will reply shortly.") is True
    assert abuse_guard.is_automated_bot_message("কাটখাল ক্লিনিক কবে খোলা থাকে?") is False

    # Oversized & repeated-character flood detection
    db = Database(tmp_path / "abuse49.db")
    contact = db.upsert_contact("whatsapp", "8801711999888", "Spammer")
    settings = {"abuse_guard_enabled": "true"}

    res_repeat = abuse_guard.evaluate_inbound_guard(
        db,
        contact_id=contact["id"],
        user_text="a" * 35,
        settings=settings,
    )
    assert res_repeat.allowed is False
    assert res_repeat.category == "flood_spam"
    assert res_repeat.notify_cooldown is False

    res_big = abuse_guard.evaluate_inbound_guard(
        db,
        contact_id=contact["id"],
        user_text="hello world " * 350,
        settings=settings,
    )
    assert res_big.allowed is False
    assert res_big.category == "flood_spam"

    # Zero-width obfuscated identical spam still gets blocked on 3rd repeat
    for msg in ("দাম কত?", "দাম\u200b কত?", "দাম\u200c কত?"):
        db.record_message(
            contact_id=contact["id"],
            platform="whatsapp",
            direction="inbound",
            sender_type="customer",
            content=msg,
        )
    res_dup = abuse_guard.evaluate_inbound_guard(
        db,
        contact_id=contact["id"],
        user_text="দাম কত?",
        settings=settings,
    )
    assert res_dup.allowed is False
    assert res_dup.category == "duplicate_spam"

    snap = abuse_guard.abuse_guard_metrics.snapshot()
    assert snap["blocked_count"] == 3
    assert snap["by_category"]["flood_spam"] == 2
    assert snap["by_category"]["duplicate_spam"] == 1


def test_log_shield_strips_ansi_escapes_and_redacts_live_exc_info():
    log_shield.log_shield_metrics.reset()
    flt = log_shield.SecretRedactingLogFilter()

    # 1. ANSI terminal-injection escape sequences stripped
    rec_ansi = logging.LogRecord(
        name="omni_ai_hub",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Untrusted input: \x1b[31mFAKE ERROR\x1b[0m",
        args=(),
        exc_info=None,
    )
    assert flt.filter(rec_ansi) is True
    assert "\x1b[" not in rec_ansi.msg
    assert "FAKE ERROR" in rec_ansi.msg

    # 2. Live exc_info traceback containing an API key is formatted & scrubbed
    exc_info = None
    try:
        raise RuntimeError("Upstream failed with Authorization: Bearer sk-live1234567890abcdefghijklmnop")
    except RuntimeError:
        exc_info = sys.exc_info()

    rec_exc = logging.LogRecord(
        name="omni_ai_hub",
        level=logging.ERROR,
        pathname=__file__,
        lineno=2,
        msg="LLM call crashed",
        args=(),
        exc_info=exc_info,
    )
    assert flt.filter(rec_exc) is True
    assert rec_exc.exc_info is None
    assert rec_exc.exc_text is not None
    assert "sk-live1234567890abcdefghijklmnop" not in rec_exc.exc_text
    assert log_shield.log_shield_metrics.snapshot()["records_redacted"] >= 2
