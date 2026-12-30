"""Human-Takeover SLA Watchdog & Stale-Pause Auto-Resume Engine (v2.9.0).

Prevents two silent customer-experience failures on busy WhatsApp/Messenger teams:
  1. Unanswered Handoff SLA Breach:
     Detects any contact with `ai_paused = 1` whose latest message is still an
     unanswered customer message older than `sla_handoff_wait_minutes` (default 30m)
     and sends a cooldown-protected Bengali Telegram reminder to Admin.
  2. Stale Human-Takeover Auto-Resume:
     Detects any contact with `ai_paused = 1` whose latest message was already
     answered by a human/admin (`sender_type = 'human'`) and has been idle for at
     least `sla_auto_resume_hours` (default 24h), safely re-enabling AI auto-reply
     so resolved customers are not left permanently muted.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app import database as _db_mod, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("sla_monitor_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("sla_handoff_wait_minutes", "30")
_db_mod.DEFAULT_SETTINGS.setdefault("sla_alert_cooldown_minutes", "120")
_db_mod.DEFAULT_SETTINGS.setdefault("sla_auto_resume_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("sla_auto_resume_hours", "24")

logger = logging.getLogger("omni_ai_hub.sla_monitor")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def _parse_iso(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _safe_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(str(val or default).strip())))
    except (TypeError, ValueError):
        return default


def ensure_tables(db: Any) -> None:
    """Idempotently create sla_alert_state table for per-contact SLA cooldowns."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sla_alert_state (
                contact_id INTEGER PRIMARY KEY,
                last_customer_msg_id INTEGER NOT NULL DEFAULT 0,
                last_alerted_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )


def _format_sla_alert(
    *,
    business_name: str,
    breaches: list[dict[str, Any]],
) -> str:
    lines = [
        f"⏳ [SLA ALERT — HUMAN REPLY PENDING] {business_name or 'OmniAI Hub'}",
        f"AI পজ থাকা অবস্থায় {len(breaches)} জন কাস্টমার উত্তরের অপেক্ষায় আছেন:",
        "",
    ]
    for idx, b in enumerate(breaches[:10], start=1):
        lines.append(
            f"{idx}. {b['display_name']} ({b['platform'].upper()}) — {b['wait_minutes']} মিনিট ধরে অপেক্ষমাণ\n"
            f"   মেসেজ: {b['snippet']}"
        )
    lines.append("\nঅনুগ্রহ করে ড্যাশবোর্ড বা ফোন থেকে দ্রুত রিপ্লাই দিন।")
    return "\n".join(lines)


async def run_sla_monitor(
    db: Any,
    *,
    realtime: Any = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Check paused contacts for unanswered SLA breaches and auto-resume resolved stale pauses."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("sla_monitor_enabled", "true") == "false":
        return {
            "enabled": False,
            "paused_checked": 0,
            "sla_breaches": 0,
            "alerted": 0,
            "suppressed_by_cooldown": 0,
            "auto_resumed": 0,
            "telegram_sent": False,
        }

    now = now_utc or _utc_now()
    now_iso = _utc_iso(now)
    wait_minutes = _safe_int(settings.get("sla_handoff_wait_minutes"), 30, 5, 1440)
    cooldown_minutes = _safe_int(settings.get("sla_alert_cooldown_minutes"), 120, 10, 1440)
    auto_resume_enabled = settings.get("sla_auto_resume_enabled", "true") != "false"
    auto_resume_hours = _safe_int(settings.get("sla_auto_resume_hours"), 24, 1, 720)

    with db.connect() as conn:
        paused_contacts = [
            dict(r)
            for r in conn.execute(
                "SELECT id, platform, external_id, display_name FROM contacts WHERE ai_paused = 1 ORDER BY id ASC LIMIT 200"
            ).fetchall()
        ]
        prior_alerts = {
            int(r["contact_id"]): dict(r)
            for r in conn.execute("SELECT contact_id, last_customer_msg_id, last_alerted_at FROM sla_alert_state").fetchall()
        }

    breaches_to_alert: list[dict[str, Any]] = []
    total_breaches = 0
    suppressed = 0
    auto_resumed = 0

    for contact in paused_contacts:
        cid = int(contact["id"])
        with db.connect() as conn:
            last_msg = conn.execute(
                """
                SELECT id, direction, sender_type, content, created_at
                FROM messages
                WHERE contact_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (cid,),
            ).fetchone()

        if last_msg is None:
            continue

        msg_dt = _parse_iso(str(last_msg["created_at"] or ""))
        if msg_dt is None:
            continue

        elapsed = now - msg_dt
        direction = str(last_msg["direction"] or "")
        sender_type = str(last_msg["sender_type"] or "")

        # Case A: Latest message is from customer and has waited beyond SLA threshold
        if direction == "inbound" and sender_type == "customer":
            waited_mins = int(elapsed.total_seconds() // 60)
            if waited_mins >= wait_minutes:
                total_breaches += 1
                prev = prior_alerts.get(cid)
                within_cooldown = False
                if prev:
                    last_alert_dt = _parse_iso(str(prev.get("last_alerted_at") or ""))
                    if last_alert_dt is not None and (now - last_alert_dt) < timedelta(minutes=cooldown_minutes):
                        within_cooldown = True

                if within_cooldown:
                    suppressed += 1
                else:
                    breaches_to_alert.append(
                        {
                            "contact_id": cid,
                            "msg_id": int(last_msg["id"]),
                            "display_name": contact.get("display_name") or contact.get("external_id") or f"Contact #{cid}",
                            "platform": str(contact.get("platform") or "whatsapp"),
                            "wait_minutes": waited_mins,
                            "snippet": (str(last_msg["content"] or "").strip() or "[Media]")[:120],
                        }
                    )

        # Case B: Latest message was answered by Admin/Human and idle >= auto_resume_hours
        elif auto_resume_enabled and direction == "outbound" and sender_type == "human":
            if elapsed >= timedelta(hours=auto_resume_hours):
                db.set_contact_ai_paused(cid, False)
                db.add_webhook_log(
                    str(contact.get("platform") or "whatsapp"),
                    "sla_auto_resumed_ai",
                    200,
                    f"Auto-resumed AI for {contact.get('display_name')} after {auto_resume_hours}h idle post-human reply",
                )
                if realtime is not None:
                    await realtime.broadcast(
                        "contact_updated",
                        {"contact_id": cid, "ai_paused": 0, "reason": "sla_auto_resume"},
                    )
                auto_resumed += 1

    telegram_sent = False
    if breaches_to_alert:
        with db.connect() as conn:
            for b in breaches_to_alert:
                conn.execute(
                    """
                    INSERT INTO sla_alert_state (contact_id, last_customer_msg_id, last_alerted_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(contact_id) DO UPDATE SET
                        last_customer_msg_id = excluded.last_customer_msg_id,
                        last_alerted_at = excluded.last_alerted_at,
                        updated_at = excluded.updated_at
                    """,
                    (b["contact_id"], b["msg_id"], now_iso, now_iso),
                )

        bot_token = (settings.get("telegram_bot_token") or "").strip()
        chat_id = (settings.get("telegram_chat_id") or "").strip()
        if bot_token and chat_id:
            alert_text = _format_sla_alert(
                business_name=settings.get("business_name") or "OmniAI Hub",
                breaches=breaches_to_alert,
            )
            try:
                await telegram_client.send_telegram_alert(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text=alert_text,
                )
                telegram_sent = True
            except Exception as exc:
                logger.warning("SLA breach Telegram alert failed: %s", exc)

    return {
        "enabled": True,
        "paused_checked": len(paused_contacts),
        "sla_breaches": total_breaches,
        "alerted": len(breaches_to_alert),
        "suppressed_by_cooldown": suppressed,
        "auto_resumed": auto_resumed,
        "telegram_sent": telegram_sent,
    }
