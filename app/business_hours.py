"""Business hours / office-time scheduling evaluator for AI auto-reply modes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
VALID_MODES = {"after_hours_ai", "office_hours_ai", "always_ai_with_notice"}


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "schedule_enabled": self.schedule_enabled,
            "is_open": self.is_open,
            "mode": self.mode,
            "action": self.action,
            "timezone": self.timezone,
            "local_time": self.local_time,
            "reason": self.reason,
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


def is_within_business_hours(
    *,
    local_dt: datetime,
    open_days: set[str],
    start_time: time,
    end_time: time,
) -> bool:
    """Evaluate whether a timezone-aware local datetime falls within configured business hours."""
    day_key = WEEKDAY_KEYS[local_dt.weekday()]
    prev_day_key = WEEKDAY_KEYS[(local_dt.weekday() - 1) % 7]
    current_t = local_dt.time().replace(second=0, microsecond=0)

    if start_time == end_time:
        return day_key in open_days

    if start_time < end_time:
        return day_key in open_days and (start_time <= current_t < end_time)

    # Overnight window (e.g., 22:00 -> 06:00)
    if current_t >= start_time:
        return day_key in open_days
    if current_t < end_time:
        return prev_day_key in open_days
    return False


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
    is_open = is_within_business_hours(
        local_dt=local_dt,
        open_days=open_days,
        start_time=start_t,
        end_time=end_t,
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
        )

    away_msg = (settings.get("after_hours_message") or "").strip()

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
            reason="Office is CLOSED (after_hours_ai mode: AI auto-reply active)",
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
            action="send_away_message" if away_msg else "pause_silent",
            away_message=away_msg,
            timezone=tz_label,
            local_time=local_str,
            reason="Office is CLOSED (office_hours_ai mode: AI paused / away notice)",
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
    note = (
        f"IMPORTANT OFFICE HOURS NOTICE: The office/shop is currently CLOSED "
        f"(Local time: {local_str}; Business hours: {window_str}). "
        f"Answer the customer's question helpfully using the Knowledge Base, and briefly mention "
        f"that the office is currently closed so human follow-up or delivery will resume during office hours."
    )
    return ScheduleDecision(
        schedule_enabled=True,
        is_open=False,
        mode=mode,
        action="run_ai",
        prompt_note=note,
        timezone=tz_label,
        local_time=local_str,
        reason="Office is CLOSED (24/7 AI with off-hours notice)",
    )
