"""Smart Appointment Pre-Visit Reminder & No-Show Prevention Engine (v2.5.0).

Automatically parses Bengali, Banglish, and English visit dates from captured
clinic/service appointments (`leads` where `lead_type='appointment'`), dispatches
polite Bengali pre-visit reminders on WhatsApp/Messenger (day-before evening or
same-day morning, strictly respecting quiet night hours and Human Takeover pause),
and sends an idempotent once-per-morning Today's Appointments Roster to Telegram.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import database as _db_mod, followup_engine, meta_client, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("appointment_reminders_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("appointment_reminder_hour", "9")
_db_mod.DEFAULT_SETTINGS.setdefault("appointment_telegram_morning_roster", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("appointment_roster_last_date", "")

logger = logging.getLogger("omni_ai_hub.appointment_reminders")

DEFAULT_TIMEZONE = "Asia/Dhaka"
DEFAULT_VERIFIED_ADDRESS = "কাটখাল, মিঠামইন, কিশোরগঞ্জ"

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_ISO_DATE_RE = re.compile(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b")
_DMY_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[-/](0?[1-9]|1[0-2])[-/](20\d{2})\b")

_WEEKDAY_PATTERNS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (0, ("সোমবার", "সোম বার", "monday", "sombar")),
    (1, ("মঙ্গলবার", "মঙ্গল বার", "tuesday", "mongolbar")),
    (2, ("বুধবার", "বুধ বার", "wednesday", "budhbar")),
    (3, ("বৃহস্পতিবার", "বৃহস্পতি বার", "thursday", "brihospotibar")),
    (4, ("শুক্রবার", "শুক্র বার", "friday", "shukrobar")),
    (5, ("শনিবার", "শনি বার", "saturday", "shonibar")),
    (6, ("রবিবার", "রবি বার", "sunday", "robibar")),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def _get_zone(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo((tz_name or DEFAULT_TIMEZONE).strip())
    except Exception:
        return ZoneInfo(DEFAULT_TIMEZONE)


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


def parse_visit_date(text: str, reference_dt_local: datetime) -> date | None:
    """Resolve an appointment visit date from Bengali, Banglish, or English text."""
    raw = (text or "").translate(_BN_DIGITS).strip()
    if not raw:
        return None

    m_iso = _ISO_DATE_RE.search(raw)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass

    m_dmy = _DMY_DATE_RE.search(raw)
    if m_dmy:
        try:
            return date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            pass

    low = raw.lower()
    ref_date = reference_dt_local.date()

    if any(tok in low for tok in ("পরশু", "porshu", "day after tomorrow")):
        return ref_date + timedelta(days=2)
    if any(tok in low for tok in ("আগামীকাল", "কালকে", "tomorrow", "kalke", "agamikal")):
        return ref_date + timedelta(days=1)
    if re.search(r"(?:^|\s)কাল(?:\s|$|[,.!?])", low):
        return ref_date + timedelta(days=1)
    if any(tok in low for tok in ("আজকে", "today", "ajke")) or re.search(r"(?:^|\s)আজ(?:\s|$|[,.!?])", low):
        return ref_date

    for target_wd, markers in _WEEKDAY_PATTERNS:
        if any(m in low for m in markers):
            delta = (target_wd - ref_date.weekday()) % 7
            return ref_date + timedelta(days=delta)

    return None


def ensure_tables(db: Any) -> None:
    """Idempotently create appointment_reminder_log table in SQLite."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS appointment_reminder_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                contact_id INTEGER,
                visit_date TEXT NOT NULL,
                reminder_kind TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sent',
                error_detail TEXT NOT NULL DEFAULT '',
                sent_at TEXT NOT NULL,
                UNIQUE(lead_id, reminder_kind)
            );

            CREATE INDEX IF NOT EXISTS idx_appt_reminder_visit
                ON appointment_reminder_log(visit_date, status);
            """
        )


def _build_reminder_message(
    *,
    customer_name: str,
    business_name: str,
    address: str,
    maps_url: str,
    reminder_kind: str,
    visit_date: date,
) -> str:
    greeting_name = f" {customer_name.strip()}" if (customer_name or "").strip() else ""
    day_phrase = "আজ" if reminder_kind == "same_day" else "আগামীকাল"
    clinic = (business_name or "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার").strip()
    loc = (address or DEFAULT_VERIFIED_ADDRESS).strip()

    lines = [
        f"আসসালামু আলাইকুম{greeting_name}।",
        f"আপনার {day_phrase} ({visit_date.isoformat()}) {clinic}-এ অ্যাপয়েন্টমেন্ট/সিরিয়ালের কথা মনে করিয়ে দেওয়ার জন্য এই মেসেজটি পাঠানো হলো।",
        f"ঠিকানা: {loc}",
    ]
    if maps_url:
        lines.append(f"লোকেশন ম্যাপ: {maps_url}")
    lines.append('আসার আগে অনুগ্রহ করে "হ্যাঁ" লিখে কনফার্ম করলে আমরা আপনার সিরিয়াল প্রস্তুত রাখব। কোনো সময় পরিবর্তনের প্রয়োজন হলে জানাবেন।')
    return "\n".join(lines)


def _format_morning_roster(
    *,
    business_name: str,
    today_local: date,
    appointments: list[dict[str, Any]],
) -> str:
    lines = [
        f"📅 [TODAY'S APPOINTMENTS] {business_name or 'OmniAI Hub'} ({today_local.isoformat()})",
        f"মোট অ্যাপয়েন্টমেন্ট: {len(appointments)}টি",
        "",
    ]
    for idx, item in enumerate(appointments[:20], start=1):
        name = item.get("customer_name") or "অজানা"
        phone = item.get("phone") or "-"
        status = item.get("status") or "new"
        note = (item.get("notes") or item.get("product") or "").strip()[:80]
        lines.append(f"{idx}. {name} ({phone}) [{status}] — {note}")
    return "\n".join(lines)


async def process_appointment_reminders(
    db: Any,
    *,
    realtime: Any = None,
    now_utc: datetime | None = None,
    ignore_quiet_hours: bool = False,
) -> dict[str, Any]:
    """Dispatch due Bengali pre-visit appointment reminders and morning Telegram roster."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true" or settings.get("appointment_reminders_enabled", "true") == "false":
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0, "roster_sent": False}

    now = now_utc or _utc_now()
    tz_name = settings.get("business_timezone") or DEFAULT_TIMEZONE
    if not ignore_quiet_hours and followup_engine.is_quiet_hours(now, tz_name):
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0, "roster_sent": False}

    tz = _get_zone(tz_name)
    now_local = now.astimezone(tz)
    today_local = now_local.date()
    tomorrow_local = today_local + timedelta(days=1)
    reminder_hour = _safe_int(settings.get("appointment_reminder_hour"), 9, 6, 20)

    cutoff_30d = _utc_iso(now - timedelta(days=30))
    with db.connect() as conn:
        lead_rows = conn.execute(
            """
            SELECT * FROM leads
            WHERE lead_type = 'appointment'
              AND status IN ('new', 'confirmed')
              AND created_at >= ?
            ORDER BY id ASC
            LIMIT 100
            """,
            (cutoff_30d,),
        ).fetchall()

        already_logged = {
            (int(r["lead_id"]), str(r["reminder_kind"]))
            for r in conn.execute("SELECT lead_id, reminder_kind FROM appointment_reminder_log").fetchall()
        }

    business_name = (settings.get("business_name") or "").strip()
    verified_address = (settings.get("clinic_verified_address") or DEFAULT_VERIFIED_ADDRESS).strip()
    maps_url = (settings.get("clinic_maps_url") or settings.get("google_maps_url") or "").strip()

    checked = 0
    sent = 0
    skipped = 0
    failed = 0
    todays_appointments: list[dict[str, Any]] = []

    for row in lead_rows:
        lead = dict(row)
        checked += 1
        created_utc = _parse_iso(lead.get("created_at", "")) or now
        created_local = created_utc.astimezone(tz)
        combined_text = " ".join(
            part for part in (lead.get("notes", ""), lead.get("product", ""), lead.get("address", "")) if part
        )
        visit_date = parse_visit_date(combined_text, created_local)
        if visit_date is None:
            skipped += 1
            continue

        if visit_date == today_local:
            todays_appointments.append(lead)

        reminder_kind: str | None = None
        if visit_date == today_local and now_local.hour >= reminder_hour:
            reminder_kind = "same_day"
        elif visit_date == tomorrow_local and now_local.hour >= 17:
            reminder_kind = "day_before"
        else:
            continue

        lead_id = int(lead["id"])
        if (lead_id, reminder_kind) in already_logged:
            skipped += 1
            continue

        contact_id = lead.get("contact_id")
        platform = str(lead.get("platform") or "")
        if not contact_id or platform not in ("whatsapp", "messenger"):
            skipped += 1
            continue

        contact = db.get_contact(int(contact_id))
        if not contact or contact.get("ai_paused"):
            skipped += 1
            continue

        msg_text = _build_reminder_message(
            customer_name=lead.get("customer_name") or contact.get("display_name") or "",
            business_name=business_name,
            address=verified_address,
            maps_url=maps_url,
            reminder_kind=reminder_kind,
            visit_date=visit_date,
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
                    INSERT OR REPLACE INTO appointment_reminder_log (
                        lead_id, contact_id, visit_date, reminder_kind, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, ?, 'sent', '', ?)
                    """,
                    (lead_id, int(contact_id), visit_date.isoformat(), reminder_kind, _utc_iso(now)),
                )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": int(contact_id), "message": rec_msg})
            db.add_webhook_log(
                platform,
                "appointment_reminder_sent",
                200,
                f"Sent {reminder_kind} reminder for lead #{lead_id} ({visit_date.isoformat()})",
            )
            sent += 1
        except Exception as exc:
            logger.warning("Appointment reminder for lead #%s failed: %s", lead_id, exc)
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO appointment_reminder_log (
                        lead_id, contact_id, visit_date, reminder_kind, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, ?, 'failed', ?, ?)
                    """,
                    (lead_id, int(contact_id), visit_date.isoformat(), reminder_kind, str(exc)[:240], _utc_iso(now)),
                )
            failed += 1

    # Morning Admin Telegram Roster (idempotent once per local day)
    roster_sent = False
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    last_roster_date = (settings.get("appointment_roster_last_date") or "").strip()

    if (
        settings.get("appointment_telegram_morning_roster", "true") != "false"
        and todays_appointments
        and now_local.hour >= reminder_hour
        and last_roster_date != today_local.isoformat()
        and bot_token
        and chat_id
    ):
        roster_text = _format_morning_roster(
            business_name=business_name,
            today_local=today_local,
            appointments=todays_appointments,
        )
        try:
            await telegram_client.send_telegram_alert(
                bot_token=bot_token,
                chat_id=chat_id,
                text=roster_text,
            )
            db.update_settings({"appointment_roster_last_date": today_local.isoformat()})
            roster_sent = True
        except Exception as exc:
            logger.warning("Morning appointment roster Telegram send failed: %s", exc)

    return {
        "checked": checked,
        "sent": sent,
        "skipped": skipped,
        "failed": failed,
        "todays_count": len(todays_appointments),
        "roster_sent": roster_sent,
    }
