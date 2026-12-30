"""Pytest suite for OmniAI Hub v2.3.0 — Automatic Failed-Outbound Delivery Recovery Queue."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, retry_queue
from app.database import Database
from scripts.run_v2_automations import run_cycle


def test_version_is_2_3_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 3, 0)


def test_auto_retry_recovers_transient_whatsapp_failure(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "retry_ok.db"))
    db.update_settings({"ai_master_enabled": "true", "auto_retry_enabled": "true"})
    c = db.upsert_contact("whatsapp", "8801711555666", "Mizan")
    failed = db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="আসসালামু আলাইকুম, আমাদের কাটখাল সেন্টার প্রতিদিন খোলা থাকে।",
        status="failed",
        error_detail="HTTP 503 temporary timeout",
    )

    with patch("app.retry_queue.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_rec_1"])) as mock_send:
        stats = asyncio.run(retry_queue.process_failed_outbound_retries(db))
        assert stats["recovered"] == 1
        assert mock_send.await_count == 1

    # Verify DB message status flipped to sent
    msgs = db.get_contact_messages(c["id"], limit=5)
    assert msgs[-1]["id"] == failed["id"]
    assert msgs[-1]["status"] == "sent"
    assert msgs[-1]["external_msg_id"] == "wa_rec_1"


def test_auto_retry_skips_superseded_paused_and_permanent_errors(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "retry_guards.db"))
    db.update_settings({"ai_master_enabled": "true", "auto_retry_enabled": "true"})

    # 1. Superseded by a newer customer message
    c1 = db.upsert_contact("whatsapp", "8801711000101", "SupersededUser")
    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="Old failed reply",
        status="failed",
        error_detail="502 Bad Gateway",
    )
    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="newer_1",
        content="আরেকটা প্রশ্ন",
    )

    # 2. Paused contact (Human takeover active)
    c2 = db.upsert_contact("whatsapp", "8801711000102", "PausedUser")
    db.set_contact_ai_paused(c2["id"], True)
    db.record_message(
        contact_id=c2["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="Paused failed reply",
        status="failed",
        error_detail="502 Bad Gateway",
    )

    # 3. Permanent auth error (401 / Invalid OAuth)
    c3 = db.upsert_contact("messenger", "psid_401", "AuthErrUser")
    db.record_message(
        contact_id=c3["id"],
        platform="messenger",
        direction="outbound",
        sender_type="ai",
        content="Auth failed reply",
        status="failed",
        error_detail="HTTP 401 Invalid OAuth access token",
    )

    with (
        patch("app.retry_queue.meta_client.send_whatsapp_text", new=AsyncMock()) as mock_wa,
        patch("app.retry_queue.meta_client.send_messenger_text", new=AsyncMock()) as mock_fb,
    ):
        stats = asyncio.run(retry_queue.process_failed_outbound_retries(db))
        assert stats["recovered"] == 0
        assert stats["skipped"] == 2
        assert stats["exhausted"] == 1
        assert mock_wa.await_count == 0
        assert mock_fb.await_count == 0


def test_auto_retry_exponential_backoff_and_exhaustion(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "retry_backoff.db"))
    db.update_settings({"ai_master_enabled": "true", "auto_retry_enabled": "true", "auto_retry_max_attempts": "2"})
    c = db.upsert_contact("messenger", "psid_backoff", "Tarek")
    db.record_message(
        contact_id=c["id"],
        platform="messenger",
        direction="outbound",
        sender_type="ai",
        content="Retry me please",
        status="failed",
        error_detail="503 Service Unavailable",
    )

    t0 = datetime.now(timezone.utc)
    with patch("app.retry_queue.meta_client.send_messenger_text", new=AsyncMock(side_effect=RuntimeError("503 down"))):
        # Attempt 1 fails -> deferred for 2 minutes
        s1 = asyncio.run(retry_queue.process_failed_outbound_retries(db, now_utc=t0))
        assert s1["deferred"] == 1
        assert s1["exhausted"] == 0

        # 30 seconds later -> still deferred (backoff respected)
        s2 = asyncio.run(retry_queue.process_failed_outbound_retries(db, now_utc=t0 + timedelta(seconds=30)))
        assert s2["deferred"] == 1
        assert s2["exhausted"] == 0

        # 5 minutes later -> Attempt 2 fails -> exhausted (max_attempts=2)
        s3 = asyncio.run(retry_queue.process_failed_outbound_retries(db, now_utc=t0 + timedelta(minutes=5)))
        assert s3["exhausted"] == 1


def test_run_cycle_includes_failed_retry_recovery(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "cycle_retry.db"))
    db.update_settings({"ai_master_enabled": "true", "auto_retry_enabled": "true"})
    c = db.upsert_contact("whatsapp", "8801711444555", "Rasel")
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="Recovered via cycle",
        status="failed",
        error_detail="502 temporary",
    )
    with patch("app.retry_queue.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wa_ok_99"])):
        report = asyncio.run(
            run_cycle(db, do_sync_memory=False, do_retry_failed=True, do_followups=False, do_digest=False)
        )
    assert report["failed_retries"]["recovered"] == 1
