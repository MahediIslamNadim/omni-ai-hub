"""Outbound Delivery Dead-Letter Queue (DLQ) Auditor & Safe Replay Engine (v2.26.17).

Inspects `outbound_retry_tracker` and failed outbound rows in `messages` to detect:
1. Exhausted retries (messages that failed all exponential-backoff attempts)
2. Permanent delivery errors (OAuth/token/permissions/recipient errors)
3. Untracked failed outbound messages missing retry-tracker state
4. Top sanitized error reasons (strictly scrubbing Bearer tokens, API keys, and phone digits)

Also provides safe, bounded operations for VPS operators:
- `requeue_dlq_messages(...)`: Reset `exhausted` (or explicit `message_id`) back to `retrying`
  while refusing to replay `permanent_error` rows unless `include_permanent=True`.
- `purge_old_dlq_entries(...)`: Prune aged resolved/skipped/exhausted tracker rows to prevent SQLite bloat.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app import meta_client, retry_queue

_SECRET_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{10,}"),
    re.compile(r"(?i)(access_token|token|api_key|secret|password)\s*[=:]\s*[^\s,&;\"']+"),
    re.compile(r"\b(?:EAA|EAAG|sk-|gsk_|AIza)[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\b(?:\+?8801|01)\d{9}\b"),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def sanitize_error_snippet(raw: str, max_len: int = 120) -> str:
    """Scrub tokens, secrets, and phone numbers from error strings before reporting."""
    text = (raw or "").strip()
    if not text:
        return "unknown_error"
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def audit_delivery_dlq(
    db: Any,
    *,
    window_hours: int = 24,
    warn_exhausted: int = 3,
    fail_exhausted: int = 10,
    warn_permanent: int = 2,
    fail_permanent: int = 5,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Audit outbound delivery dead-letter queue health over the trailing window."""
    retry_queue.ensure_tables(db)
    now = now_utc or _utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff_iso = _utc_iso(now - timedelta(hours=max(1, int(window_hours))))

    with db.connect() as conn:
        window_rows = conn.execute(
            """
            SELECT t.message_id, t.attempt_count, t.status, t.next_retry_at,
                   t.last_error, t.updated_at, m.platform, m.error_detail
            FROM outbound_retry_tracker t
            LEFT JOIN messages m ON m.id = t.message_id
            WHERE t.updated_at >= ?
            ORDER BY t.updated_at DESC
            """,
            (cutoff_iso,),
        ).fetchall()

        backlog_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN status = 'exhausted' THEN 1 ELSE 0 END) AS total_exhausted,
                SUM(CASE WHEN status = 'permanent_error' THEN 1 ELSE 0 END) AS total_permanent,
                SUM(CASE WHEN status = 'retrying' THEN 1 ELSE 0 END) AS total_retrying,
                COUNT(*) AS total_rows
            FROM outbound_retry_tracker
            """
        ).fetchone()

        untracked_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM messages m
            LEFT JOIN outbound_retry_tracker t ON t.message_id = m.id
            WHERE m.direction = 'outbound'
              AND m.status = 'failed'
              AND m.created_at >= ?
              AND t.message_id IS NULL
            """,
            (cutoff_iso,),
        ).fetchone()

    counts = {
        "retrying": 0,
        "recovered": 0,
        "exhausted": 0,
        "permanent_error": 0,
        "skipped": 0,
    }
    platform_failures: Counter[str] = Counter()
    reason_counter: Counter[str] = Counter()

    for row in window_rows:
        st = str(row["status"] or "unknown").lower()
        if st in counts:
            counts[st] += 1
        if st in ("exhausted", "permanent_error"):
            plat = str(row["platform"] or "unknown").lower()
            platform_failures[plat] += 1
            raw_err = row["last_error"] or row["error_detail"] or "unknown_error"
            reason_counter[sanitize_error_snippet(str(raw_err))] += 1

    untracked_failed = int(untracked_row["cnt"]) if untracked_row else 0
    total_exhausted_backlog = int(backlog_row["total_exhausted"] or 0) if backlog_row else 0
    total_permanent_backlog = int(backlog_row["total_permanent"] or 0) if backlog_row else 0
    total_retrying_backlog = int(backlog_row["total_retrying"] or 0) if backlog_row else 0
    total_tracker_rows = int(backlog_row["total_rows"] or 0) if backlog_row else 0

    issues: List[str] = []
    recommendations: List[str] = []
    status = "ok"

    if counts["permanent_error"] >= fail_permanent:
        status = "fail"
        issues.append(
            f"{counts['permanent_error']} permanent outbound delivery error(s) in last {window_hours}h "
            f"(threshold: {fail_permanent})."
        )
        recommendations.append(
            "Verify WhatsApp/Messenger tokens and permissions immediately, then inspect `scripts/vps_delivery_audit.py`."
        )
    elif counts["permanent_error"] >= warn_permanent:
        status = "warn"
        issues.append(
            f"{counts['permanent_error']} permanent outbound delivery error(s) in last {window_hours}h."
        )
        recommendations.append(
            "Check channel credentials and webhook tokens for permanent delivery errors."
        )

    if counts["exhausted"] >= fail_exhausted:
        status = "fail"
        issues.append(
            f"{counts['exhausted']} exhausted DLQ message(s) in last {window_hours}h "
            f"(threshold: {fail_exhausted})."
        )
        recommendations.append(
            "Verify WhatsApp QR Bridge / Meta API health and replay via `python3 scripts/vps_delivery_audit.py --requeue-exhausted`."
        )
    elif counts["exhausted"] >= warn_exhausted:
        if status == "ok":
            status = "warn"
        issues.append(
            f"{counts['exhausted']} exhausted DLQ message(s) in last {window_hours}h."
        )
        recommendations.append(
            "Inspect transient channel outages and requeue eligible messages via `scripts/vps_delivery_audit.py`."
        )

    if untracked_failed >= warn_exhausted:
        if status == "ok":
            status = "warn"
        issues.append(
            f"{untracked_failed} failed outbound message(s) in last {window_hours}h not yet queued in retry tracker."
        )
        recommendations.append(
            "Confirm `auto_retry_enabled=true` and that the background retry worker is running."
        )

    top_reasons = [
        {"reason": reason, "count": cnt}
        for reason, cnt in reason_counter.most_common(5)
    ]

    summary = (
        f"Delivery DLQ healthy ({window_hours}h: {counts['recovered']} recovered, "
        f"{counts['retrying']} retrying, {counts['exhausted']} exhausted, "
        f"{counts['permanent_error']} permanent; backlog: {total_exhausted_backlog} exhausted)."
        if not issues
        else "; ".join(issues)
    )

    return {
        "status": status,
        "window_hours": int(window_hours),
        "summary": summary,
        "metrics": {
            "window_retrying": counts["retrying"],
            "window_recovered": counts["recovered"],
            "window_exhausted": counts["exhausted"],
            "window_permanent_error": counts["permanent_error"],
            "window_skipped": counts["skipped"],
            "untracked_failed": untracked_failed,
            "backlog_exhausted": total_exhausted_backlog,
            "backlog_permanent_error": total_permanent_backlog,
            "backlog_retrying": total_retrying_backlog,
            "total_tracker_rows": total_tracker_rows,
        },
        "platform_failures": dict(platform_failures),
        "top_error_reasons": top_reasons,
        "issues": issues,
        "recommendations": recommendations,
    }


def requeue_dlq_messages(
    db: Any,
    *,
    message_id: Optional[int] = None,
    requeue_exhausted: bool = False,
    include_permanent: bool = False,
    limit: int = 50,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Safely reset eligible DLQ tracker entries to `retrying` for immediate replay."""
    retry_queue.ensure_tables(db)
    if message_id is None and not requeue_exhausted:
        raise ValueError("Specify message_id or requeue_exhausted=True.")

    now_iso = _utc_iso(now_utc)
    safe_limit = max(1, min(500, int(limit)))
    allowed_statuses = ("exhausted", "permanent_error") if include_permanent else ("exhausted",)

    requeued_ids: List[int] = []
    skipped_permanent: List[int] = []

    with db.connect() as conn:
        if message_id is not None:
            row = conn.execute(
                "SELECT message_id, status FROM outbound_retry_tracker WHERE message_id = ?",
                (int(message_id),),
            ).fetchone()
            if row:
                st = str(row["status"] or "").lower()
                if st == "permanent_error" and not include_permanent:
                    skipped_permanent.append(int(row["message_id"]))
                elif st in allowed_statuses or st == "skipped":
                    conn.execute(
                        """
                        UPDATE outbound_retry_tracker
                        SET status = 'retrying', attempt_count = 0, next_retry_at = ?, updated_at = ?
                        WHERE message_id = ?
                        """,
                        (now_iso, now_iso, int(row["message_id"])),
                    )
                    requeued_ids.append(int(row["message_id"]))
        elif requeue_exhausted:
            placeholders = ",".join("?" for _ in allowed_statuses)
            rows = conn.execute(
                f"""
                SELECT message_id FROM outbound_retry_tracker
                WHERE status IN ({placeholders})
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (*allowed_statuses, safe_limit),
            ).fetchall()
            requeued_ids = [int(r["message_id"]) for r in rows]
            if requeued_ids:
                id_placeholders = ",".join("?" for _ in requeued_ids)
                conn.execute(
                    f"""
                    UPDATE outbound_retry_tracker
                    SET status = 'retrying', attempt_count = 0, next_retry_at = ?, updated_at = ?
                    WHERE message_id IN ({id_placeholders})
                    """,
                    (now_iso, now_iso, *requeued_ids),
                )

    return {
        "requeued_count": len(requeued_ids),
        "requeued_message_ids": requeued_ids,
        "skipped_permanent_ids": skipped_permanent,
    }


def purge_old_dlq_entries(
    db: Any,
    *,
    older_than_days: int = 30,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Prune resolved/skipped/exhausted DLQ tracker entries older than `older_than_days`."""
    retry_queue.ensure_tables(db)
    now = now_utc or _utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff_iso = _utc_iso(now - timedelta(days=max(1, int(older_than_days))))

    with db.connect() as conn:
        cur = conn.execute(
            """
            DELETE FROM outbound_retry_tracker
            WHERE status IN ('recovered', 'skipped', 'exhausted', 'permanent_error')
              AND updated_at < ?
            """,
            (cutoff_iso,),
        )
        deleted = int(cur.rowcount or 0)

    return {
        "purged_count": deleted,
        "cutoff_iso": cutoff_iso,
    }


async def retry_failed_messages_batch(
    repo: Any,
    *,
    platform: Optional[str] = None,
    limit: int = 20,
    actor: str = "system",
    realtime: Any = None,
    settings: Optional[Dict[str, Any]] = None,
    event_type: str = "message_retry_all",
) -> Dict[str, Any]:
    """Retry up to `limit` failed outbound messages across WhatsApp and/or Messenger.

    Shared by both the Dashboard `POST /api/messages/retry-all` endpoint and
    Telegram Admin `/retry_failed` command so delivery, audit logging, and
    real-time inbox updates stay 100% consistent.
    """
    platform_filter = (platform or "").strip().lower() or None
    if platform_filter is not None and platform_filter not in ("whatsapp", "messenger"):
        raise ValueError("Platform must be 'whatsapp', 'messenger', or omitted.")

    bounded_limit = max(1, min(50, int(limit)))
    all_failed = repo.list_failed_messages(limit=200)
    if platform_filter:
        matching = [
            m for m in all_failed if (m.get("platform") or "").lower() == platform_filter
        ]
    else:
        matching = list(all_failed)

    targets = matching[:bounded_limit]
    cfg = settings if settings is not None else repo.get_all_settings(masked=False)
    succeeded = 0
    failed_count = 0
    results: List[Dict[str, Any]] = []

    for msg in targets:
        mid = int(msg["id"])
        cid = int(msg["contact_id"])
        contact = repo.get_contact(cid)
        if not contact:
            failed_count += 1
            results.append(
                {
                    "message_id": mid,
                    "contact_id": cid,
                    "platform": msg.get("platform", ""),
                    "ok": False,
                    "error": "Contact not found.",
                }
            )
            continue

        plat = contact["platform"]
        try:
            if plat == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=cfg.get("whatsapp_phone_number_id", ""),
                    access_token=cfg.get("whatsapp_access_token", ""),
                    provider=cfg.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=cfg.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=cfg.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=contact["external_id"],
                    text=msg["content"],
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=cfg.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=msg["content"],
                )
            ext_id = sent_ids[0] if sent_ids else None
            updated = repo.mark_message_retry_result(
                mid, success=True, external_msg_id=ext_id
            )
            succeeded += 1
            results.append(
                {
                    "message_id": mid,
                    "contact_id": cid,
                    "platform": plat,
                    "ok": True,
                    "error": None,
                }
            )
            if realtime is not None:
                await realtime.broadcast(
                    "message_updated",
                    {"contact_id": cid, "message": updated},
                )
        except Exception as exc:
            updated = repo.mark_message_retry_result(
                mid, success=False, error_detail=str(exc)
            )
            failed_count += 1
            results.append(
                {
                    "message_id": mid,
                    "contact_id": cid,
                    "platform": plat,
                    "ok": False,
                    "error": str(exc),
                }
            )
            if realtime is not None:
                await realtime.broadcast(
                    "message_updated",
                    {"contact_id": cid, "message": updated},
                )

    remaining = len(repo.list_failed_messages(limit=200))
    scope = platform_filter or "all"
    repo.add_webhook_log(
        "system",
        event_type,
        200,
        f"Bulk retry ({scope}) by {actor}: attempted={len(targets)} succeeded={succeeded} failed={failed_count} remaining={remaining}",
    )
    return {
        "ok": True,
        "platform": platform_filter,
        "attempted": len(targets),
        "succeeded": succeeded,
        "failed": failed_count,
        "remaining": remaining,
        "results": results,
    }
