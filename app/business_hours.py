"""Business hours / office-time scheduling evaluator for AI auto-reply modes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
VALID_MODES = {"after_hours_ai", "office_hours_ai", "always_ai_with_notice"}
DEFAULT_JUMMAH_START = time(12, 45)
DEFAULT_JUMMAH_END = time(14, 15)


@dataclass
class ScheduleDecision:
    schedule_enabled: bool
    is_open: bool
    mode: str
    action: str  # "run_ai" | "pause_silent" | "send_away_message"
    prompt_note: str = ""
    away_message: str = ""
    timezone: str = "Asia/Dhaka"
    local_time: str = ""
    reason: str = ""
    closure_type: str = ""  # "" | "off_hours" | "holiday" | "jummah_break"
    next_open_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schedule_enabled": self.schedule_enabled,
            "is_open": self.is_open,
            "mode": self.mode,
            "action": self.action,
            "timezone": self.timezone,
            "local_time": self.local_time,
            "reason": self.reason,
            "closure_type": self.closure_type,
            "next_open_at": self.next_open_at,
        }


def _parse_hhmm(value: str, fallback: time) -> time:
    raw = (value or "").strip()
    parts = raw.split(":")
    if len(parts) != 2:
        return fallback
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour, minute)
    except ValueError:
        pass
    return fallback


def _resolve_timezone(tz_name: str) -> tuple[ZoneInfo, str]:
    candidate = (tz_name or "").strip() or "Asia/Dhaka"
    try:
        return ZoneInfo(candidate), candidate
    except ZoneInfoNotFoundError:
        try:
            return ZoneInfo("Asia/Dhaka"), "Asia/Dhaka"
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC"), "UTC"


def _parse_days(days_csv: str) -> set[str]:
    tokens = {d.strip().lower()[:3] for d in (days_csv or "").split(",") if d.strip()}
    valid = tokens & set(WEEKDAY_KEYS)
    return valid if valid else {"sat", "sun", "mon", "tue", "wed", "thu"}


def parse_closed_dates(raw: str) -> set[date]:
    """Parse comma/semicolon/newline-separated YYYY-MM-DD holiday/Eid closed dates."""
    if not raw:
        return set()
    normalized = raw.replace(";", ",").replace("\n", ",")
    parsed: set[date] = set()
    for token in normalized.split(","):
        item = token.strip()
        if not item:
            continue
        try:
            parsed.add(date.fromisoformat(item))
        except ValueError:
            continue
    return parsed


def _is_within_jummah_break(
    *,
    local_dt: datetime,
    jummah_enabled: bool,
    jummah_start: time,
    jummah_end: time,
) -> bool:
    if not jummah_enabled:
        return False
    if local_dt.weekday() != 4:  # Friday
        return False
    if jummah_start >= jummah_end:
        return False
    current_t = local_dt.time().replace(second=0, microsecond=0)
    return jummah_start <= current_t < jummah_end


def is_within_business_hours(
    *,
    local_dt: datetime,
    open_days: set[str],
    start_time: time,
    end_time: time,
    closed_dates: set[date] | None = None,
    jummah_break_enabled: bool = False,
    jummah_start: time = DEFAULT_JUMMAH_START,
    jummah_end: time = DEFAULT_JUMMAH_END,
) -> bool:
    """Evaluate whether a timezone-aware local datetime falls within configured business hours."""
    if closed_dates and local_dt.date() in closed_dates:
        return False

    day_key = WEEKDAY_KEYS[local_dt.weekday()]
    prev_day_key = WEEKDAY_KEYS[(local_dt.weekday() - 1) % 7]
    current_t = local_dt.time().replace(second=0, microsecond=0)

    if start_time == end_time:
        base_open = day_key in open_days
    elif start_time < end_time:
        base_open = day_key in open_days and (start_time <= current_t < end_time)
    else:
        # Overnight window (e.g., 22:00 -> 06:00)
        if current_t >= start_time:
            base_open = day_key in open_days
        elif current_t < end_time:
            prev_date = local_dt.date() - timedelta(days=1)
            base_open = (prev_day_key in open_days) and (
                not closed_dates or prev_date not in closed_dates
            )
        else:
            base_open = False

    if not base_open:
        return False

    if _is_within_jummah_break(
        local_dt=local_dt,
        jummah_enabled=jummah_break_enabled,
        jummah_start=jummah_start,
        jummah_end=jummah_end,
    ):
        return False

    return True


def compute_next_open_at(
    *,
    local_dt: datetime,
    open_days: set[str],
    start_time: time,
    end_time: time,
    closed_dates: set[date] | None = None,
    jummah_break_enabled: bool = False,
    jummah_start: time = DEFAULT_JUMMAH_START,
    jummah_end: time = DEFAULT_JUMMAH_END,
    max_lookahead_days: int = 31,
) -> str:
    """Return the next local reopening timestamp ('YYYY-MM-DD HH:MM Day') or '' if none found."""
    closed = closed_dates or set()
    current_t = local_dt.time().replace(second=0, microsecond=0)

    # If currently paused specifically for Friday Jummah break, reopen right after Jummah
    # as long as the post-Jummah time is still inside today's business hours.
    if (
        local_dt.date() not in closed
        and _is_within_jummah_break(
            local_dt=local_dt,
            jummah_enabled=jummah_break_enabled,
            jummah_start=jummah_start,
            jummah_end=jummah_end,
        )
    ):
        reopen_dt = local_dt.replace(
            hour=jummah_end.hour,
            minute=jummah_end.minute,
            second=0,
            microsecond=0,
        )
        if is_within_business_hours(
            local_dt=reopen_dt,
            open_days=open_days,
            start_time=start_time,
            end_time=end_time,
            closed_dates=closed,
            jummah_break_enabled=jummah_break_enabled,
            jummah_start=jummah_start,
            jummah_end=jummah_end,
        ):
            return reopen_dt.strftime("%Y-%m-%d %H:%M %a")

    for offset in range(0, max_lookahead_days + 1):
        candidate_date = local_dt.date() + timedelta(days=offset)
        if candidate_date in closed:
            continue
        day_key = WEEKDAY_KEYS[candidate_date.weekday()]
        if day_key not in open_days:
            continue

        open_t = start_time
        if offset == 0 and current_t >= open_t:
            continue

        candidate_dt = datetime.combine(candidate_date, open_t, tzinfo=local_dt.tzinfo)
        if _is_within_jummah_break(
            local_dt=candidate_dt,
            jummah_enabled=jummah_break_enabled,
            jummah_start=jummah_start,
            jummah_end=jummah_end,
        ):
            candidate_dt = datetime.combine(candidate_date, jummah_end, tzinfo=local_dt.tzinfo)
            if not is_within_business_hours(
                local_dt=candidate_dt,
                open_days=open_days,
                start_time=start_time,
                end_time=end_time,
                closed_dates=closed,
                jummah_break_enabled=jummah_break_enabled,
                jummah_start=jummah_start,
                jummah_end=jummah_end,
            ):
                continue

        return candidate_dt.strftime("%Y-%m-%d %H:%M %a")

    return ""


def evaluate_business_hours(
    settings: dict[str, str],
    now_utc: datetime | None = None,
) -> ScheduleDecision:
    """Determine how AI should behave right now according to configured office hours."""
    tz, tz_label = _resolve_timezone(settings.get("business_hours_timezone", "Asia/Dhaka"))
    base_utc = now_utc or datetime.now(timezone.utc)
    if base_utc.tzinfo is None:
        base_utc = base_utc.replace(tzinfo=timezone.utc)
    local_dt = base_utc.astimezone(tz)
    local_str = local_dt.strftime("%Y-%m-%d %H:%M %a")

    enabled = settings.get("business_hours_enabled", "false") == "true"
    mode = (settings.get("business_hours_mode") or "office_hours_ai").strip()
    if mode not in VALID_MODES:
        mode = "office_hours_ai"

    open_days = _parse_days(settings.get("business_hours_days", "sat,sun,mon,tue,wed,thu"))
    start_t = _parse_hhmm(settings.get("business_hours_start", "09:00"), time(9, 0))
    end_t = _parse_hhmm(settings.get("business_hours_end", "21:00"), time(21, 0))
    closed_dates = parse_closed_dates(settings.get("business_hours_closed_dates", ""))
    jummah_enabled = settings.get("business_hours_jummah_break_enabled", "false") == "true"
    jummah_start = _parse_hhmm(
        settings.get("business_hours_jummah_start", "12:45"),
        DEFAULT_JUMMAH_START,
    )
    jummah_end = _parse_hhmm(
        settings.get("business_hours_jummah_end", "14:15"),
        DEFAULT_JUMMAH_END,
    )

    is_holiday = local_dt.date() in closed_dates
    base_open_without_jummah = is_within_business_hours(
        local_dt=local_dt,
        open_days=open_days,
        start_time=start_t,
        end_time=end_t,
        closed_dates=closed_dates,
        jummah_break_enabled=False,
    )
    in_jummah_break = base_open_without_jummah and _is_within_jummah_break(
        local_dt=local_dt,
        jummah_enabled=jummah_enabled,
        jummah_start=jummah_start,
        jummah_end=jummah_end,
    )
    is_open = base_open_without_jummah and not in_jummah_break

    if is_open:
        closure_type = ""
        next_open_at = ""
    else:
        if is_holiday:
            closure_type = "holiday"
        elif in_jummah_break:
            closure_type = "jummah_break"
        else:
            closure_type = "off_hours"
        next_open_at = compute_next_open_at(
            local_dt=local_dt,
            open_days=open_days,
            start_time=start_t,
            end_time=end_t,
            closed_dates=closed_dates,
            jummah_break_enabled=jummah_enabled,
            jummah_start=jummah_start,
            jummah_end=jummah_end,
        )

    if not enabled:
        return ScheduleDecision(
            schedule_enabled=False,
            is_open=is_open,
            mode=mode,
            action="run_ai",
            timezone=tz_label,
            local_time=local_str,
            reason="Schedule disabled (AI runs 24/7)",
            closure_type=closure_type,
            next_open_at=next_open_at,
        )

    away_msg = (settings.get("after_hours_message") or "").strip()
    holiday_msg = (settings.get("business_hours_holiday_message") or "").strip()
    effective_away_msg = holiday_msg if (is_holiday and holiday_msg) else away_msg

    closure_label = (
        "HOLIDAY/EID CLOSED"
        if closure_type == "holiday"
        else (
            "JUMMAH PRAYER BREAK"
            if closure_type == "jummah_break"
            else "CLOSED"
        )
    )

    if mode == "after_hours_ai":
        if is_open:
            return ScheduleDecision(
                schedule_enabled=True,
                is_open=True,
                mode=mode,
                action="pause_silent",
                timezone=tz_label,
                local_time=local_str,
                reason="Office is OPEN (after_hours_ai mode: human staff handle chats)",
            )
        return ScheduleDecision(
            schedule_enabled=True,
            is_open=False,
            mode=mode,
            action="run_ai",
            timezone=tz_label,
            local_time=local_str,
            reason=f"Office is {closure_label} (after_hours_ai mode: AI auto-reply active)",
            closure_type=closure_type,
            next_open_at=next_open_at,
        )

    if mode == "office_hours_ai":
        if is_open:
            return ScheduleDecision(
                schedule_enabled=True,
                is_open=True,
                mode=mode,
                action="run_ai",
                timezone=tz_label,
                local_time=local_str,
                reason="Office is OPEN (office_hours_ai mode: AI active)",
            )
        return ScheduleDecision(
            schedule_enabled=True,
            is_open=False,
            mode=mode,
            action="send_away_message" if effective_away_msg else "pause_silent",
            away_message=effective_away_msg,
            timezone=tz_label,
            local_time=local_str,
            reason=f"Office is {closure_label} (office_hours_ai mode: AI paused / away notice)",
            closure_type=closure_type,
            next_open_at=next_open_at,
        )

    # always_ai_with_notice
    if is_open:
        return ScheduleDecision(
            schedule_enabled=True,
            is_open=True,
            mode=mode,
            action="run_ai",
            timezone=tz_label,
            local_time=local_str,
            reason="Office is OPEN (24/7 AI mode)",
        )
    window_str = f"{start_t.strftime('%H:%M')}–{end_t.strftime('%H:%M')} ({tz_label})"
    next_open_clause = f" Next opening: {next_open_at}." if next_open_at else ""
    if closure_type == "holiday":
        status_desc = "currently CLOSED for a scheduled holiday/Eid"
    elif closure_type == "jummah_break":
        status_desc = (
            f"currently paused for Friday Jummah prayer break "
            f"({jummah_start.strftime('%H:%M')}–{jummah_end.strftime('%H:%M')} {tz_label})"
        )
    else:
        status_desc = "currently CLOSED"

    note = (
        f"IMPORTANT OFFICE HOURS NOTICE: The office/shop is {status_desc} "
        f"(Local time: {local_str}; Business hours: {window_str}).{next_open_clause} "
        f"Answer the customer's question helpfully using the Knowledge Base, and briefly mention "
        f"when human follow-up or clinic service will resume."
    )
    return ScheduleDecision(
        schedule_enabled=True,
        is_open=False,
        mode=mode,
        action="run_ai",
        prompt_note=note,
        timezone=tz_label,
        local_time=local_str,
        reason=f"Office is {closure_label} (24/7 AI with off-hours notice)",
        closure_type=closure_type,
        next_open_at=next_open_at,
    )
