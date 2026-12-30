"""Autonomous Smart Follow-Up & Hot/Warm/Cold Lead Scoring Engine (v2.0).

Scores every contact dynamically (Hot / Warm / Cold), schedules gentle context-aware
Bengali follow-ups when interested leads go silent (strictly respecting quiet night
hours), and automatically cancels pending nudges the instant the customer replies or
human takeover is active.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import contact_profile, database as _db_mod, meta_client

_db_mod.DEFAULT_SETTINGS.setdefault("followup_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("followup_delay_hours", "2")

logger = logging.getLogger("omni_ai_hub.followup_engine")

DEFAULT_TIMEZONE = "Asia/Dhaka"
QUIET_START_HOUR = 22  # 10:00 PM — never send automated nudges at night
QUIET_END_HOUR = 8     # 8:00 AM
MAX_FOLLOWUP_STEPS = 2

_HOT_KEYWORDS = (
    "বুক", "বুকিং", "সিরিয়াল", "সিরিয়াল", "কনফার্ম", "আসবো", "আসব", "করাবো", "করাব",
    "অর্ডার", "কবে আসতে", "নাম্বার", "ফোন",
    "book", "booking", "serial", "confirm", "order", "appointment", "tomorrow", "friday", "saturday",
)

_WARM_KEYWORDS = (
    "খরচ", "ফি", "দাম", "কত", "ঠিকানা", "কোথায়", "কোথায়", "লোকেশন", "বয়স", "বয়স", "ডিভাইস",
    "price", "cost", "fee", "koto", "address", "location", "kothay", "device", "boyos",
)


@dataclass
class LeadScoreResult:
    tier: str  # "hot" | "warm" | "cold"
    score: int
    reasons: list[str] = field(default_factory=list)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def ensure_tables(db: Any) -> None:
    """Idempotently create scheduled_followups table in SQLite."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS scheduled_followups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id INTEGER NOT NULL,
                platform TEXT NOT NULL,
                external_id TEXT NOT NULL,
                step_number INTEGER NOT NULL DEFAULT 1,
                due_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                message_text TEXT NOT NULL,
                lead_tier TEXT NOT NULL DEFAULT 'warm',
                lead_score INTEGER NOT NULL DEFAULT 50,
                error_detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                sent_at TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_followups_status_due
                ON scheduled_followups(status, due_at);

            CREATE INDEX IF NOT EXISTS idx_followups_contact
                ON scheduled_followups(contact_id, status);
            """
        )


def compute_lead_score(
    *,
    contact: dict[str, Any],
    messages: list[dict[str, Any]],
    leads: list[dict[str, Any]] | None = None,
) -> LeadScoreResult:
    """Compute a 0-100 Hot/Warm/Cold conversion score for a contact."""
    score = 10
    reasons: list[str] = []

    inbound_msgs = [str(m.get("content") or "") for m in messages if m.get("direction") == "inbound"]
    combined = " ".join(inbound_msgs).lower()

    if len(inbound_msgs) >= 3:
        score += 15
        reasons.append(f"{len(inbound_msgs)} customer messages")
    elif len(inbound_msgs) == 2:
        score += 8

    hot_hits = sum(1 for kw in _HOT_KEYWORDS if kw in combined)
    warm_hits = sum(1 for kw in _WARM_KEYWORDS if kw in combined)

    if hot_hits > 0:
        score += min(35, 20 + hot_hits * 5)
        reasons.append("booking/serial intent")
    if warm_hits > 0:
        score += min(25, 12 + warm_hits * 4)
        reasons.append("pricing/location inquiry")

    contact_id = contact.get("id")
    matched_leads = [
        ld for ld in (leads or [])
        if contact_id is not None and ld.get("contact_id") == contact_id
    ]
    if matched_leads:
        score += 30
        reasons.append(f"captured {matched_leads[0].get('lead_type', 'lead')}")

    tags = str(contact.get("tags") or "").lower()
    if "vip" in tags or "hot" in tags or "booking" in tags:
        score += 15
        reasons.append("high-priority CRM tag")

    score = max(0, min(100, score))
    tier = "hot" if score >= 65 else ("warm" if score >= 30 else "cold")
    return LeadScoreResult(tier=tier, score=score, reasons=reasons)


def is_quiet_hours(now_utc: datetime | None = None, tz_name: str = DEFAULT_TIMEZONE) -> bool:
    """Return True during night quiet hours (10 PM - 8 AM local time)."""
    try:
        tz = ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    except Exception:
        tz = timezone(timedelta(hours=6))
    local_dt = (now_utc or _utc_now()).astimezone(tz)
    return local_dt.hour >= QUIET_START_HOUR or local_dt.hour < QUIET_END_HOUR


def _build_followup_message(contact: dict[str, Any], lead_score: LeadScoreResult, step: int) -> str:
    name = str(contact.get("display_name") or "").strip()
    is_real = name and not contact_profile.is_placeholder_name(
        name,
        external_id=str(contact.get("external_id") or ""),
        platform=str(contact.get("platform") or ""),
    )
    greeting = f"আসসালামু আলাইকুম {name} ভাইয়া," if is_real else "আসসালামু আলাইকুম ভাইয়া,"

    if lead_score.tier == "hot":
        if step == 1:
            return (
                f"{greeting} আপনার সিরিয়াল বা সময়টা কি কনফার্ম করে রাখবো? "
                "যেকোনো প্রশ্ন থাকলে বা বুকিং দিতে চাইলে এখানে মেসেজ দিলেই হবে ইনশাআল্লাহ।"
            )
        return (
            f"{greeting} আশা করি ভালো আছেন। আপনার সুবিধামতো কোনো দিনে সিরিয়াল নিতে চাইলে জানালে আমরা স্লট রিজার্ভ করে রাখবো।"
        )

    if step == 1:
        return (
            f"{greeting} আমাদের সার্ভিস, খরচ বা কাটখাল বাজার (মিঠামইন, কিশোরগঞ্জ) লোকেশন সম্পর্কে আর কোনো কিছু জানার থাকলে নিঃসংকোচে জিজ্ঞেস করতে পারেন।"
        )
    return (
        f"{greeting} পরবর্তীতে কখনো প্রয়োজন হলে বা পরামর্শের দরকার হলে আমাদের ইনবক্সে মেসেজ দেবেন। ধন্যবাদ।"
    )


def cancel_pending_followups(db: Any, contact_id: int, reason: str = "customer_replied") -> int:
    """Cancel all pending automated follow-ups for a contact."""
    ensure_tables(db)
    with db.connect() as conn:
        cur = conn.execute(
            """
            UPDATE scheduled_followups
            SET status = 'cancelled', error_detail = ?
            WHERE contact_id = ? AND status = 'pending'
            """,
            (reason, contact_id),
        )
        return int(cur.rowcount or 0)


def schedule_followup_if_eligible(
    db: Any,
    *,
    contact: dict[str, Any],
    messages: list[dict[str, Any]],
    leads: list[dict[str, Any]] | None,
    settings: dict[str, str],
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Schedule a smart follow-up if the contact is Warm/Hot and not paused/completed."""
    if settings.get("followup_enabled", "true") == "false":
        return None
    if contact.get("ai_paused"):
        return None

    contact_id = int(contact["id"])
    matched_leads = [
        ld for ld in (leads or [])
        if ld.get("contact_id") == contact_id
    ]
    if matched_leads and matched_leads[0].get("status") in ("confirmed", "completed", "cancelled"):
        return None

    score_res = compute_lead_score(contact=contact, messages=messages, leads=leads)
    if score_res.tier == "cold":
        return None

    ensure_tables(db)
    with db.connect() as conn:
        sent_count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scheduled_followups WHERE contact_id = ? AND status = 'sent'",
            (contact_id,),
        ).fetchone()
        sent_count = int(sent_count_row["cnt"] or 0)
        if sent_count >= MAX_FOLLOWUP_STEPS:
            return None

        # Replace any existing pending follow-up with a freshly timed one
        conn.execute(
            "UPDATE scheduled_followups SET status = 'cancelled', error_detail = 'rescheduled' WHERE contact_id = ? AND status = 'pending'",
            (contact_id,),
        )

        next_step = sent_count + 1
        try:
            base_hours = float(settings.get("followup_delay_hours") or ("2" if score_res.tier == "hot" else "12"))
        except ValueError:
            base_hours = 2.0 if score_res.tier == "hot" else 12.0
        delay_hours = max(0.25, min(72.0, base_hours * (1.0 if next_step == 1 else 4.0)))
        due_dt = (now_utc or _utc_now()) + timedelta(hours=delay_hours)
        msg_text = _build_followup_message(contact, score_res, next_step)

        cur = conn.execute(
            """
            INSERT INTO scheduled_followups (
                contact_id, platform, external_id, step_number, due_at,
                status, message_text, lead_tier, lead_score, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                contact_id,
                str(contact["platform"]),
                str(contact["external_id"]),
                next_step,
                _utc_iso(due_dt),
                msg_text,
                score_res.tier,
                score_res.score,
                _utc_iso(now_utc),
            ),
        )
        row = conn.execute("SELECT * FROM scheduled_followups WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row) if row else None


def list_followups(db: Any, *, status: str | None = None, contact_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    ensure_tables(db)
    sql = "SELECT * FROM scheduled_followups WHERE 1=1"
    params: list[Any] = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if contact_id is not None:
        sql += " AND contact_id = ?"
        params.append(contact_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


async def process_due_followups(
    db: Any,
    *,
    realtime: Any = None,
    now_utc: datetime | None = None,
    ignore_quiet_hours: bool = False,
) -> dict[str, int]:
    """Dispatch all due pending follow-ups safely (respecting quiet hours & AI pause state)."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true" or settings.get("followup_enabled", "true") == "false":
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0}

    tz_name = settings.get("business_timezone") or DEFAULT_TIMEZONE
    if not ignore_quiet_hours and is_quiet_hours(now_utc, tz_name):
        return {"checked": 0, "sent": 0, "skipped": 0, "failed": 0}

    now_iso = _utc_iso(now_utc)
    with db.connect() as conn:
        due_rows = conn.execute(
            """
            SELECT * FROM scheduled_followups
            WHERE status = 'pending' AND due_at <= ?
            ORDER BY due_at ASC
            LIMIT 25
            """,
            (now_iso,),
        ).fetchall()

    sent = 0
    skipped = 0
    failed = 0
    for row in due_rows:
        fup = dict(row)
        contact = db.get_contact(int(fup["contact_id"]))
        if not contact or contact.get("ai_paused"):
            with db.connect() as conn:
                conn.execute(
                    "UPDATE scheduled_followups SET status = 'cancelled', error_detail = 'paused_or_missing' WHERE id = ?",
                    (fup["id"],),
                )
            skipped += 1
            continue

        try:
            if fup["platform"] == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=fup["external_id"],
                    text=fup["message_text"],
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=fup["external_id"],
                    text=fup["message_text"],
                )

            rec_msg = db.record_message(
                contact_id=int(fup["contact_id"]),
                platform=fup["platform"],
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=fup["message_text"],
                status="sent",
            )
            with db.connect() as conn:
                conn.execute(
                    "UPDATE scheduled_followups SET status = 'sent', sent_at = ? WHERE id = ?",
                    (_utc_iso(now_utc), fup["id"]),
                )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": rec_msg})
            db.add_webhook_log(
                fup["platform"],
                "followup_sent",
                200,
                f"Sent step-{fup['step_number']} ({fup['lead_tier']}) follow-up to {contact['display_name']}",
            )
            sent += 1
        except Exception as exc:
            logger.warning("Follow-up #%s delivery failed: %s", fup["id"], exc)
            with db.connect() as conn:
                conn.execute(
                    "UPDATE scheduled_followups SET status = 'failed', error_detail = ? WHERE id = ?",
                    (str(exc)[:240], fup["id"]),
                )
            failed += 1

    return {"checked": len(due_rows), "sent": sent, "skipped": skipped, "failed": failed}
