"""Post-Visit Care Check-In & Patient Feedback / Review Collector (v2.6.0).

Automatically follows up once with customers 24 hours after an appointment or order
is marked `completed` in `leads`:
  1. Sends a warm, polite Bengali post-visit care check-in on WhatsApp/Messenger
     (including an optional verified Google Maps review link if configured), strictly
     respecting quiet night hours (`22:00–08:00 Asia/Dhaka`), Human-Takeover pause,
     and a 7-day freshness window so old historical leads are never spammed.
  2. Parses incoming Bengali/Banglish/English ratings (`1–5` / `১–৫`) and sentiment
     into `post_visit_feedback` and immediately alerts Admin on Telegram if a patient
     reports low satisfaction (`rating <= 2` or negative sentiment).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app import database as _db_mod, followup_engine, meta_client, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("post_visit_care_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("post_visit_delay_hours", "24")
_db_mod.DEFAULT_SETTINGS.setdefault("post_visit_max_age_days", "7")

logger = logging.getLogger("omni_ai_hub.post_visit_care")

DEFAULT_TIMEZONE = "Asia/Dhaka"
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_RATING_RE = re.compile(r"(?:^|\s)([1-5])(?:\s*/\s*5|\s*(?:star|stars|স্টার|তারা|পয়েন্ট))?(?:\s|$|[,.!?])", re.I)

_POSITIVE_MARKERS = (
    "ভালো", "ভাল", "আলহামদুলিল্লাহ", "ধন্যবাদ", "খুব সুন্দর", "সন্তুষ্ট", "চমৎকার", "অসাধারণ",
    "good", "great", "excellent", "thanks", "thank you", "alhamdulillah", "valo", "bhalo",
)
_NEGATIVE_MARKERS = (
    "খারাপ", "সমস্যা", "ব্যথা", "রক্ত", "অস্বস্তি", "বিরক্ত", "বাজে", "ভালো না", "ভাল না",
    "bad", "poor", "pain", "bleeding", "problem", "issue", "worst", "kharap",
)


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
    """Idempotently create post_visit_care_log and post_visit_feedback tables."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS post_visit_care_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL UNIQUE,
                contact_id INTEGER,
                lead_type TEXT NOT NULL DEFAULT 'appointment',
                status TEXT NOT NULL DEFAULT 'sent',
                error_detail TEXT NOT NULL DEFAULT '',
                sent_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS post_visit_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER,
                contact_id INTEGER NOT NULL,
                rating INTEGER,
                sentiment TEXT NOT NULL DEFAULT 'neutral',
                comment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_post_visit_feedback_contact
                ON post_visit_feedback(contact_id, created_at);
            """
        )


def parse_feedback_signal(text: str) -> dict[str, Any]:
    """Extract optional 1-5 rating and sentiment from a Bengali/Banglish/English reply."""
    normalized = (text or "").translate(_BN_DIGITS).strip()
    low = normalized.lower()

    rating: int | None = None
    m = _RATING_RE.search(normalized)
    if m:
        try:
            rating = int(m.group(1))
        except ValueError:
            rating = None

    has_neg = any(tok in low for tok in _NEGATIVE_MARKERS)
    has_pos = any(tok in low for tok in _POSITIVE_MARKERS)

    if (rating is not None and rating <= 2) or (has_neg and not has_pos):
        sentiment = "negative"
    elif (rating is not None and rating >= 4) or (has_pos and not has_neg):
        sentiment = "positive"
    else:
        sentiment = "neutral"

    return {"rating": rating, "sentiment": sentiment}


def _build_care_message(
    *,
    customer_name: str,
    business_name: str,
    lead_type: str,
    maps_url: str,
) -> str:
    greeting_name = f" {customer_name.strip()}" if (customer_name or "").strip() else ""
    clinic = (business_name or "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার").strip()

    if lead_type == "appointment":
        lines = [
            f"আসসালামু আলাইকুম{greeting_name}।",
            f"{clinic} থেকে খোঁজ নিচ্ছি — আমাদের এখানে ভিজিট/সেবা নেওয়ার পর এখন কেমন আছেন?",
            "কোনো প্রশ্ন, পরামর্শ বা অস্বস্তি থাকলে নির্দ্বিধায় এখানে মেসেজ দিন, আমরা দ্রুত সহায়তা করব।",
            "আমাদের সেবা আপনার কেমন লেগেছে তা ১ থেকে ৫ এর মধ্যে জানিয়ে দিলে আমরা কৃতজ্ঞ থাকব।",
        ]
    else:
        lines = [
            f"আসসালামু আলাইকুম{greeting_name}।",
            f"{clinic} থেকে আপনার অর্ডার/সেবাটি কেমন লেগেছে তা জানতে এই মেসেজটি পাঠানো হলো।",
            "কোনো সহায়তার প্রয়োজন হলে জানাবেন, আর ১ থেকে ৫ এর মধ্যে আপনার মতামত দিলে আমরা আরও ভালো সেবা দিতে পারব।",
        ]

    if maps_url:
        lines.append(f"ভালো লাগলে আমাদের Google Maps-এ একটি রিভিউ দিতে পারেন: {maps_url}")
    return "\n".join(lines)


async def record_customer_feedback(
    db: Any,
    *,
    contact_id: int,
    message_text: str,
    lead_id: int | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Store parsed post-visit feedback and alert Admin on Telegram if negative."""
    ensure_tables(db)
    signal = parse_feedback_signal(message_text)
    now_iso = _utc_iso(now_utc)

    with db.connect() as conn:
        if lead_id is None:
            row = conn.execute(
                """
                SELECT lead_id FROM post_visit_care_log
                WHERE contact_id = ? AND status = 'sent'
                ORDER BY id DESC LIMIT 1
                """,
                (contact_id,),
            ).fetchone()
            if row:
                lead_id = int(row["lead_id"])

        cur = conn.execute(
            """
            INSERT INTO post_visit_feedback (lead_id, contact_id, rating, sentiment, comment, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (lead_id, contact_id, signal["rating"], signal["sentiment"], (message_text or "").strip()[:500], now_iso),
        )
        fb_id = int(cur.lastrowid)

    alert_sent = False
    if signal["sentiment"] == "negative":
        settings = db.get_all_settings(masked=False)
        bot_token = (settings.get("telegram_bot_token") or "").strip()
        chat_id = (settings.get("telegram_chat_id") or "").strip()
        if bot_token and chat_id:
            contact = db.get_contact(contact_id) or {}
            cname = contact.get("display_name") or contact.get("external_id") or f"Contact #{contact_id}"
            rating_str = f"{signal['rating']}/5" if signal["rating"] is not None else "N/A"
            alert_text = (
                f"🩺⚠️ [POST-VISIT NEGATIVE FEEDBACK] {settings.get('business_name') or 'OmniAI Hub'}\n"
                f"Customer: {cname}\n"
                f"Rating: {rating_str}\n"
                f"Message: {(message_text or '').strip()[:350]}\n"
                "অনুগ্রহ করে দ্রুত যোগাযোগ করে খোঁজ নিন।"
            )
            try:
                await telegram_client.send_telegram_alert(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text=alert_text,
                )
                alert_sent = True
            except Exception as exc:
                logger.warning("Negative feedback Telegram alert failed: %s", exc)

    return {
        "id": fb_id,
        "lead_id": lead_id,
        "contact_id": contact_id,
        "rating": signal["rating"],
        "sentiment": signal["sentiment"],
        "alert_sent": alert_sent,
    }


async def process_post_visit_care(
    db: Any,
    *,
    realtime: Any = None,
    now_utc: datetime | None = None,
    ignore_quiet_hours: bool = False,
) -> dict[str, int]:
    """Send idempotent Bengali post-visit care check-ins for recently completed leads."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true" or settings.get("post_visit_care_enabled", "true") == "false":
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0}

    now = now_utc or _utc_now()
    tz_name = settings.get("business_timezone") or DEFAULT_TIMEZONE
    if not ignore_quiet_hours and followup_engine.is_quiet_hours(now, tz_name):
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0}

    delay_hours = _safe_int(settings.get("post_visit_delay_hours"), 24, 1, 168)
    max_age_days = _safe_int(settings.get("post_visit_max_age_days"), 7, 1, 60)

    eligible_before = _utc_iso(now - timedelta(hours=delay_hours))
    eligible_after = _utc_iso(now - timedelta(days=max_age_days))

    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT l.*
            FROM leads l
            LEFT JOIN post_visit_care_log p ON p.lead_id = l.id
            WHERE l.status = 'completed'
              AND l.lead_type IN ('appointment', 'order')
              AND l.updated_at <= ?
              AND l.updated_at >= ?
              AND p.id IS NULL
            ORDER BY l.updated_at ASC
            LIMIT 25
            """,
            (eligible_before, eligible_after),
        ).fetchall()

    business_name = (settings.get("business_name") or "").strip()
    maps_url = (settings.get("clinic_maps_url") or settings.get("google_maps_url") or "").strip()

    sent = 0
    skipped = 0
    failed = 0

    for row in rows:
        lead = dict(row)
        lead_id = int(lead["id"])
        contact_id = lead.get("contact_id")
        platform = str(lead.get("platform") or "")

        if not contact_id or platform not in ("whatsapp", "messenger"):
            skipped += 1
            continue

        contact = db.get_contact(int(contact_id))
        if not contact or contact.get("ai_paused"):
            skipped += 1
            continue

        msg_text = _build_care_message(
            customer_name=lead.get("customer_name") or contact.get("display_name") or "",
            business_name=business_name,
            lead_type=str(lead.get("lead_type") or "appointment"),
            maps_url=maps_url,
        )

        try:
            if platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=contact["external_id"],
                    text=msg_text,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=msg_text,
                )

            rec_msg = db.record_message(
                contact_id=int(contact_id),
                platform=platform,
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=msg_text,
                status="sent",
            )
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO post_visit_care_log (
                        lead_id, contact_id, lead_type, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, 'sent', '', ?)
                    """,
                    (lead_id, int(contact_id), str(lead.get("lead_type") or "appointment"), _utc_iso(now)),
                )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": int(contact_id), "message": rec_msg})
            db.add_webhook_log(
                platform,
                "post_visit_care_sent",
                200,
                f"Sent post-visit care check-in for completed lead #{lead_id}",
            )
            sent += 1
        except Exception as exc:
            logger.warning("Post-visit care for lead #%s failed: %s", lead_id, exc)
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO post_visit_care_log (
                        lead_id, contact_id, lead_type, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, 'failed', ?, ?)
                    """,
                    (lead_id, int(contact_id), str(lead.get("lead_type") or "appointment"), str(exc)[:240], _utc_iso(now)),
                )
            failed += 1

    return {"checked": len(rows), "sent": sent, "skipped": skipped, "failed": failed}
