"""Live SLA Queue, Patient Feedback, Delivery Recovery & Ops Audit Helpers (v2.20.0).

Provides read-only queue inspection and 1-click actions for:
  - Human-Takeover AI-paused SLA queue & manual resume
  - Aggregated patient care ratings & negative-feedback triage (`post_visit_feedback`)
  - Failed-outbound delivery recovery queue (`messages` + `outbound_retry_tracker`)
  - Chronological Ops & Automation audit trail (`webhook_logs`)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _table_exists(conn: Any, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _minutes_since(iso_ts: str | None, now_utc: datetime) -> int:
    if not iso_ts:
        return 0
    raw = str(iso_ts).strip()
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (now_utc - dt.astimezone(timezone.utc)).total_seconds()
        return max(0, int(delta // 60))
    except Exception:
        return 0


def list_paused_sla_queue(db: Any, *, limit: int = 50) -> dict[str, Any]:
    """Return currently AI-paused contacts prioritized by unanswered customer wait time."""
    safe_limit = max(1, min(200, int(limit or 50)))
    now_utc = datetime.now(timezone.utc)
    items: list[dict[str, Any]] = []

    with db.connect() as conn:
        contacts = conn.execute(
            """
            SELECT id, platform, external_id, display_name, tags, last_message_at, created_at
            FROM contacts
            WHERE ai_paused = 1
            ORDER BY COALESCE(last_message_at, created_at) ASC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

        for c in contacts:
            last_msg = conn.execute(
                """
                SELECT sender_type, content, created_at
                FROM messages
                WHERE contact_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (c["id"],),
            ).fetchone()

            last_sender = str(last_msg["sender_type"]) if last_msg else ""
            last_ts = (
                str(last_msg["created_at"])
                if last_msg and last_msg["created_at"]
                else (c["last_message_at"] or c["created_at"])
            )
            preview = str(last_msg["content"] or "").strip() if last_msg else ""
            if len(preview) > 140:
                preview = preview[:137] + "..."

            needs_reply = last_sender == "customer"
            items.append(
                {
                    "contact_id": int(c["id"]),
                    "display_name": c["display_name"] or c["external_id"],
                    "platform": c["platform"],
                    "external_id": c["external_id"],
                    "tags": c["tags"] or "",
                    "last_sender_type": last_sender,
                    "last_message_at": last_ts or "",
                    "last_message_preview": preview,
                    "waiting_minutes": _minutes_since(last_ts, now_utc),
                    "needs_human_reply": needs_reply,
                }
            )

    items.sort(key=lambda x: (0 if x["needs_human_reply"] else 1, -x["waiting_minutes"]))
    waiting_count = sum(1 for i in items if i["needs_human_reply"])

    return {
        "paused_contacts": items,
        "count": len(items),
        "waiting_for_human": waiting_count,
    }


def resume_contact_ai(db: Any, contact_id: int, *, actor: str = "admin") -> dict[str, Any]:
    """Resume AI auto-replies for a paused contact and record an audit log entry."""
    contact = db.get_contact(contact_id)
    if not contact:
        raise KeyError(f"Contact {contact_id} not found.")

    db.set_contact_ai_paused(contact_id, False)
    if hasattr(db, "add_webhook_log"):
        db.add_webhook_log(
            "system",
            "sla_manual_resume",
            200,
            f"{actor} resumed AI for contact #{contact_id} ({contact.get('display_name') or contact.get('external_id')})",
        )

    return {
        "contact_id": int(contact_id),
        "display_name": contact.get("display_name") or contact.get("external_id"),
        "ai_paused": False,
    }


def list_patient_feedback(
    db: Any,
    *,
    limit: int = 30,
    max_rating: int | None = None,
) -> dict[str, Any]:
    """Return patient feedback summary stats and recent post-visit ratings."""
    safe_limit = max(1, min(100, int(limit or 30)))
    empty_summary = {
        "total_responses": 0,
        "rated_count": 0,
        "avg_rating": 0.0,
        "positive_count": 0,
        "negative_count": 0,
    }

    with db.connect() as conn:
        if not _table_exists(conn, "post_visit_feedback"):
            return {"summary": empty_summary, "items": [], "count": 0}

        agg = conn.execute(
            """
            SELECT
                COUNT(*) AS total_responses,
                SUM(CASE WHEN rating IS NOT NULL THEN 1 ELSE 0 END) AS rated_count,
                AVG(CASE WHEN rating IS NOT NULL THEN rating END) AS avg_rating,
                SUM(CASE WHEN rating >= 4 OR sentiment = 'positive' THEN 1 ELSE 0 END) AS positive_count,
                SUM(CASE WHEN (rating IS NOT NULL AND rating <= 2) OR sentiment = 'negative' THEN 1 ELSE 0 END) AS negative_count
            FROM post_visit_feedback
            """
        ).fetchone()

        summary = {
            "total_responses": int(agg["total_responses"] or 0),
            "rated_count": int(agg["rated_count"] or 0),
            "avg_rating": round(float(agg["avg_rating"] or 0.0), 2),
            "positive_count": int(agg["positive_count"] or 0),
            "negative_count": int(agg["negative_count"] or 0),
        }

        where_sql = ""
        params: list[Any] = []
        if max_rating is not None:
            where_sql = "WHERE (f.rating IS NOT NULL AND f.rating <= ?) OR f.sentiment = 'negative'"
            params.append(max(1, min(5, int(max_rating))))
        params.append(safe_limit)

        rows = conn.execute(
            f"""
            SELECT
                f.id, f.lead_id, f.contact_id, f.rating, f.sentiment, f.comment, f.created_at,
                c.display_name, c.platform, c.external_id
            FROM post_visit_feedback f
            LEFT JOIN contacts c ON c.id = f.contact_id
            {where_sql}
            ORDER BY f.id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()

        items = [
            {
                "id": int(r["id"]),
                "lead_id": r["lead_id"],
                "contact_id": int(r["contact_id"]),
                "display_name": r["display_name"] or r["external_id"] or f"Contact #{r['contact_id']}",
                "platform": r["platform"] or "whatsapp",
                "rating": int(r["rating"]) if r["rating"] is not None else None,
                "sentiment": r["sentiment"] or "neutral",
                "comment": r["comment"] or "",
                "created_at": r["created_at"] or "",
            }
            for r in rows
        ]

    return {"summary": summary, "items": items, "count": len(items)}


def list_failed_outbound_deliveries(db: Any, *, limit: int = 30) -> dict[str, Any]:
    """Return recent failed outbound messages with their retry tracker metadata."""
    safe_limit = max(1, min(100, int(limit or 30)))
    items: list[dict[str, Any]] = []

    with db.connect() as conn:
        has_tracker = _table_exists(conn, "outbound_retry_tracker")
        if has_tracker:
            rows = conn.execute(
                """
                SELECT
                    m.id AS message_id, m.contact_id, m.platform, m.content,
                    m.error_detail, m.created_at,
                    c.display_name, c.external_id,
                    COALESCE(t.attempt_count, 0) AS attempt_count,
                    COALESCE(t.status, 'new') AS tracker_status,
                    COALESCE(t.next_retry_at, '') AS next_retry_at,
                    COALESCE(t.last_error, '') AS tracker_error
                FROM messages m
                LEFT JOIN contacts c ON c.id = m.contact_id
                LEFT JOIN outbound_retry_tracker t ON t.message_id = m.id
                WHERE m.direction = 'outbound' AND m.status = 'failed'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT
                    m.id AS message_id, m.contact_id, m.platform, m.content,
                    m.error_detail, m.created_at,
                    c.display_name, c.external_id,
                    0 AS attempt_count,
                    'new' AS tracker_status,
                    '' AS next_retry_at,
                    '' AS tracker_error
                FROM messages m
                LEFT JOIN contacts c ON c.id = m.contact_id
                WHERE m.direction = 'outbound' AND m.status = 'failed'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()

        for r in rows:
            preview = str(r["content"] or "").strip()
            if len(preview) > 130:
                preview = preview[:127] + "..."
            items.append(
                {
                    "message_id": int(r["message_id"]),
                    "contact_id": int(r["contact_id"]),
                    "display_name": r["display_name"] or r["external_id"] or f"Contact #{r['contact_id']}",
                    "platform": r["platform"] or "whatsapp",
                    "content_preview": preview,
                    "error_detail": str(r["tracker_error"] or r["error_detail"] or "Delivery failed"),
                    "attempt_count": int(r["attempt_count"] or 0),
                    "tracker_status": str(r["tracker_status"] or "new"),
                    "next_retry_at": str(r["next_retry_at"] or ""),
                    "created_at": str(r["created_at"] or ""),
                }
            )

    retrying_cnt = sum(1 for i in items if i["tracker_status"] in ("new", "retrying"))
    exhausted_cnt = sum(1 for i in items if i["tracker_status"] in ("exhausted", "skipped"))
    return {
        "summary": {
            "total_failed": len(items),
            "retrying_count": retrying_cnt,
            "exhausted_count": exhausted_cnt,
        },
        "items": items,
        "count": len(items),
    }


def list_ops_audit_trail(db: Any, *, limit: int = 30) -> dict[str, Any]:
    """Return recent system & automation operational audit events from webhook_logs."""
    safe_limit = max(1, min(100, int(limit or 30)))
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, platform, event_type, status_code, summary, created_at
            FROM webhook_logs
            WHERE platform = 'system'
               OR event_type IN ('automation_toggle', 'sla_manual_resume', 'manual_retry_run')
            ORDER BY id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    events = [
        {
            "id": int(r["id"]),
            "platform": r["platform"],
            "event_type": r["event_type"],
            "status_code": int(r["status_code"] or 200),
            "summary": r["summary"] or "",
            "created_at": r["created_at"] or "",
        }
        for r in rows
    ]
    return {"events": events, "count": len(events)}
