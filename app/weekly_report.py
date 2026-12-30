"""Weekly Executive Growth, Conversion & Patient Satisfaction Report Engine (v2.8.0).

Aggregates a 7-day rolling executive intelligence report (with Week-over-Week
growth comparisons) across WhatsApp & Facebook Messenger traffic, AI automation
rate, lead/appointment conversion funnel, post-visit patient satisfaction ratings,
and autonomous system wins (follow-ups, appointment reminders, auto-recovered
deliveries, guardrail & anti-spam saves), and sends it once per ISO week to
Telegram (default Friday 21:00 Asia/Dhaka) with strict idempotency.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import (
    appointment_reminders,
    database as _db_mod,
    followup_engine,
    post_visit_care,
    retry_queue,
    telegram_client,
)

_db_mod.DEFAULT_SETTINGS.setdefault("weekly_report_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("weekly_report_weekday", "4")  # Friday (Mon=0..Sun=6)
_db_mod.DEFAULT_SETTINGS.setdefault("weekly_report_hour", "21")  # 9:00 PM local time

logger = logging.getLogger("omni_ai_hub.weekly_report")

DEFAULT_TIMEZONE = "Asia/Dhaka"


@dataclass
class WeeklyReportMetrics:
    iso_week: str
    period_start: str
    period_end: str
    timezone_name: str
    inbound_total: int = 0
    prev_inbound_total: int = 0
    inbound_delta_pct: float | None = None
    unique_contacts: int = 0
    inbound_whatsapp: int = 0
    inbound_messenger: int = 0
    ai_replies: int = 0
    admin_replies: int = 0
    ai_automation_pct: float = 0.0
    leads_captured: int = 0
    prev_leads_captured: int = 0
    leads_delta_pct: float | None = None
    leads_confirmed: int = 0
    leads_completed: int = 0
    conversion_rate_pct: float = 0.0
    feedback_count: int = 0
    avg_rating: float | None = None
    positive_feedback: int = 0
    negative_feedback: int = 0
    followups_sent: int = 0
    reminders_sent: int = 0
    retries_recovered: int = 0
    guardrail_saves: int = 0
    abuse_blocked: int = 0
    peak_hour_local: int | None = None


def _resolve_tz(tz_name: str) -> Any:
    try:
        return ZoneInfo((tz_name or DEFAULT_TIMEZONE).strip())
    except Exception:
        return timezone(timedelta(hours=6))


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


def _pct_delta(current: int, previous: int) -> float | None:
    if previous <= 0:
        return None
    return round(((current - previous) / previous) * 100.0, 1)


def ensure_tables(db: Any) -> None:
    """Idempotently create weekly_report_runs table for once-per-ISO-week tracking."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS weekly_report_runs (
                iso_week TEXT PRIMARY KEY,
                sent_at TEXT NOT NULL,
                summary_json TEXT NOT NULL DEFAULT '{}'
            );
            """
        )


def collect_weekly_metrics(
    db: Any,
    *,
    now_utc: datetime | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
) -> WeeklyReportMetrics:
    """Collect 7-day Week-over-Week traffic, conversion, satisfaction & automation metrics."""
    ensure_tables(db)
    followup_engine.ensure_tables(db)
    appointment_reminders.ensure_tables(db)
    post_visit_care.ensure_tables(db)
    retry_queue.ensure_tables(db)

    now = now_utc or _utc_now()
    tz = _resolve_tz(tz_name)
    local_now = now.astimezone(tz)
    iso_year, iso_wk, _ = local_now.isocalendar()
    iso_week_key = f"{iso_year}-W{iso_wk:02d}"

    curr_start = now - timedelta(days=7)
    prev_start = now - timedelta(days=14)
    curr_start_iso = _utc_iso(curr_start)
    prev_start_iso = _utc_iso(prev_start)
    now_iso = _utc_iso(now)

    metrics = WeeklyReportMetrics(
        iso_week=iso_week_key,
        period_start=curr_start.astimezone(tz).strftime("%Y-%m-%d"),
        period_end=local_now.strftime("%Y-%m-%d"),
        timezone_name=tz_name or DEFAULT_TIMEZONE,
    )

    with db.connect() as conn:
        # 1. Messages in current 7 days
        curr_msgs = conn.execute(
            """
            SELECT contact_id, platform, direction, sender_type, status, created_at
            FROM messages
            WHERE created_at >= ? AND created_at <= ?
            """,
            (curr_start_iso, now_iso),
        ).fetchall()

        active_contacts: set[int] = set()
        hour_counter: Counter[int] = Counter()
        for r in curr_msgs:
            if r["direction"] == "inbound":
                metrics.inbound_total += 1
                if r["contact_id"] is not None:
                    active_contacts.add(int(r["contact_id"]))
                if r["platform"] == "whatsapp":
                    metrics.inbound_whatsapp += 1
                else:
                    metrics.inbound_messenger += 1
                dt_obj = _parse_iso(str(r["created_at"] or ""))
                if dt_obj is not None:
                    hour_counter[dt_obj.astimezone(tz).hour] += 1
            elif r["direction"] == "outbound" and r["status"] != "failed":
                if r["sender_type"] == "ai":
                    metrics.ai_replies += 1
                elif r["sender_type"] in ("human", "admin"):
                    metrics.admin_replies += 1

        metrics.unique_contacts = len(active_contacts)
        total_replies = metrics.ai_replies + metrics.admin_replies
        if total_replies > 0:
            metrics.ai_automation_pct = round((metrics.ai_replies / total_replies) * 100.0, 1)
        if hour_counter:
            metrics.peak_hour_local = hour_counter.most_common(1)[0][0]

        # Previous 7 days inbound count
        metrics.prev_inbound_total = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM messages
                WHERE direction = 'inbound' AND created_at >= ? AND created_at < ?
                """,
                (prev_start_iso, curr_start_iso),
            ).fetchone()[0]
        )
        metrics.inbound_delta_pct = _pct_delta(metrics.inbound_total, metrics.prev_inbound_total)

        # 2. Leads & conversion funnel
        curr_leads = conn.execute(
            """
            SELECT status FROM leads
            WHERE created_at >= ? AND created_at <= ?
            """,
            (curr_start_iso, now_iso),
        ).fetchall()
        metrics.leads_captured = len(curr_leads)
        for lr in curr_leads:
            st = str(lr["status"] or "")
            if st == "confirmed":
                metrics.leads_confirmed += 1
            elif st == "completed":
                metrics.leads_completed += 1

        if metrics.leads_captured > 0:
            converted = metrics.leads_confirmed + metrics.leads_completed
            metrics.conversion_rate_pct = round((converted / metrics.leads_captured) * 100.0, 1)

        metrics.prev_leads_captured = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM leads
                WHERE created_at >= ? AND created_at < ?
                """,
                (prev_start_iso, curr_start_iso),
            ).fetchone()[0]
        )
        metrics.leads_delta_pct = _pct_delta(metrics.leads_captured, metrics.prev_leads_captured)

        # 3. Post-visit patient satisfaction ratings
        fb_rows = conn.execute(
            """
            SELECT rating, sentiment FROM post_visit_feedback
            WHERE created_at >= ? AND created_at <= ?
            """,
            (curr_start_iso, now_iso),
        ).fetchall()
        metrics.feedback_count = len(fb_rows)
        ratings: list[int] = []
        for fr in fb_rows:
            if fr["rating"] is not None:
                ratings.append(int(fr["rating"]))
            sent_val = str(fr["sentiment"] or "")
            if sent_val == "positive":
                metrics.positive_feedback += 1
            elif sent_val == "negative":
                metrics.negative_feedback += 1
        if ratings:
            metrics.avg_rating = round(sum(ratings) / len(ratings), 2)

        # 4. Autonomous wins
        metrics.followups_sent = int(
            conn.execute(
                "SELECT COUNT(*) FROM scheduled_followups WHERE status = 'sent' AND sent_at >= ?",
                (curr_start_iso,),
            ).fetchone()[0]
        )
        metrics.reminders_sent = int(
            conn.execute(
                "SELECT COUNT(*) FROM appointment_reminder_log WHERE status = 'sent' AND sent_at >= ?",
                (curr_start_iso,),
            ).fetchone()[0]
        )
        metrics.retries_recovered = int(
            conn.execute(
                "SELECT COUNT(*) FROM outbound_retry_tracker WHERE status = 'recovered' AND updated_at >= ?",
                (curr_start_iso,),
            ).fetchone()[0]
        )
        metrics.guardrail_saves = int(
            conn.execute(
                "SELECT COUNT(*) FROM webhook_logs WHERE event_type = 'guardrail_applied' AND created_at >= ?",
                (curr_start_iso,),
            ).fetchone()[0]
        )
        metrics.abuse_blocked = int(
            conn.execute(
                "SELECT COUNT(*) FROM webhook_logs WHERE event_type LIKE 'abuse_%' AND created_at >= ?",
                (curr_start_iso,),
            ).fetchone()[0]
        )

    return metrics


def _fmt_trend(delta: float | None) -> str:
    if delta is None:
        return ""
    if delta > 0:
        return f" (↑{delta:.1f}%)"
    if delta < 0:
        return f" (↓{abs(delta):.1f}%)"
    return " (0.0%)"


def format_weekly_report_bn(metrics: WeeklyReportMetrics, business_name: str = "") -> str:
    """Render a crisp Bengali executive weekly growth report for Telegram."""
    title = (business_name or "OmniAI Hub").strip()
    lines = [
        f"📊 [WEEKLY GROWTH REPORT] {title}",
        f"সপ্তাহ: {metrics.iso_week} ({metrics.period_start} → {metrics.period_end})",
        "",
        f"💬 মোট ইনবাউন্ড মেসেজ: {metrics.inbound_total}{_fmt_trend(metrics.inbound_delta_pct)}",
        f"   • ইউনিক কাস্টমার: {metrics.unique_contacts} | WA: {metrics.inbound_whatsapp} | FB: {metrics.inbound_messenger}",
        f"🤖 AI রিপ্লাই: {metrics.ai_replies} | অ্যাডমিন রিপ্লাই: {metrics.admin_replies} (অটোমেশন: {metrics.ai_automation_pct:.1f}%)",
        f"📋 লিড/অ্যাপয়েন্টমেন্ট: {metrics.leads_captured}{_fmt_trend(metrics.leads_delta_pct)}",
        f"   • কনফার্মড: {metrics.leads_confirmed} | কমপ্লিটেড: {metrics.leads_completed} (কনভার্সন: {metrics.conversion_rate_pct:.1f}%)",
    ]

    if metrics.feedback_count > 0:
        rating_str = f"{metrics.avg_rating:.2f}/5 ⭐" if metrics.avg_rating is not None else "N/A"
        lines.append(
            f"⭐ রোগী/কাস্টমার ফিডব্যাক: {rating_str} ({metrics.feedback_count}টি — পজিটিভ {metrics.positive_feedback}, নেগেটিভ {metrics.negative_feedback})"
        )

    lines.append(
        f"⚡ অটোমেশন সাফল্য: ফলো-আপ {metrics.followups_sent} | রিমাইন্ডার {metrics.reminders_sent} | রিট্রাই রিকভার {metrics.retries_recovered}"
    )
    if metrics.guardrail_saves or metrics.abuse_blocked:
        lines.append(
            f"🛡️ সুরক্ষা: গার্ডরেইল {metrics.guardrail_saves}টি | স্প্যাম ব্লক {metrics.abuse_blocked}টি"
        )
    if metrics.peak_hour_local is not None:
        lines.append(f"⏰ সবচেয়ে ব্যস্ত সময়: {metrics.peak_hour_local:02d}:00–{(metrics.peak_hour_local + 1) % 24:02d}:00 ({metrics.timezone_name})")

    return "\n".join(lines)


async def send_weekly_report_if_due(
    db: Any,
    *,
    now_utc: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Send the Bengali Weekly Executive Growth Report to Telegram once per ISO week."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if not force and settings.get("weekly_report_enabled", "true") == "false":
        return {"sent": False, "reason": "disabled"}

    now = now_utc or _utc_now()
    tz_name = settings.get("business_timezone") or DEFAULT_TIMEZONE
    tz = _resolve_tz(tz_name)
    local_now = now.astimezone(tz)
    iso_year, iso_wk, _ = local_now.isocalendar()
    iso_week_key = f"{iso_year}-W{iso_wk:02d}"

    target_weekday = _safe_int(settings.get("weekly_report_weekday"), 4, 0, 6)
    target_hour = _safe_int(settings.get("weekly_report_hour"), 21, 0, 23)

    if not force and (local_now.weekday() != target_weekday or local_now.hour < target_hour):
        return {"sent": False, "reason": "not_due_yet", "iso_week": iso_week_key}

    with db.connect() as conn:
        already = conn.execute(
            "SELECT iso_week FROM weekly_report_runs WHERE iso_week = ?",
            (iso_week_key,),
        ).fetchone()
    if already and not force:
        return {"sent": False, "reason": "already_sent_this_week", "iso_week": iso_week_key}

    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return {"sent": False, "reason": "telegram_not_configured", "iso_week": iso_week_key}

    metrics = collect_weekly_metrics(db, now_utc=now, tz_name=tz_name)
    report_text = format_weekly_report_bn(metrics, business_name=settings.get("business_name") or "")

    try:
        await telegram_client.send_telegram_alert(
            bot_token=bot_token,
            chat_id=chat_id,
            text=report_text,
        )
        with db.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO weekly_report_runs (iso_week, sent_at, summary_json)
                VALUES (?, ?, ?)
                """,
                (iso_week_key, _utc_iso(now), json.dumps(asdict(metrics), ensure_ascii=False)),
            )
        return {"sent": True, "iso_week": iso_week_key, "metrics": asdict(metrics)}
    except Exception as exc:
        logger.warning("Weekly growth report Telegram delivery failed: %s", exc)
        return {"sent": False, "reason": f"telegram_error: {exc}", "iso_week": iso_week_key}
