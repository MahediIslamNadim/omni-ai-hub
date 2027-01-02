"""Automatic Failed-Outbound Delivery Recovery Queue (v2.3.0 / hardened v2.26.51).

Automatically retries transient WhatsApp / Messenger outbound delivery failures
with exponential backoff (2m -> 10m -> 30m, max 3 attempts) while strictly guarding
against stale replies, out-of-order messages (if the customer or admin already
replied afterward), human-takeover contacts, Meta 24h-window/recipient/auth
permanent errors, and secret leakage in stored error details.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app import database as _db_mod, meta_client, security

_db_mod.DEFAULT_SETTINGS.setdefault("auto_retry_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("auto_retry_max_attempts", "3")
_db_mod.DEFAULT_SETTINGS.setdefault("auto_retry_max_age_minutes", "120")

logger = logging.getLogger("omni_ai_hub.retry_queue")

_BACKOFF_MINUTES = (2, 10, 30)

_WINDOW_EXPIRED_MARKERS = (
    "131047",
    "re-engagement message",
    "more than 24 hours have passed",
    "2018278",
    "outside the allowed window",
    "outside of allowed window",
)

_AUTH_PERMANENT_MARKERS = (
    "invalid oauth",
    "error validating access token",
    "permissions error",
    "session has expired",
    "token has expired",
    "\"code\": 190",
    "\"code\":190",
    "error 190",
    "401",
    "403",
    "missing whatsapp",
    "missing messenger",
    "no fallback configured",
)

_RECIPIENT_PERMANENT_MARKERS = (
    "recipient not found",
    "131026",
    "message undeliverable",
    "131030",
    "recipient phone number not in allowed list",
    "131051",
    "unsupported message type",
    "131009",
    "parameter value is not valid",
    "130472",
    "2018001",
    "1545041",
    "no matching user found",
    "this person isn't available right now",
    "account has been locked",
)

_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "too many requests",
    "130429",
    "131048",
    "131056",
    "pair rate limit",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def _safe_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(str(val or default).strip())))
    except (TypeError, ValueError):
        return default


def classify_delivery_error(error_text: str) -> str:
    """Classify an outbound delivery error into a structured retryability bucket.

    Returns one of:
    - 'permanent_window_expired'
    - 'permanent_auth'
    - 'permanent_recipient'
    - 'rate_limited'
    - 'transient'
    """
    low = (error_text or "").strip().lower()
    if not low:
        return "transient"
    if any(marker in low for marker in _WINDOW_EXPIRED_MARKERS):
        return "permanent_window_expired"
    if any(marker in low for marker in _AUTH_PERMANENT_MARKERS):
        return "permanent_auth"
    if any(marker in low for marker in _RECIPIENT_PERMANENT_MARKERS):
        return "permanent_recipient"
    if any(marker in low for marker in _RATE_LIMIT_MARKERS):
        return "rate_limited"
    return "transient"


def is_permanent_delivery_error(error_text: str) -> bool:
    """Return True if retrying the outbound delivery will never succeed."""
    return classify_delivery_error(error_text).startswith("permanent_")


def ensure_tables(db: Any) -> None:
    """Idempotently create outbound_retry_tracker table in SQLite."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS outbound_retry_tracker (
                message_id INTEGER PRIMARY KEY,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'retrying',
                next_retry_at TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_retry_tracker_status
                ON outbound_retry_tracker(status, next_retry_at);
            """
        )


def _mark_tracker(
    db: Any,
    message_id: int,
    *,
    attempt_count: int,
    status: str,
    next_retry_at: str = "",
    last_error: str = "",
    now_utc: datetime | None = None,
) -> None:
    safe_error = security.redact_secrets(last_error)[:240]
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO outbound_retry_tracker (
                message_id, attempt_count, status, next_retry_at, last_error, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                attempt_count = excluded.attempt_count,
                status = excluded.status,
                next_retry_at = excluded.next_retry_at,
                last_error = excluded.last_error,
                updated_at = excluded.updated_at
            """,
            (message_id, attempt_count, status, next_retry_at, safe_error, _utc_iso(now_utc)),
        )


def get_retry_queue_summary(db: Any) -> dict[str, Any]:
    """Return a concise summary of outbound_retry_tracker statuses and exhausted error classes."""
    ensure_tables(db)
    counts = {"retrying": 0, "recovered": 0, "exhausted": 0, "skipped": 0}
    by_error_class: dict[str, int] = {}
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT status, last_error FROM outbound_retry_tracker"
        ).fetchall()
    for row in rows:
        st = str(row["status"] or "")
        if st in counts:
            counts[st] += 1
        if st == "exhausted":
            cls = classify_delivery_error(str(row["last_error"] or ""))
            by_error_class[cls] = by_error_class.get(cls, 0) + 1
    return {
        "total": sum(counts.values()),
        **counts,
        "by_error_class": by_error_class,
    }


async def process_failed_outbound_retries(
    db: Any,
    *,
    realtime: Any = None,
    now_utc: datetime | None = None,
    limit: int = 20,
) -> dict[str, int]:
    """Retry eligible recent failed outbound AI messages with exponential backoff."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true" or settings.get("auto_retry_enabled", "true") == "false":
        return {"checked": 0, "recovered": 0, "deferred": 0, "skipped": 0, "exhausted": 0}

    now = now_utc or _utc_now()
    now_iso = _utc_iso(now)
    max_attempts = _safe_int(settings.get("auto_retry_max_attempts"), 3, 1, 5)
    max_age_min = _safe_int(settings.get("auto_retry_max_age_minutes"), 120, 10, 1440)
    cutoff_iso = _utc_iso(now - timedelta(minutes=max_age_min))

    with db.connect() as conn:
        candidates = conn.execute(
            """
            SELECT m.id, m.contact_id, m.platform, m.content, m.error_detail, m.created_at,
                   COALESCE(t.attempt_count, 0) AS attempt_count,
                   COALESCE(t.status, 'new') AS tracker_status,
                   COALESCE(t.next_retry_at, '') AS next_retry_at
            FROM messages m
            LEFT JOIN outbound_retry_tracker t ON t.message_id = m.id
            WHERE m.direction = 'outbound'
              AND m.sender_type = 'ai'
              AND m.status = 'failed'
              AND m.created_at >= ?
              AND COALESCE(t.status, 'new') NOT IN ('recovered', 'exhausted', 'skipped')
            ORDER BY m.id ASC
            LIMIT ?
            """,
            (cutoff_iso, max(1, min(50, limit))),
        ).fetchall()

    recovered = 0
    deferred = 0
    skipped = 0
    exhausted = 0

    for row in candidates:
        msg = dict(row)
        msg_id = int(msg["id"])
        contact_id = int(msg["contact_id"])
        attempts = int(msg["attempt_count"] or 0)
        next_retry_at = str(msg["next_retry_at"] or "")
        content = str(msg["content"] or "").strip()

        # Respect backoff schedule
        if next_retry_at and next_retry_at > now_iso:
            deferred += 1
            continue

        # Skip empty / synthetic failure placeholders or non-retryable Meta/auth/window errors
        if not content or content.startswith("[AI Failed") or is_permanent_delivery_error(str(msg.get("error_detail") or "")):
            _mark_tracker(
                db,
                msg_id,
                attempt_count=attempts,
                status="exhausted",
                last_error=str(msg.get("error_detail") or "non_retryable"),
                now_utc=now,
            )
            exhausted += 1
            continue

        contact = db.get_contact(contact_id)
        if not contact or contact.get("ai_paused"):
            _mark_tracker(
                db,
                msg_id,
                attempt_count=attempts,
                status="skipped",
                last_error="contact_paused_or_missing",
                now_utc=now,
            )
            skipped += 1
            continue

        # Never send out-of-order if newer messages occurred for this contact after the failed turn
        with db.connect() as conn:
            newer = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE contact_id = ? AND id > ? AND status IN ('received', 'sent')
                """,
                (contact_id, msg_id),
            ).fetchone()
        if int(newer["cnt"] or 0) > 0:
            _mark_tracker(
                db,
                msg_id,
                attempt_count=attempts,
                status="skipped",
                last_error="superseded_by_newer_chat",
                now_utc=now,
            )
            skipped += 1
            continue

        next_attempt = attempts + 1
        try:
            if msg["platform"] == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=contact["external_id"],
                    text=content,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=content,
                )

            ext_id = sent_ids[0] if sent_ids else None
            with db.connect() as conn:
                conn.execute(
                    """
                    UPDATE messages
                    SET status = 'sent', error_detail = '', external_msg_id = COALESCE(?, external_msg_id)
                    WHERE id = ?
                    """,
                    (ext_id, msg_id),
                )
            _mark_tracker(
                db,
                msg_id,
                attempt_count=next_attempt,
                status="recovered",
                now_utc=now,
            )
            db.add_webhook_log(
                msg["platform"],
                "auto_retry_sent",
                200,
                f"Auto-recovered failed message #{msg_id} to {contact['display_name']} (attempt {next_attempt})",
            )
            if realtime is not None:
                await realtime.broadcast(
                    "message_updated",
                    {"contact_id": contact_id, "message_id": msg_id, "status": "sent"},
                )
            recovered += 1
        except Exception as exc:
            err_str = security.redact_secrets(str(exc))
            err_class = classify_delivery_error(err_str)
            logger.warning("Auto-retry #%s (attempt %s, class=%s) failed: %s", msg_id, next_attempt, err_class, err_str)
            if next_attempt >= max_attempts or err_class.startswith("permanent_"):
                _mark_tracker(
                    db,
                    msg_id,
                    attempt_count=next_attempt,
                    status="exhausted",
                    last_error=err_str,
                    now_utc=now,
                )
                exhausted += 1
            else:
                backoff_min = _BACKOFF_MINUTES[min(next_attempt - 1, len(_BACKOFF_MINUTES) - 1)]
                if err_class == "rate_limited":
                    backoff_min = max(backoff_min, 5)
                next_due = _utc_iso(now + timedelta(minutes=backoff_min))
                _mark_tracker(
                    db,
                    msg_id,
                    attempt_count=next_attempt,
                    status="retrying",
                    next_retry_at=next_due,
                    last_error=err_str,
                    now_utc=now,
                )
                deferred += 1

    return {
        "checked": len(candidates),
        "recovered": recovered,
        "deferred": deferred,
        "skipped": skipped,
        "exhausted": exhausted,
    }
