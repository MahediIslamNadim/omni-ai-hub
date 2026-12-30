"""Step 26 tests: Holiday/Eid closures, Friday Jummah prayer break, and next_open_at calculation."""

from datetime import datetime, timezone

from app.business_hours import evaluate_business_hours, parse_closed_dates


def _base_settings(**overrides) -> dict[str, str]:
    settings = {
        "business_hours_enabled": "true",
        "business_hours_timezone": "Asia/Dhaka",
        "business_hours_days": "sat,sun,mon,tue,wed,thu,fri",
        "business_hours_start": "09:00",
        "business_hours_end": "21:00",
        "business_hours_mode": "always_ai_with_notice",
        "after_hours_message": "আমাদের সেন্টার এখন বন্ধ আছে।",
    }
    settings.update(overrides)
    return settings


def test_parse_closed_dates_handles_commas_newlines_and_invalid_tokens():
    parsed = parse_closed_dates("2026-03-31, 2026-04-01;\n2026-06-07, not-a-date, ")
    assert len(parsed) == 3
    assert {d.isoformat() for d in parsed} == {"2026-03-31", "2026-04-01", "2026-06-07"}


def test_holiday_eid_closure_overrides_regular_open_hours_and_computes_next_open():
    # Tuesday 2026-03-31 11:00 Asia/Dhaka = 05:00 UTC (normally open, but Eid holiday)
    now_utc = datetime(2026, 3, 31, 5, 0, tzinfo=timezone.utc)
    settings = _base_settings(
        business_hours_closed_dates="2026-03-31,2026-04-01",
        business_hours_mode="always_ai_with_notice",
    )
    decision = evaluate_business_hours(settings, now_utc=now_utc)

    assert decision.is_open is False
    assert decision.closure_type == "holiday"
    assert decision.action == "run_ai"
    # Skips both 2026-03-31 and 2026-04-01 -> reopens Thu 2026-04-02 09:00
    assert decision.next_open_at == "2026-04-02 09:00 Thu"
    assert "holiday/Eid" in decision.prompt_note
    assert "2026-04-02 09:00 Thu" in decision.prompt_note
    payload = decision.to_dict()
    assert payload["closure_type"] == "holiday"
    assert payload["next_open_at"] == "2026-04-02 09:00 Thu"


def test_holiday_custom_message_in_office_hours_ai_mode():
    # Tuesday 2026-03-31 11:00 Asia/Dhaka = 05:00 UTC
    now_utc = datetime(2026, 3, 31, 5, 0, tzinfo=timezone.utc)
    settings = _base_settings(
        business_hours_mode="office_hours_ai",
        business_hours_closed_dates="2026-03-31",
        business_hours_holiday_message="ঈদ মোবারক! আজ আমাদের সেন্টার ঈদের ছুটিতে বন্ধ আছে।",
    )
    decision = evaluate_business_hours(settings, now_utc=now_utc)

    assert decision.is_open is False
    assert decision.closure_type == "holiday"
    assert decision.action == "send_away_message"
    assert "ঈদ মোবারক" in decision.away_message
    assert decision.next_open_at == "2026-04-01 09:00 Wed"


def test_friday_jummah_prayer_break_pauses_and_reopens_same_day():
    # Friday 2026-04-03 13:15 Asia/Dhaka = 07:15 UTC
    now_utc = datetime(2026, 4, 3, 7, 15, tzinfo=timezone.utc)
    settings = _base_settings(
        business_hours_jummah_break_enabled="true",
        business_hours_jummah_start="12:45",
        business_hours_jummah_end="14:15",
        business_hours_mode="always_ai_with_notice",
    )
    decision = evaluate_business_hours(settings, now_utc=now_utc)

    assert decision.is_open is False
    assert decision.closure_type == "jummah_break"
    assert decision.action == "run_ai"
    assert decision.next_open_at == "2026-04-03 14:15 Fri"
    assert "Jummah" in decision.prompt_note
    assert "2026-04-03 14:15 Fri" in decision.prompt_note

    # Right after Jummah break (14:15 Asia/Dhaka = 08:15 UTC) -> clinic is open again
    after_jummah_utc = datetime(2026, 4, 3, 8, 15, tzinfo=timezone.utc)
    reopened = evaluate_business_hours(settings, now_utc=after_jummah_utc)
    assert reopened.is_open is True
    assert reopened.closure_type == ""
    assert reopened.next_open_at == ""


def test_jummah_break_does_not_affect_non_friday_or_when_disabled():
    # Thursday 2026-04-02 13:15 Asia/Dhaka = 07:15 UTC
    thu_utc = datetime(2026, 4, 2, 7, 15, tzinfo=timezone.utc)
    settings = _base_settings(business_hours_jummah_break_enabled="true")
    assert evaluate_business_hours(settings, now_utc=thu_utc).is_open is True

    # Friday 2026-04-03 13:15 Asia/Dhaka with Jummah break disabled -> stays open
    fri_utc = datetime(2026, 4, 3, 7, 15, tzinfo=timezone.utc)
    disabled_settings = _base_settings(business_hours_jummah_break_enabled="false")
    assert evaluate_business_hours(disabled_settings, now_utc=fri_utc).is_open is True


def test_next_open_at_skips_weekly_off_day_and_holiday():
    # Thursday 2026-04-02 22:30 Asia/Dhaka = 16:30 UTC (after hours)
    # Friday is weekly off; Saturday 2026-04-04 is a holiday -> next open is Sunday 2026-04-05 09:00
    now_utc = datetime(2026, 4, 2, 16, 30, tzinfo=timezone.utc)
    settings = _base_settings(
        business_hours_days="sat,sun,mon,tue,wed,thu",
        business_hours_closed_dates="2026-04-04",
    )
    decision = evaluate_business_hours(settings, now_utc=now_utc)

    assert decision.is_open is False
    assert decision.closure_type == "off_hours"
    assert decision.next_open_at == "2026-04-05 09:00 Sun"
