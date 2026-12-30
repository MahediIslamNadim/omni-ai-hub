"""Daily Executive Business Digest Engine for Telegram (v2.1.0).

Aggregates today's WhatsApp & Messenger traffic, AI vs. Admin replies, captured
appointments/orders, autonomous follow-ups, guardrail saves, and self-learned
Admin Q&A patterns into a concise Bengali executive report sent once per evening
to the owner's Telegram Bot (with strict per-day idempotency).
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import adaptive_memory, database as _db_mod, followup_engine, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("daily_digest_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("daily_digest_hour", "21")  # 9:00 PM local time

logger = logging.getLogger("omni_ai_hub.daily_digest")

DEFAULT_TIMEZONE = "Asia/Dhaka"


@dataclass
class DailyDigestMetrics:
    digest_date: str
    timezone_name: str
    inbound_total: int = 0
    inbound_whatsapp: int = 0
    inbound_messenger: int = 0
    ai_replies: int = 0
    admin_replies: int = 0
    failed_deliveries: int = 0
    avg_ai_latency_ms: int = 0
    new_leads: int = 0
    lead_highlights: list[str] = field(default_factory=list)
    followups_sent: int = 0
    followups_pending: int = 0
    guardrail_saves: int = 0
    rich_media_sent: int = 0
    handoffs_triggered: int = 0
    llm_fallbacks: int = 0
    llm_errors: int = 0
    total_learned_patterns: int = 0


def _resolve_tz(tz_name: str) -> Any:
    try:
        return ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    except Exception:
        return timezone(timedelta(hours=6))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_tables(db: Any) -> None:
    """Idempotently create digest_runs table for once-per-day delivery tracking."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS digest_runs (
                digest_date TEXT PRIMARY KEY,
                sent_at TEXT NOT NULL,
                summary_json TEXT NOT NULL DEFAULT '{}'
            );
            """
        )


def collect_daily_metrics(
    db: Any,
    *,
    now_utc: datetime | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
) -> DailyDigestMetrics:
    """Aggregate today's operational and AI intelligence metrics from SQLite."""
    adaptive_memory.ensure_tables(db)
    followup_engine.ensure_tables(db)
    ensure_tables(db)

    now = now_utc or _utc_now()
    tz = _resolve_tz(tz_name)
    local_now = now.astimezone(tz)
    local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc_iso = local_start.astimezone(timezone.utc).isoformat(timespec="seconds")

    metrics = DailyDigestMetrics(
        digest_date=local_now.strftime("%Y-%m-%d"),
        timezone_name=tz_name or DEFAULT_TIMEZONE,
    )

    with db.connect() as conn:
        msg_rows = conn.execute(
            """
            SELECT platform, direction, sender_type, status, latency_ms
            FROM messages
            WHERE created_at >= ?
            """,
            (start_utc_iso,),
        ).fetchall()

        latencies: list[int] = []
        for r in msg_rows:
            if r["direction"] == "inbound":
                metrics.inbound_total += 1
                if r["platform"] == "whatsapp":
                    metrics.inbound_whatsapp += 1
                else:
                    metrics.inbound_messenger += 1
            elif r["direction"] == "outbound":
                if r["status"] == "failed":
                    metrics.failed_deliveries += 1
                elif r["sender_type"] == "ai":
                    metrics.ai_replies += 1
                    lat = int(r["latency_ms"] or 0)
                    if lat > 0:
                        latencies.append(lat)
                elif r["sender_type"] == "human":
                    metrics.admin_replies += 1

        if latencies:
            metrics.avg_ai_latency_ms = int(round(sum(latencies) / len(latencies)))

        lead_rows = conn.execute(
            """
            SELECT lead_type, customer_name, phone, product
            FROM leads
            WHERE created_at >= ?
            ORDER BY id DESC
            """,
            (start_utc_iso,),
        ).fetchall()
        metrics.new_leads = len(lead_rows)
        for lr in lead_rows[:5]:
            parts = [p for p in (lr["customer_name"], lr["phone"], lr["lead_type"]) if p]
            if parts:
                metrics.lead_highlights.append(" · ".join(parts))

        fup_sent_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scheduled_followups WHERE status = 'sent' AND sent_at >= ?",
            (start_utc_iso,),
        ).fetchone()
        metrics.followups_sent = int(fup_sent_row["cnt"] or 0)

        fup_pending_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scheduled_followups WHERE status = 'pending'"
        ).fetchone()
        metrics.followups_pending = int(fup_pending_row["cnt"] or 0)

        log_rows = conn.execute(
            """
            SELECT event_type, COUNT(*) AS cnt
            FROM webhook_logs
            WHERE created_at >= ?
              AND event_type IN ('guardrail_applied', 'rich_media_enriched', 'auto_handoff')
            GROUP BY event_type
            """,
            (start_utc_iso,),
        ).fetchall()
        for lr in log_rows:
            et = lr["event_type"]
            cnt = int(lr["cnt"] or 0)
            if et == "guardrail_applied":
                metrics.guardrail_saves = cnt
            elif et == "rich_media_enriched":
                metrics.rich_media_sent = cnt
            elif et == "auto_handoff":
                metrics.handoffs_triggered = cnt

        llm_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM llm_usage_logs
            WHERE created_at >= ?
              AND status IN ('fallback', 'error')
            GROUP BY status
            """,
            (start_utc_iso,),
        ).fetchall()
        for lr in llm_rows:
            if lr["status"] == "fallback":
                metrics.llm_fallbacks = int(lr["cnt"] or 0)
            elif lr["status"] == "error":
                metrics.llm_errors = int(lr["cnt"] or 0)

        pat_row = conn.execute("SELECT COUNT(*) AS cnt FROM admin_learned_patterns").fetchone()
        metrics.total_learned_patterns = int(pat_row["cnt"] or 0)

    return metrics


def format_bengali_digest(metrics: DailyDigestMetrics, business_name: str = "OmniAI Hub") -> str:
    """Format a crisp, mobile-friendly Bengali daily executive digest for Telegram."""
    biz = (business_name or "OmniAI Hub").strip()
    latency_txt = f" (গড় {metrics.avg_ai_latency_ms}ms)" if metrics.avg_ai_latency_ms > 0 else ""

    lines = [
        f"📊 দৈনিক বিজনেস রিপোর্ট — {biz}",
        f"তারিখ: {metrics.digest_date}",
        "",
        f"• কাস্টমার মেসেজ: {metrics.inbound_total}টি (WhatsApp: {metrics.inbound_whatsapp}, Messenger: {metrics.inbound_messenger})",
        f"• রিপ্লাই: AI {metrics.ai_replies}টি{latency_txt} | Admin {metrics.admin_replies}টি",
        f"• নতুন লিড/বুকিং: {metrics.new_leads}টি",
        f"• স্মার্ট ফলো-আপ: পাঠানো হয়েছে {metrics.followups_sent}টি | পেন্ডিং {metrics.followups_pending}টি",
        f"• AI গার্ডরেইল সেভ: {metrics.guardrail_saves}বার | লোকেশন/মিডিয়া: {metrics.rich_media_sent}বার",
        f"• স্ব-শিক্ষিত Admin Q&A ব্যাংক: মোট {metrics.total_learned_patterns}টি প্যাটার্ন",
    ]

    if metrics.lead_highlights:
        lines.append("")
        lines.append("📌 আজকের শীর্ষ লিড/বুকিং:")
        for hl in metrics.lead_highlights:
            lines.append(f"  - {hl}")

    alerts: list[str] = []
    if metrics.handoffs_triggered > 0:
        alerts.append(f"Human Handoff: {metrics.handoffs_triggered}টি")
    if metrics.failed_deliveries > 0:
        alerts.append(f"Failed Delivery: {metrics.failed_deliveries}টি")
    if metrics.llm_fallbacks > 0:
        alerts.append(f"LLM Fallback: {metrics.llm_fallbacks}বার")
    if metrics.llm_errors > 0:
        alerts.append(f"LLM Error: {metrics.llm_errors}বার")

    if alerts:
        lines.append("")
        lines.append("⚠️ নজর দেওয়ার বিষয়: " + " | ".join(alerts))

    return "\n".join(lines)


async def send_daily_digest_if_due(
    db: Any,
    *,
    now_utc: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Send today's executive Telegram digest once per day after the configured local hour."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)

    if not force and settings.get("daily_digest_enabled", "true") == "false":
        return {"sent": False, "reason": "digest_disabled"}

    if settings.get("telegram_alerts_enabled") != "true":
        return {"sent": False, "reason": "telegram_disabled"}

    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return {"sent": False, "reason": "telegram_not_configured"}

    now = now_utc or _utc_now()
    tz_name = settings.get("business_timezone") or DEFAULT_TIMEZONE
    local_now = now.astimezone(_resolve_tz(tz_name))
    digest_date = local_now.strftime("%Y-%m-%d")

    try:
        target_hour = max(0, min(23, int(settings.get("daily_digest_hour") or "21")))
    except ValueError:
        target_hour = 21

    if not force and local_now.hour < target_hour:
        return {"sent": False, "reason": "before_target_hour", "digest_date": digest_date}

    with db.connect() as conn:
        existing = conn.execute(
            "SELECT digest_date FROM digest_runs WHERE digest_date = ?",
            (digest_date,),
        ).fetchone()
    if existing and not force:
        return {"sent": False, "reason": "already_sent_today", "digest_date": digest_date}

    metrics = collect_daily_metrics(db, now_utc=now, tz_name=tz_name)
    text = format_bengali_digest(metrics, business_name=settings.get("business_name") or "OmniAI Hub")

    await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=text)

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO digest_runs (digest_date, sent_at, summary_json)
            VALUES (?, ?, ?)
            ON CONFLICT(digest_date) DO UPDATE SET
                sent_at = excluded.sent_at,
                summary_json = excluded.summary_json
            """,
            (digest_date, now.isoformat(timespec="seconds"), json.dumps(asdict(metrics), ensure_ascii=False)),
        )

    db.add_webhook_log(
        "telegram",
        "daily_digest_sent",
        200,
        f"Sent daily executive digest for {digest_date} ({metrics.inbound_total} msgs, {metrics.new_leads} leads)",
    )
    return {"sent": True, "digest_date": digest_date, "metrics": asdict(metrics)}
