"""Clinic Holiday / Closed-Date & Daily Appointment Slot Limit Guard (v2.23.0).

Unifies holiday/closed-date management with ``business_hours_closed_dates`` and
enforces configurable daily appointment slot caps so the AI assistant and staff
never book patients on closed clinic dates or overbooked days.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import appointment_reminders, business_hours

logger = logging.getLogger("omni.clinic_schedule_guard")

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT_TZ = "Asia/Dhaka"


def _resolve_tz(tz_name: str | None) -> tuple[ZoneInfo, str]:
    candidate = (tz_name or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        return ZoneInfo(candidate), candidate
    except Exception:
        return ZoneInfo(DEFAULT_TZ), DEFAULT_TZ


def parse_closed_dates_list(raw: str | list[str] | None) -> list[str]:
    """Return sorted, deduplicated ISO YYYY-MM-DD closed dates."""
    if raw is None:
        return []
    if isinstance(raw, list):
        tokens = [str(item).strip() for item in raw]
    else:
        tokens = [tok.strip() for tok in re.split(r"[,\n;\s]+", str(raw)) if tok.strip()]

    valid: set[str] = set()
    for token in tokens:
        if not _ISO_DATE_RE.match(token):
            continue
        try:
            parsed = date.fromisoformat(token)
            valid.add(parsed.isoformat())
        except ValueError:
            continue
    return sorted(valid)


def _safe_slot_limit(raw: Any) -> int:
    try:
        val = int(str(raw or "0").strip())
        return max(0, min(val, 500))
    except (TypeError, ValueError):
        return 0


def _extract_lead_visit_date(lead: dict[str, Any], ref_local: datetime) -> date | None:
    """Resolve an appointment lead's scheduled visit date."""
    combined = " ".join(
        part
        for part in (
            str(lead.get("notes") or ""),
            str(lead.get("product") or ""),
        )
        if part
    )
    if combined.strip():
        parsed = appointment_reminders.parse_visit_date(combined, ref_local)
        if parsed is not None:
            return parsed

    created_raw = str(lead.get("created_at") or "").strip()
    if len(created_raw) >= 10 and _ISO_DATE_RE.match(created_raw[:10]):
        try:
            return date.fromisoformat(created_raw[:10])
        except ValueError:
            return None
    return None


def count_active_appointments_by_date(
    db: Any,
    *,
    tz_name: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Count non-cancelled appointment leads grouped by ISO visit date."""
    tz, _ = _resolve_tz(tz_name)
    now_dt = now_utc or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    ref_local = now_dt.astimezone(tz)

    counts: dict[str, int] = {}
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, lead_type, status, notes, product, created_at
            FROM leads
            WHERE lead_type = 'appointment'
              AND status IN ('new', 'confirmed', 'completed')
            """
        ).fetchall()

    for row in rows:
        lead = dict(row)
        visit_dt = _extract_lead_visit_date(lead, ref_local)
        if visit_dt is None:
            continue
        iso = visit_dt.isoformat()
        counts[iso] = counts.get(iso, 0) + 1
    return counts


def find_next_available_date(
    start_date: date,
    *,
    closed_dates: set[date],
    booked_counts: dict[str, int],
    daily_slot_limit: int,
    max_lookahead_days: int = 30,
) -> str | None:
    """Return the earliest open ISO date on or after ``start_date``."""
    for offset in range(max_lookahead_days + 1):
        candidate = start_date + timedelta(days=offset)
        iso = candidate.isoformat()
        if candidate in closed_dates:
            continue
        if daily_slot_limit > 0 and booked_counts.get(iso, 0) >= daily_slot_limit:
            continue
        return iso
    return None


def check_date_availability(
    db: Any,
    settings: dict[str, str],
    target_date: str | date,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Check whether a specific clinic date is open and has remaining slots."""
    tz, tz_name = _resolve_tz(settings.get("business_hours_tz"))
    if isinstance(target_date, date):
        day = target_date
    else:
        day = date.fromisoformat(str(target_date).strip())

    closed_set = business_hours.parse_closed_dates(
        settings.get("business_hours_closed_dates", "")
    )
    daily_limit = _safe_slot_limit(settings.get("clinic_daily_slot_limit", "0"))
    booked_counts = count_active_appointments_by_date(db, tz_name=tz_name, now_utc=now_utc)
    iso = day.isoformat()
    booked = booked_counts.get(iso, 0)
    is_closed = day in closed_set
    is_full = daily_limit > 0 and booked >= daily_limit
    available = (not is_closed) and (not is_full)
    remaining = None if daily_limit <= 0 else max(0, daily_limit - booked)

    reason = "open"
    if is_closed:
        reason = "closed_holiday"
    elif is_full:
        reason = "daily_slot_limit_reached"

    next_open = (
        iso
        if available
        else find_next_available_date(
            day + timedelta(days=1),
            closed_dates=closed_set,
            booked_counts=booked_counts,
            daily_slot_limit=daily_limit,
        )
    )
    return {
        "date": iso,
        "timezone": tz_name,
        "available": available,
        "reason": reason,
        "is_closed": is_closed,
        "is_full": is_full,
        "booked_count": booked,
        "daily_slot_limit": daily_limit,
        "remaining_slots": remaining,
        "next_available_date": next_open,
    }


def get_upcoming_schedule_overview(
    db: Any,
    settings: dict[str, str],
    *,
    days: int = 7,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Return closed dates, slot limit, and a multi-day availability matrix."""
    days = max(1, min(int(days), 30))
    tz, tz_name = _resolve_tz(settings.get("business_hours_tz"))
    now_dt = now_utc or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    today_local = now_dt.astimezone(tz).date()

    closed_list = parse_closed_dates_list(settings.get("business_hours_closed_dates", ""))
    closed_set = {date.fromisoformat(d) for d in closed_list}
    daily_limit = _safe_slot_limit(settings.get("clinic_daily_slot_limit", "0"))
    custom_notice = (settings.get("clinic_closed_date_notice") or "").strip()
    booked_counts = count_active_appointments_by_date(db, tz_name=tz_name, now_utc=now_dt)

    day_rows: list[dict[str, Any]] = []
    for offset in range(days):
        d = today_local + timedelta(days=offset)
        iso = d.isoformat()
        booked = booked_counts.get(iso, 0)
        is_closed = d in closed_set
        is_full = daily_limit > 0 and booked >= daily_limit
        remaining = None if daily_limit <= 0 else max(0, daily_limit - booked)
        status = "closed" if is_closed else ("full" if is_full else "open")
        day_rows.append(
            {
                "date": iso,
                "weekday": d.strftime("%a"),
                "label": "Today" if offset == 0 else ("Tomorrow" if offset == 1 else d.strftime("%d %b")),
                "status": status,
                "is_closed": is_closed,
                "is_full": is_full,
                "booked_count": booked,
                "daily_slot_limit": daily_limit,
                "remaining_slots": remaining,
            }
        )

    next_open = find_next_available_date(
        today_local,
        closed_dates=closed_set,
        booked_counts=booked_counts,
        daily_slot_limit=daily_limit,
    )
    return {
        "timezone": tz_name,
        "today": today_local.isoformat(),
        "closed_dates": closed_list,
        "daily_slot_limit": daily_limit,
        "custom_notice": custom_notice,
        "next_available_date": next_open,
        "days": day_rows,
    }


def update_clinic_schedule_config(
    db: Any,
    *,
    closed_dates: list[str] | str | None = None,
    daily_slot_limit: int | None = None,
    custom_notice: str | None = None,
    actor: str = "admin",
) -> dict[str, Any]:
    """Persist closed dates, daily slot limit, and optional notice with audit logging."""
    updates: dict[str, str] = {}
    if closed_dates is not None:
        normalized = parse_closed_dates_list(closed_dates)
        updates["business_hours_closed_dates"] = ",".join(normalized)
    if daily_slot_limit is not None:
        limit_val = _safe_slot_limit(daily_slot_limit)
        updates["clinic_daily_slot_limit"] = str(limit_val)
    if custom_notice is not None:
        updates["clinic_closed_date_notice"] = str(custom_notice).strip()[:500]

    if updates:
        db.update_settings(updates)
        try:
            db.add_webhook_log(
                platform="system",
                event_type="clinic_schedule_updated",
                status_code=200,
                summary=(
                    f"Clinic schedule updated by {actor}: "
                    f"closed_dates={updates.get('business_hours_closed_dates', '(unchanged)')}, "
                    f"daily_slot_limit={updates.get('clinic_daily_slot_limit', '(unchanged)')}"
                ),
            )
        except Exception as exc:
            logger.debug("Audit log write skipped: %s", exc)

    fresh_settings = db.get_all_settings(masked=False)
    return get_upcoming_schedule_overview(db, fresh_settings, days=7)


def build_schedule_guard_prompt_context(
    db: Any,
    settings: dict[str, str],
    *,
    now_utc: datetime | None = None,
) -> str:
    """Build a concise prompt block informing the AI of holidays & daily slot caps."""
    closed_list = parse_closed_dates_list(settings.get("business_hours_closed_dates", ""))
    daily_limit = _safe_slot_limit(settings.get("clinic_daily_slot_limit", "0"))
    custom_notice = (settings.get("clinic_closed_date_notice") or "").strip()

    if not closed_list and daily_limit <= 0 and not custom_notice:
        return ""

    overview = get_upcoming_schedule_overview(db, settings, days=7, now_utc=now_utc)
    lines: list[str] = [
        "[CLINIC SCHEDULE & SLOT GUARD — STRICT BOOKING RULES]",
        f"Today ({overview['timezone']}): {overview['today']}",
    ]

    upcoming_closed = [d for d in closed_list if d >= overview["today"]][:10]
    if upcoming_closed:
        lines.append(
            "Closed / Holiday Dates (DO NOT confirm appointments on these dates): "
            + ", ".join(upcoming_closed)
        )

    if daily_limit > 0:
        lines.append(f"Daily Appointment Slot Limit: {daily_limit} patients/day.")
        full_days = [d["date"] for d in overview["days"] if d["is_full"]]
        if full_days:
            lines.append(
                "Fully Booked Dates (DO NOT book; offer next open date instead): "
                + ", ".join(full_days)
            )
        slot_parts: list[str] = []
        for d in overview["days"][:5]:
            tag = "CLOSED" if d["is_closed"] else f"{d['booked_count']}/{daily_limit}"
            slot_parts.append(f"{d['date']}({tag})")
        slot_summary = ", ".join(slot_parts)
        lines.append(f"Next 5 Days Occupancy: {slot_summary}")

    if overview.get("next_available_date"):
        lines.append(
            f"Earliest Open Appointment Date: {overview['next_available_date']}"
        )

    if custom_notice:
        lines.append(f"Clinic Special Notice: {custom_notice}")

    lines.append(
        "If a customer asks to book on a closed or fully booked date, politely explain in natural Bengali and suggest the earliest open date."
    )
    return "\n".join(lines)
