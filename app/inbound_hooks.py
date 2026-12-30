"""Real-Time Inbound Reply-Loop Closure Hooks (v2.7.0).

Closes the autonomous customer lifecycle loop whenever a customer replies on
WhatsApp or Facebook Messenger after receiving a proactive outreach message:
  1. Appointment Reminder Reply Closure:
     - Customer replies with confirmation ("হ্যাঁ", "জি", "আসবো", "কনফার্ম", "yes", "ok")
       within 36 hours of a pre-visit reminder -> auto-updates `leads.status` from
       `new` to `confirmed` and notifies Admin on Telegram.
     - Customer replies with reschedule/cancellation intent ("আসতে পারবো না", "বাতিল",
       "ক্যানসেল", "পরে আসবো", "cancel", "reschedule") -> tags `leads.notes` and
       alerts Admin on Telegram to reallocate the slot.
  2. Post-Visit Feedback Auto-Capture:
     - Customer replies within 72 hours of a `post_visit_care_log` check-in ->
       automatically records their 1–5 rating & sentiment in `post_visit_feedback`
       (once per completed lead) and triggers instant Telegram escalation if negative.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app import appointment_reminders, post_visit_care, telegram_client

logger = logging.getLogger("omni_ai_hub.inbound_hooks")

_CANCEL_OR_RESCHEDULE_MARKERS = (
    "আসতে পারবো না",
    "আসতে পারব না",
    "যেতে পারবো না",
    "যেতে পারব না",
    "পারবো না",
    "পারব না",
    "বাতিল",
    "ক্যানসেল",
    "পরে আসবো",
    "পরে আসব",
    "তারিখ পরিবর্তন",
    "সময় পরিবর্তন",
    "সময় পরিবর্তন",
    "cancel",
    "reschedule",
    "can't make it",
    "cannot come",
    "parbo na",
    "asbo na",
    "ashbo na",
)

_CONFIRM_MARKERS = (
    "হ্যাঁ",
    "হ্যা",
    "হাঁ",
    "জি",
    "জ্বি",
    "আসবো",
    "আসব",
    "আসছি",
    "কনফার্ম",
    "নিশ্চিত",
    "ঠিক আছে",
    "ইনশাআল্লাহ",
    "yes",
    "yeah",
    "yep",
    "ok",
    "okay",
    "confirm",
    "confirmed",
    "coming",
    "asbo",
    "ashbo",
    "ji",
    "haa",
    "inshallah",
)

_NEGATIVE_SHORT_RE = re.compile(r"^(?:না|না\s*ভাই|no|nope)[\s!.।]*$", re.I)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def classify_appointment_reply(text: str) -> str:
    """Classify a reply to an appointment reminder: 'confirm', 'reschedule_or_cancel', or 'none'."""
    raw = (text or "").strip()
    if not raw:
        return "none"
    low = raw.lower()

    # Check cancellation / reschedule first so "আগামীকাল আসতে পারবো না" never matches "আসবো"
    if _NEGATIVE_SHORT_RE.match(low) or any(tok in low for tok in _CANCEL_OR_RESCHEDULE_MARKERS):
        return "reschedule_or_cancel"

    for tok in _CONFIRM_MARKERS:
        if tok.isascii():
            if re.search(rf"(?:^|\b){re.escape(tok)}(?:\b|$)", low):
                return "confirm"
        elif tok in low:
            return "confirm"

    return "none"


async def _notify_telegram_safely(settings: dict[str, str], text: str) -> bool:
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return False
    try:
        await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=text)
        return True
    except Exception as exc:
        logger.warning("Inbound lifecycle Telegram alert failed: %s", exc)
        return False


async def process_inbound_lifecycle_hooks(
    db: Any,
    *,
    contact: dict[str, Any],
    platform: str,
    message_text: str,
    settings: dict[str, str],
    realtime: Any = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Run real-time appointment confirmation and post-visit feedback capture hooks."""
    text = (message_text or "").strip()
    result: dict[str, Any] = {
        "appointment_action": "none",
        "appointment_lead_id": None,
        "feedback_captured": False,
        "feedback": None,
    }
    if not text or not contact or not contact.get("id"):
        return result

    contact_id = int(contact["id"])
    now = now_utc or _utc_now()
    business_name = (settings.get("business_name") or "OmniAI Hub").strip()
    customer_name = (contact.get("display_name") or contact.get("external_id") or f"Contact #{contact_id}").strip()

    # 1. Appointment Reminder Reply Closure (within 36h of a sent reminder)
    appointment_reminders.ensure_tables(db)
    cutoff_36h = _utc_iso(now - timedelta(hours=36))
    with db.connect() as conn:
        rem_row = conn.execute(
            """
            SELECT r.lead_id, r.visit_date, l.status AS lead_status, l.notes AS lead_notes,
                   l.customer_name AS lead_customer_name, l.phone AS lead_phone
            FROM appointment_reminder_log r
            JOIN leads l ON l.id = r.lead_id
            WHERE r.contact_id = ?
              AND r.status = 'sent'
              AND r.sent_at >= ?
              AND l.status IN ('new', 'confirmed')
            ORDER BY r.id DESC
            LIMIT 1
            """,
            (contact_id, cutoff_36h),
        ).fetchone()

    if rem_row is not None:
        intent = classify_appointment_reply(text)
        lead_id = int(rem_row["lead_id"])
        visit_date = str(rem_row["visit_date"] or "")
        lead_status = str(rem_row["lead_status"] or "new")
        lead_notes = str(rem_row["lead_notes"] or "")
        lead_cname = str(rem_row["lead_customer_name"] or customer_name)
        lead_phone = str(rem_row["lead_phone"] or "-")

        if intent == "confirm" and lead_status == "new":
            updated = db.update_lead(lead_id, status="confirmed")
            db.add_webhook_log(
                platform,
                "appointment_confirmed_by_customer",
                200,
                f"Lead #{lead_id} ({lead_cname}) auto-confirmed visit ({visit_date}) via customer reply",
            )
            if realtime is not None and updated:
                await realtime.broadcast("lead_updated", {"lead": updated})
            await _notify_telegram_safely(
                settings,
                (
                    f"✅ [APPOINTMENT CONFIRMED] {business_name}\n"
                    f"Customer: {lead_cname} ({lead_phone})\n"
                    f"Visit Date: {visit_date}\n"
                    f"Reply: {text[:200]}"
                ),
            )
            result["appointment_action"] = "confirmed"
            result["appointment_lead_id"] = lead_id

        elif intent == "reschedule_or_cancel":
            tag = "[Customer requested reschedule/cancel]"
            if tag not in lead_notes:
                new_notes = f"{lead_notes} | {tag}".strip(" |")
                updated = db.update_lead(lead_id, notes=new_notes)
                if realtime is not None and updated:
                    await realtime.broadcast("lead_updated", {"lead": updated})
            db.add_webhook_log(
                platform,
                "appointment_reschedule_requested",
                200,
                f"Lead #{lead_id} ({lead_cname}) requested reschedule/cancel for {visit_date}",
            )
            await _notify_telegram_safely(
                settings,
                (
                    f"🔄 [APPOINTMENT RESCHEDULE/CANCEL] {business_name}\n"
                    f"Customer: {lead_cname} ({lead_phone})\n"
                    f"Visit Date: {visit_date}\n"
                    f"Reply: {text[:250]}\n"
                    "অনুগ্রহ করে সিরিয়াল আপডেট করে নিন।"
                ),
            )
            result["appointment_action"] = "reschedule_or_cancel"
            result["appointment_lead_id"] = lead_id

    # 2. Post-Visit Feedback Auto-Capture (within 72h of a sent care check-in, once per lead)
    post_visit_care.ensure_tables(db)
    cutoff_72h = _utc_iso(now - timedelta(hours=72))
    with db.connect() as conn:
        care_row = conn.execute(
            """
            SELECT c.lead_id
            FROM post_visit_care_log c
            LEFT JOIN post_visit_feedback f
              ON f.lead_id = c.lead_id AND f.contact_id = c.contact_id
            WHERE c.contact_id = ?
              AND c.status = 'sent'
              AND c.sent_at >= ?
              AND f.id IS NULL
            ORDER BY c.id DESC
            LIMIT 1
            """,
            (contact_id, cutoff_72h),
        ).fetchone()

    if care_row is not None:
        care_lead_id = int(care_row["lead_id"])
        fb = await post_visit_care.record_customer_feedback(
            db,
            contact_id=contact_id,
            message_text=text,
            lead_id=care_lead_id,
            now_utc=now,
        )
        db.add_webhook_log(
            platform,
            "post_visit_feedback_captured",
            200,
            f"Captured post-visit feedback for lead #{care_lead_id} (sentiment={fb['sentiment']}, rating={fb['rating']})",
        )
        result["feedback_captured"] = True
        result["feedback"] = fb

    return result
