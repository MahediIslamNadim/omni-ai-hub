"""Unified Automation Health, Live Toggle Controls & Ops Telemetry (v2.20.0).

Inspects and controls the live state of all OmniAI Hub v2.x autonomous background
engines directly via SQLite (safely tolerating uninitialized tables on fresh
installs) so Admins can monitor and toggle VPS automations from the browser
without SSH access.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

ENGINE_SETTING_MAP: dict[str, str] = {
    "ai_master": "ai_master_enabled",
    "followup_engine": "followup_enabled",
    "retry_queue": "auto_retry_enabled",
    "knowledge_gaps": "knowledge_gaps_enabled",
    "sla_monitor": "sla_watchdog_enabled",
    "appointment_reminders": "appointment_reminders_enabled",
    "post_visit_care": "post_visit_care_enabled",
    "telegram_commands": "telegram_commands_enabled",
}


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
                "setting_enabled": True,
                "toggleable": False,
                "setting_key": None,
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
                "setting_enabled": fup_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["followup_engine"],
                "status": "healthy" if (fup_enabled and ai_master_on) else "paused",
                "metric_label": f"{fup_pending} pending · {fup_sent} sent",
                "detail": "Quiet-night protected Warm/Hot lead follow-ups",
            }
        )

        # 3. Failed-Outbound Delivery Recovery Queue
        retry_enabled = str(settings.get("auto_retry_enabled", "true")).lower() != "false"
        if _table_exists(conn, "outbound_retry_tracker"):
            retry_pending = int(
                _scalar(
                    conn,
                    """
                    SELECT COUNT(*)
                    FROM messages m
                    LEFT JOIN outbound_retry_tracker t ON t.message_id = m.id
                    WHERE m.direction = 'outbound'
                      AND m.status = 'failed'
                      AND COALESCE(t.status, 'new') IN ('new', 'retrying')
                    """,
                )
            )
        else:
            retry_pending = int(
                _scalar(
                    conn,
                    "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND status = 'failed'",
                )
            )
        engines.append(
            {
                "id": "retry_queue",
                "name": "Outbound Delivery Recovery",
                "enabled": retry_enabled,
                "setting_enabled": retry_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["retry_queue"],
                "status": "attention" if (retry_enabled and retry_pending > 0) else ("healthy" if retry_enabled else "paused"),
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
                "setting_enabled": gaps_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["knowledge_gaps"],
                "status": "attention" if (gaps_enabled and open_gaps > 0) else ("healthy" if gaps_enabled else "paused"),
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
                "setting_enabled": sla_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["sla_monitor"],
                "status": "attention" if (sla_enabled and paused_chats > 0) else ("healthy" if sla_enabled else "paused"),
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
                "setting_enabled": rem_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["appointment_reminders"],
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
                "setting_enabled": pvc_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["post_visit_care"],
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
                "setting_enabled": tg_cmd_enabled,
                "toggleable": True,
                "setting_key": ENGINE_SETTING_MAP["telegram_commands"],
                "status": "healthy" if tg_active else "paused",
                "metric_label": f"Offset #{last_uid}" if tg_active else "Not configured",
                "detail": "/status, /paused, /resume_all, /auto_resume, /lang, /price_call, /teach, /kb",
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
                "setting_enabled": True,
                "toggleable": False,
                "setting_key": None,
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
        "guardrails": collect_guardrails_status(db),
    }


def set_automation_engine_enabled(
    db: Any,
    engine_id: str,
    enabled: bool,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    """Toggle a supported automation engine (or ai_master) and record an audit log."""
    clean_id = (engine_id or "").strip().lower()
    setting_key = ENGINE_SETTING_MAP.get(clean_id)
    if not setting_key:
        supported = ", ".join(sorted(ENGINE_SETTING_MAP.keys()))
        raise ValueError(f"Engine '{clean_id}' is not toggleable. Supported: {supported}")

    val = "true" if bool(enabled) else "false"
    db.update_settings({setting_key: val})
    if hasattr(db, "add_webhook_log"):
        db.add_webhook_log(
            "system",
            "automation_toggle",
            200,
            f"{actor} set {clean_id} ({setting_key})={val}",
        )

    return {
        "engine_id": clean_id,
        "setting_key": setting_key,
        "enabled": bool(enabled),
        "health": collect_automation_health(db),
    }


GUARDRAIL_LANGUAGE_LABELS: dict[str, str] = {
    "bn": "বাংলা (bn)",
    "en": "English (en)",
    "auto": "Auto (Match Customer)",
}


def collect_guardrails_status(db: Any) -> dict[str, Any]:
    """Return a concise live summary of the 4 core daily AI guardrails + paused chats (v2.26.37)."""
    settings = db.get_all_settings(masked=False)
    ai_master_on = str(settings.get("ai_master_enabled", "true")).lower() != "false"
    wa_on = str(settings.get("whatsapp_enabled", "false")).lower() == "true"
    fb_on = str(settings.get("messenger_enabled", "false")).lower() == "true"

    welcome_enabled = str(settings.get("welcome_message_enabled", "false")).lower() == "true"
    welcome_text = (settings.get("welcome_message_text") or "").strip()
    welcome_preview = (welcome_text[:77] + "...") if len(welcome_text) > 80 else welcome_text

    auto_resume_enabled = str(settings.get("auto_resume_enabled", "true")).lower() != "false"
    try:
        auto_resume_minutes = max(5, min(1440, int(settings.get("auto_resume_minutes") or 30)))
    except (TypeError, ValueError):
        auto_resume_minutes = 30

    price_call_enabled = str(settings.get("price_call_redirect_enabled", "false")).lower() == "true"
    price_call_phone = (settings.get("price_call_redirect_phone") or "").strip()

    lang_raw = (settings.get("reply_language") or "bn").strip().lower()
    if lang_raw not in GUARDRAIL_LANGUAGE_LABELS:
        lang_raw = "bn"

    with db.connect() as conn:
        paused_count = int(_scalar(conn, "SELECT COUNT(*) FROM contacts WHERE ai_paused = 1"))

    return {
        "ai_master_enabled": ai_master_on,
        "whatsapp_enabled": wa_on,
        "messenger_enabled": fb_on,
        "paused_contacts_count": paused_count,
        "welcome_message": {
            "enabled": welcome_enabled,
            "configured": bool(welcome_text),
            "preview": welcome_preview,
        },
        "auto_resume": {
            "enabled": auto_resume_enabled,
            "minutes": auto_resume_minutes,
        },
        "price_call_redirect": {
            "enabled": price_call_enabled,
            "phone": price_call_phone,
        },
        "reply_language": {
            "mode": lang_raw,
            "label": GUARDRAIL_LANGUAGE_LABELS[lang_raw],
        },
        "generated_at": _utc_iso(),
    }


def apply_guardrail_toggle(
    db: Any,
    key: str,
    value: Any,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    """Validate and apply a 1-click guardrail toggle or setting update (v2.26.37)."""
    clean_key = (key or "").strip().lower()
    bool_keys = {
        "welcome_message_enabled",
        "auto_resume_enabled",
        "price_call_redirect_enabled",
    }

    if clean_key in bool_keys:
        if isinstance(value, bool):
            norm_val = "true" if value else "false"
        else:
            sval = str(value).strip().lower()
            if sval in {"true", "1", "on", "yes"}:
                norm_val = "true"
            elif sval in {"false", "0", "off", "no"}:
                norm_val = "false"
            else:
                raise ValueError(f"Invalid boolean value '{value}' for {clean_key}.")
        db.update_settings({clean_key: norm_val})
    elif clean_key == "auto_resume_minutes":
        try:
            mins = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("auto_resume_minutes must be an integer between 5 and 1440.") from exc
        if mins < 5 or mins > 1440:
            raise ValueError("auto_resume_minutes must be between 5 and 1440.")
        norm_val = str(mins)
        db.update_settings({"auto_resume_enabled": "true", "auto_resume_minutes": norm_val})
    elif clean_key == "reply_language":
        lang = str(value or "").strip().lower()
        if lang not in GUARDRAIL_LANGUAGE_LABELS:
            raise ValueError("reply_language must be one of: bn, en, auto.")
        norm_val = lang
        db.update_settings({"reply_language": norm_val})
    else:
        raise ValueError(
            f"Unsupported guardrail key '{clean_key}'. Allowed: welcome_message_enabled, "
            "auto_resume_enabled, auto_resume_minutes, price_call_redirect_enabled, reply_language."
        )

    if hasattr(db, "add_webhook_log"):
        db.add_webhook_log(
            "system",
            "guardrail_quick_toggle",
            200,
            f"{actor} set {clean_key}={norm_val}",
        )

    return {
        "ok": True,
        "key": clean_key,
        "value": norm_val,
        "guardrails": collect_guardrails_status(db),
    }
