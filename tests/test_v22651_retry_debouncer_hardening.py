"""Tests for v2.26.51 — Outbound Retry Queue Meta Error Classification & Secret-Safe Tracker + Debouncer Max-Wait/Dedup/Telemetry."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, retry_queue
from app.database import Database
from app.debouncer import MessageDebouncer
from app.processor import InboundMessage


def _msg(sender: str, text: str, idx: int) -> InboundMessage:
    return InboundMessage(
        platform="whatsapp",
        sender_id=sender,
        sender_name="Test Patient",
        external_msg_id=f"wamid.v51.{idx}",
        text=text,
    )


def test_v22651_version_and_meta_error_classification():
    assert __version__ == "2.26.51"

    assert retry_queue.classify_delivery_error("Meta error 131047: Re-engagement message required") == "permanent_window_expired"
    assert retry_queue.classify_delivery_error("(#10) This message is sent outside of allowed window (2018278)") == "permanent_window_expired"
    assert retry_queue.classify_delivery_error("OAuthException code\": 190 Session has expired") == "permanent_auth"
    assert retry_queue.classify_delivery_error("WhatsApp 131026: Message undeliverable") == "permanent_recipient"
    assert retry_queue.classify_delivery_error("HTTP 429 pair rate limit 131056") == "rate_limited"
    assert retry_queue.classify_delivery_error("HTTP 503 Service Unavailable") == "transient"

    assert retry_queue.is_permanent_delivery_error("131047 Re-engagement message") is True
    assert retry_queue.is_permanent_delivery_error("131026 Message undeliverable") is True
    assert retry_queue.is_permanent_delivery_error("HTTP 429 rate limit") is False
    assert retry_queue.is_permanent_delivery_error("Connection reset by peer") is False


def test_v22651_retry_queue_redacts_secrets_and_rate_limit_backoff_and_summary(tmp_path: Path):
    db = Database(str(tmp_path / "retry51.db"))
    db.update_settings({"ai_master_enabled": "true", "auto_retry_enabled": "true", "auto_retry_max_attempts": "3"})

    c1 = db.upsert_contact("whatsapp", "8801711888111", "WindowExpired")
    db.record_message(
        contact_id=c1["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="Follow-up reply",
        status="failed",
        error_detail="Meta 131047: more than 24 hours have passed (?access_token=EAAsecretToken1234567890abcd)",
    )

    c2 = db.upsert_contact("whatsapp", "8801711888222", "RateLimited")
    db.record_message(
        contact_id=c2["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="Rate limited reply",
        status="failed",
        error_detail="503 transient",
    )

    t0 = datetime.now(timezone.utc)
    secret_err = RuntimeError("HTTP 429 Too Many Requests: https://graph.facebook.com/v21.0/msg?access_token=EAAabcdef1234567890XYZ123")
    with patch("app.retry_queue.meta_client.send_whatsapp_text", new=AsyncMock(side_effect=secret_err)):
        res = asyncio.run(retry_queue.process_failed_outbound_retries(db, now_utc=t0))

    assert res["exhausted"] == 1
    assert res["deferred"] == 1

    # Verify stored tracker errors never leak access tokens & rate_limited deferred >= 5 min
    with db.connect() as conn:
        rows = conn.execute("SELECT status, next_retry_at, last_error FROM outbound_retry_tracker ORDER BY message_id ASC").fetchall()
    assert len(rows) == 2
    assert "EAAsecretToken1234567890abcd" not in rows[0]["last_error"]
    assert "EAAabcdef1234567890XYZ123" not in rows[1]["last_error"]
    assert "[REDACTED" in rows[1]["last_error"]
    # Rate-limited backoff must be >= 5 minutes (not 2 minutes)
    assert rows[1]["next_retry_at"] >= (t0 + timedelta(minutes=5)).isoformat(timespec="seconds")

    summary = retry_queue.get_retry_queue_summary(db)
    assert summary["total"] == 2
    assert summary["exhausted"] == 1
    assert summary["retrying"] == 1
    assert summary["by_error_class"]["permanent_window_expired"] == 1


def test_v22651_debouncer_dedup_max_wait_deadline_and_stats():
    flushed: list[tuple[str, int]] = []

    async def on_flush(contact_id: int, item: InboundMessage, count: int) -> None:
        flushed.append((item.text, count))

    async def _run() -> None:
        now = [100.0]
        debouncer = MessageDebouncer(
            on_flush=on_flush,
            max_batch_size=10,
            max_wait_seconds=5.0,
            clock=lambda: now[0],
        )
        # Double-tap identical message on weak mobile network -> collapsed cleanly
        await debouncer.enqueue(1, _msg("8801711999111", "খতনা খরচ কত?", 1), delay_seconds=3.0)
        now[0] += 1.0
        await debouncer.enqueue(1, _msg("8801711999111", "  খতনা   খরচ কত? ", 2), delay_seconds=3.0)
        now[0] += 4.5  # Exceeds max_wait_seconds=5.0 -> fast-track flush!
        await debouncer.enqueue(1, _msg("8801711999111", "শুক্রবার খোলা?", 3), delay_seconds=3.0)
        await asyncio.sleep(0.03)

        assert len(flushed) == 1
        assert flushed[0] == ("খতনা খরচ কত?\nশুক্রবার খোলা?", 3)

        st = debouncer.stats()
        assert st["pending_batches"] == 0
        assert st["total_enqueued"] == 3
        assert st["total_flushed_batches"] == 1
        assert st["total_merged_messages"] == 3
        assert st["fast_tracked_count"] == 1
        assert st["deduped_count"] == 1

    asyncio.run(_run())
