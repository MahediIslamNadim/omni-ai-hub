"""Unified Automation Health & Ops Telemetry Collector (v2.17.0).

Inspects the live state of all OmniAI Hub v2.x autonomous background engines
directly from SQLite (safely tolerating uninitialized tables on fresh installs)
so Admins can verify VPS timer health from the Web UI without SSH access.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _table_exists(conn: Any, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _scalar(conn: Any, sql: str, params: tuple[Any, ...] = (), default: Any = 0) -> Any:
    row = conn.execute(sql, params).fetchone()
    if row is None or row[0] is None:
        return default
    return row[0]


def collect_automation_health(db: Any) -> dict[str, Any]:
    """Return structured health & telemetry across all 9 v2.x automation engines."""
    settings = db.get_all_settings(masked=True)
    ai_master_on = str(settings.get("ai_master_enabled", "true")).lower() != "false"
    telegram_configured = bool(
        (settings.get("telegram_bot_token") or "").strip()
        and (settings.get("telegram_chat_id") or "").strip()
    )

    engines: list[dict[str, Any]] = []

    with db.connect() as conn:
        # 1. Adaptive Memory & Admin Q&A Bank
        qa_cnt = (
            int(_scalar(conn, "SELECT COUNT(*) FROM admin_learned_patterns"))
            if _table_exists(conn, "admin_learned_patterns")
            else 0
        )
        ltm_cnt = (
            int(_scalar(conn, "SELECT COUNT(*) FROM contact_long_term_memory"))
            if _table_exists(conn, "contact_long_term_memory")
            else 0
        )
        engines.append(
            {
                "id": "adaptive_memory",
                "name": "Adaptive Memory & Q&A Learning",
                "enabled": True,
                "status": "healthy",
                "metric_label": f"{qa_cnt} Q&A · {ltm_cnt} dossiers",
                "detail": "Auto-syncs Admin replies & customer facts",
            }
        )

        # 2. Autonomous Follow-Up Scheduler
        fup_enabled = str(settings.get("followup_enabled", "true")).lower() != "false"
        fup_pending = 0
        fup_sent = 0
        if _table_exists(conn, "scheduled_followups"):
            fup_pending = int(
                _scalar(conn, "SELECT COUNT(*) FROM scheduled_followups WHERE status = 'pending'")
            )
            fup_sent = int(
                _scalar(conn, "SELECT COUNT(*) FROM scheduled_followups WHERE status = 'sent'")
            )
        engines.append(
            {
                "id": "followup_engine",
                "name": "Autonomous Follow-Up Scheduler",
                "enabled": fup_enabled and ai_master_on,
                "status": "healthy" if (fup_enabled and ai_master_on) else "paused",
                "metric_label": f"{fup_pending} pending · {fup_sent} sent",
                "detail": "Quiet-night protected Warm/Hot lead follow-ups",
            }
        )

        # 3. Failed-Outbound Delivery Recovery Queue
        retry_enabled = str(settings.get("outbound_retry_enabled", "true")).lower() != "false"
        retry_pending = 0
        if _table_exists(conn, "outbound_retry_queue"):
            retry_pending = int(
                _scalar(conn, "SELECT COUNT(*) FROM outbound_retry_queue WHERE status = 'pending'")
            )
        engines.append(
            {
                "id": "retry_queue",
                "name": "Outbound Delivery Recovery",
                "enabled": retry_enabled,
                "status": "attention" if retry_pending > 0 else ("healthy" if retry_enabled else "paused"),
                "metric_label": f"{retry_pending} queued for retry",
                "detail": "Exponential backoff (2m → 10m → 30m)",
            }
        )

        # 4. Knowledge-Gap Detector
        gaps_enabled = str(settings.get("knowledge_gaps_enabled", "true")).lower() != "false"
        open_gaps = (
            int(_scalar(conn, "SELECT COUNT(*) FROM knowledge_gaps WHERE status = 'open'"))
            if _table_exists(conn, "knowledge_gaps")
            else 0
        )
        engines.append(
            {
                "id": "knowledge_gaps",
                "name": "Knowledge-Gap Detector",
                "enabled": gaps_enabled,
                "status": "attention" if open_gaps > 0 else ("healthy" if gaps_enabled else "paused"),
                "metric_label": f"{open_gaps} open gap(s)",
                "detail": "Clusters uncertain AI replies for 1-click KB promotion",
            }
        )

        # 5. Human-Takeover SLA Watchdog
        sla_enabled = str(settings.get("sla_watchdog_enabled", "true")).lower() != "false"
        paused_chats = int(_scalar(conn, "SELECT COUNT(*) FROM contacts WHERE ai_paused = 1"))
        engines.append(
            {
                "id": "sla_monitor",
                "name": "Human-Takeover SLA Watchdog",
                "enabled": sla_enabled,
                "status": "attention" if paused_chats > 0 else ("healthy" if sla_enabled else "paused"),
                "metric_label": f"{paused_chats} paused chat(s)",
                "detail": "Alerts on overdue handoffs & auto-resumes idle chats",
            }
        )

        # 6. Pre-Visit Appointment Reminders
        rem_enabled = str(settings.get("appointment_reminders_enabled", "true")).lower() != "false"
        rem_sent = (
            int(_scalar(conn, "SELECT COUNT(*) FROM appointment_reminder_log"))
            if _table_exists(conn, "appointment_reminder_log")
            else 0
        )
        engines.append(
            {
                "id": "appointment_reminders",
                "name": "Appointment Pre-Visit Reminders",
                "enabled": rem_enabled,
                "status": "healthy" if rem_enabled else "paused",
                "metric_label": f"{rem_sent} reminder(s) sent",
                "detail": "Day-before evening & same-day morning Bengali alerts",
            }
        )

        # 7. Post-Visit Care & Feedback Collector
        pvc_enabled = str(settings.get("post_visit_care_enabled", "true")).lower() != "false"
        fb_count = 0
        avg_rating = 0.0
        if _table_exists(conn, "post_visit_feedback"):
            fb_count = int(_scalar(conn, "SELECT COUNT(*) FROM post_visit_feedback WHERE rating IS NOT NULL"))
            avg_rating = float(
                _scalar(conn, "SELECT AVG(rating) FROM post_visit_feedback WHERE rating IS NOT NULL", default=0.0)
            )
        rating_str = f"{avg_rating:.1f}★ ({fb_count})" if fb_count else "No ratings yet"
        engines.append(
            {
                "id": "post_visit_care",
                "name": "Post-Visit Care & Patient Ratings",
                "enabled": pvc_enabled,
                "status": "healthy" if pvc_enabled else "paused",
                "metric_label": rating_str,
                "detail": "24h post-visit check-in & 1–5★ feedback capture",
            }
        )

        # 8. Two-Way Telegram Admin Command Center
        tg_cmd_enabled = str(settings.get("telegram_commands_enabled", "true")).lower() != "false"
        last_uid = (
            str(_scalar(conn, "SELECT value FROM telegram_bot_state WHERE key = 'last_update_id'", default="0"))
            if _table_exists(conn, "telegram_bot_state")
            else "0"
        )
        tg_active = tg_cmd_enabled and telegram_configured
        engines.append(
            {
                "id": "telegram_commands",
                "name": "Telegram Admin Command Center",
                "enabled": tg_active,
                "status": "healthy" if tg_active else "paused",
                "metric_label": f"Offset #{last_uid}" if tg_active else "Not configured",
                "detail": "/status, /gaps, /teach, /kb, /paused, /resume",
            }
        )

        # 9. Targeted Broadcast Campaigns
        bc_count = (
            int(_scalar(conn, "SELECT COUNT(*) FROM broadcast_campaigns"))
            if _table_exists(conn, "broadcast_campaigns")
            else 0
        )
        bc_sent_msgs = (
            int(_scalar(conn, "SELECT COALESCE(SUM(sent_count), 0) FROM broadcast_campaigns"))
            if _table_exists(conn, "broadcast_campaigns")
            else 0
        )
        engines.append(
            {
                "id": "broadcast_engine",
                "name": "Segmented Broadcast Engine",
                "enabled": True,
                "status": "healthy",
                "metric_label": f"{bc_count} campaign(s) · {bc_sent_msgs} sent",
                "detail": "Opt-out & quiet-hours guarded announcements",
            }
        )

    enabled_count = sum(1 for e in engines if e["enabled"])
    attention_count = sum(1 for e in engines if e["status"] == "attention")
    if not ai_master_on:
        overall = "paused"
    elif attention_count > 0:
        overall = "attention"
    else:
        overall = "healthy"

    return {
        "overall_status": overall,
        "ai_master_enabled": ai_master_on,
        "generated_at": _utc_iso(),
        "summary": {
            "total_engines": len(engines),
            "enabled_engines": enabled_count,
            "attention_count": attention_count,
        },
        "engines": engines,
    }
