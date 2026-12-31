"""Live SLA Queue, Appointment Roster, Patient Feedback, Delivery Recovery & Ops Audit Helpers (v2.22.0).

Provides read-only queue inspection and 1-click actions for:
  - Human-Takeover AI-paused SLA queue & manual resume
  - Aggregated patient care ratings & negative-feedback triage (`post_visit_feedback`)
  - Failed-outbound delivery recovery queue (`messages` + `outbound_retry_tracker`)
  - Chronological Ops & Automation audit trail (`webhook_logs`)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import appointment_reminders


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
               OR event_type IN ('automation_toggle', 'sla_manual_resume', 'manual_retry_run', 'fb_names_refresh', 'appointment_status_update', 'manual_reminder_run')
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


_VALID_APPT_STATUSES = ("new", "confirmed", "completed", "cancelled")


def list_upcoming_appointments(
    db: Any,
    *,
    limit: int = 40,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Return active clinic appointments grouped/sorted by parsed visit date with reminder status."""
    safe_limit = max(1, min(100, int(limit or 40)))
    settings = db.get_all_settings(masked=True)
    tz_name = (settings.get("business_hours_tz") or "Asia/Dhaka").strip()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Dhaka")

    ref_utc = now_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    today_local = ref_utc.astimezone(tz).date()
    tomorrow_local = today_local + timedelta(days=1)

    items: list[dict[str, Any]] = []
    reminders_by_lead: dict[int, list[str]] = {}

    with db.connect() as conn:
        if _table_exists(conn, "appointment_reminder_log"):
            rem_rows = conn.execute(
                "SELECT lead_id, reminder_kind, status FROM appointment_reminder_log WHERE status = 'sent'"
            ).fetchall()
            for rr in rem_rows:
                lid = int(rr["lead_id"])
                reminders_by_lead.setdefault(lid, []).append(str(rr["reminder_kind"]))

        rows = conn.execute(
            """
            SELECT
                l.id, l.contact_id, l.platform, l.customer_name, l.phone,
                l.address, l.product, l.notes, l.status, l.created_at,
                c.display_name, c.external_id
            FROM leads l
            LEFT JOIN contacts c ON c.id = l.contact_id
            WHERE l.lead_type = 'appointment'
              AND l.status IN ('new', 'confirmed')
            ORDER BY l.id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    for r in rows:
        created_dt = appointment_reminders._parse_iso(str(r["created_at"] or "")) or ref_utc
        created_local = created_dt.astimezone(tz)
        combined_text = " ".join(
            part for part in (str(r["notes"] or ""), str(r["product"] or "")) if part
        )
        visit_dt = appointment_reminders.parse_visit_date(combined_text, created_local)

        if visit_dt is None:
            bucket = "unscheduled"
            sort_rank = 3
            visit_iso = ""
        elif visit_dt == today_local:
            bucket = "today"
            sort_rank = 0
            visit_iso = visit_dt.isoformat()
        elif visit_dt == tomorrow_local:
            bucket = "tomorrow"
            sort_rank = 1
            visit_iso = visit_dt.isoformat()
        elif visit_dt > tomorrow_local:
            bucket = "upcoming"
            sort_rank = 2
            visit_iso = visit_dt.isoformat()
        else:
            bucket = "past"
            sort_rank = 4
            visit_iso = visit_dt.isoformat()

        lid = int(r["id"])
        sent_kinds = sorted(set(reminders_by_lead.get(lid, [])))
        name = (
            str(r["customer_name"] or "").strip()
            or str(r["display_name"] or "").strip()
            or str(r["external_id"] or "").strip()
            or f"Patient #{lid}"
        )
        items.append(
            {
                "lead_id": lid,
                "contact_id": r["contact_id"],
                "customer_name": name,
                "phone": str(r["phone"] or ""),
                "platform": str(r["platform"] or "whatsapp"),
                "product": str(r["product"] or ""),
                "notes": str(r["notes"] or ""),
                "status": str(r["status"] or "new"),
                "visit_date": visit_iso,
                "bucket": bucket,
                "reminders_sent": sent_kinds,
                "created_at": str(r["created_at"] or ""),
                "_sort_rank": sort_rank,
            }
        )

    items.sort(key=lambda x: (x["_sort_rank"], x["visit_date"] or "9999-99-99", -x["lead_id"]))
    for item in items:
        item.pop("_sort_rank", None)

    return {
        "today_date": today_local.isoformat(),
        "summary": {
            "total_active": len(items),
            "today_count": sum(1 for i in items if i["bucket"] == "today"),
            "tomorrow_count": sum(1 for i in items if i["bucket"] == "tomorrow"),
            "upcoming_count": sum(1 for i in items if i["bucket"] == "upcoming"),
            "reminders_sent_count": sum(len(i["reminders_sent"]) for i in items),
        },
        "appointments": items,
        "count": len(items),
    }


def update_appointment_status(
    db: Any,
    lead_id: int,
    status: str,
    *,
    actor: str = "staff",
) -> dict[str, Any]:
    """Update an appointment lead status (new/confirmed/completed/cancelled) with audit log."""
    clean_status = (status or "").strip().lower()
    if clean_status not in _VALID_APPT_STATUSES:
        raise ValueError(f"Invalid status '{clean_status}'. Expected one of: {', '.join(_VALID_APPT_STATUSES)}")

    updated = db.update_lead(lead_id, status=clean_status)
    if not updated:
        raise KeyError(f"Appointment lead #{lead_id} not found.")

    if hasattr(db, "add_webhook_log"):
        db.add_webhook_log(
            "system",
            "appointment_status_update",
            200,
            f"{actor} marked appointment #{lead_id} ({updated.get('customer_name') or 'Patient'}) as {clean_status}",
        )

    return {
        "lead_id": int(lead_id),
        "customer_name": updated.get("customer_name") or "",
        "status": updated.get("status") or clean_status,
    }


def get_contact_dossier(db: Any, contact_id: int) -> dict[str, Any] | None:
    """Return a unified Customer Memory, Lead, Reminder, and Feedback dossier."""
    from app import adaptive_memory, contact_profile

    contact = db.get_contact(contact_id)
    if not contact:
        return None

    ltm = adaptive_memory.get_contact_long_term_memory(db, contact_id)
    with db.connect() as conn:
        lead_rows = conn.execute(
            """
            SELECT id, lead_type, customer_name, phone, address, product, notes, status, created_at, updated_at
            FROM leads
            WHERE contact_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (contact_id,),
        ).fetchall()

        msg_stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN direction = 'inbound' THEN 1 ELSE 0 END) AS inbound,
                SUM(CASE WHEN direction = 'outbound' THEN 1 ELSE 0 END) AS outbound,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
            FROM messages
            WHERE contact_id = ?
            """,
            (contact_id,),
        ).fetchone()

        reminders: list[dict[str, Any]] = []
        try:
            rem_rows = conn.execute(
                """
                SELECT id, lead_id, visit_date, reminder_kind, status, error_detail, sent_at
                FROM appointment_reminder_log
                WHERE contact_id = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (contact_id,),
            ).fetchall()
            reminders = [dict(r) for r in rem_rows]
        except Exception:
            reminders = []

        feedbacks: list[dict[str, Any]] = []
        try:
            fb_rows = conn.execute(
                """
                SELECT id, lead_id, rating, sentiment, comment, created_at
                FROM post_visit_feedback
                WHERE contact_id = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (contact_id,),
            ).fetchall()
            feedbacks = [dict(r) for r in fb_rows]
        except Exception:
            feedbacks = []

    is_placeholder = contact_profile.is_placeholder_name(
        contact.get("display_name") or "",
        contact.get("external_id") or "",
        contact.get("platform") or "",
    )

    return {
        "contact": contact,
        "is_placeholder_name": is_placeholder,
        "memory": ltm,
        "leads": [dict(r) for r in lead_rows],
        "reminders": reminders,
        "feedback": feedbacks,
        "message_stats": {
            "total": int(msg_stats["total"] or 0) if msg_stats else 0,
            "inbound": int(msg_stats["inbound"] or 0) if msg_stats else 0,
            "outbound": int(msg_stats["outbound"] or 0) if msg_stats else 0,
            "failed": int(msg_stats["failed"] or 0) if msg_stats else 0,
        },
    }


async def get_wa_bridge_live_health(
    db: Any,
    settings: dict[str, str],
    *,
    probe_live: bool = True,
) -> dict[str, Any]:
    """Collect WhatsApp QR Bridge connection state, pending retry queue, and recent events."""
    from app import whatsapp_qr_bridge

    mode = (settings.get("whatsapp_provider") or settings.get("whatsapp_connection_mode") or "cloud_api").strip().lower()
    bridge_url = (settings.get("whatsapp_qr_bridge_url") or "").strip()
    bridge_secret = (settings.get("whatsapp_qr_bridge_secret") or "").strip()
    configured = bool(bridge_url) and mode == "qr_bridge"

    live_status: dict[str, Any] = {
        "ok": False,
        "connected": False,
        "status": "not_configured" if not configured else "probe_skipped",
        "phone": "",
        "error": "",
    }
    if configured and probe_live:
        try:
            probe = await whatsapp_qr_bridge.get_qr_bridge_status(
                bridge_url=bridge_url,
                bridge_secret=bridge_secret,
                timeout=3.5,
            )
            live_status = {
                "ok": bool(probe.get("ok")),
                "connected": bool(probe.get("connected")),
                "status": str(probe.get("status") or ("connected" if probe.get("connected") else "disconnected")),
                "phone": str(probe.get("phone") or probe.get("me") or ""),
                "qr_ready": bool(probe.get("qr") or probe.get("qr_code")),
                "error": str(probe.get("error") or ""),
            }
        except Exception as exc:
            live_status = {
                "ok": False,
                "connected": False,
                "status": "unreachable",
                "phone": "",
                "qr_ready": False,
                "error": str(exc)[:200],
            }

    pending_wa_retries = 0
    failed_wa_messages = 0
    recent_events: list[dict[str, Any]] = []
    with db.connect() as conn:
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM outbound_retry_tracker t
                JOIN messages m ON m.id = t.message_id
                JOIN contacts c ON c.id = m.contact_id
                WHERE c.platform = 'whatsapp' AND t.status IN ('pending', 'retrying')
                """
            ).fetchone()
            pending_wa_retries = int(row["cnt"] or 0) if row else 0
        except Exception:
            pending_wa_retries = 0

        try:
            row2 = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM messages m
                JOIN contacts c ON c.id = m.contact_id
                WHERE c.platform = 'whatsapp' AND m.direction = 'outbound' AND m.status = 'failed'
                """
            ).fetchone()
            failed_wa_messages = int(row2["cnt"] or 0) if row2 else 0
        except Exception:
            failed_wa_messages = 0

        try:
            ev_rows = conn.execute(
                """
                SELECT id, platform, event_type, status_code, summary, created_at
                FROM webhook_logs
                WHERE platform = 'whatsapp' OR event_type LIKE '%qr%' OR event_type LIKE '%wa%'
                ORDER BY id DESC
                LIMIT 8
                """
            ).fetchall()
            recent_events = [dict(r) for r in ev_rows]
        except Exception:
            recent_events = []

    if not configured:
        health_state = "unconfigured"
    elif not probe_live:
        health_state = "probe_skipped"
    elif live_status.get("connected"):
        health_state = "healthy" if pending_wa_retries == 0 else "degraded"
    elif live_status.get("ok"):
        health_state = "disconnected"
    else:
        health_state = "unreachable"

    return {
        "mode": mode,
        "bridge_configured": configured,
        "bridge_url": bridge_url,
        "health_state": health_state,
        "live": live_status,
        "queue": {
            "pending_wa_retries": pending_wa_retries,
            "failed_wa_messages": failed_wa_messages,
        },
        "recent_events": recent_events,
    }
