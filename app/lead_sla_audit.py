"""Lead, Order & Appointment Pipeline SLA / Stale-Lead & Phone-Hygiene Auditor (v2.26.15).

Protects clinic and shop revenue on 24/7 Ubuntu VPS deployments by auditing the
`leads` table for:
  1. Unworked `'new'` leads/orders/appointments sitting past SLA thresholds
     (default: >=12h warn, >=48h critical fail).
  2. Duplicate open `'new'` leads sharing the same normalized Bangladeshi phone
     number (prevents double-calling or double-booking patients/customers).
  3. Open `'new'` leads missing a phone number that need manual inbox follow-up.
  4. Overall pipeline conversion rate (`confirmed` + `completed` / total).

All phone numbers in audit outputs are masked (e.g. `017****4567`) to prevent
PII leakage in Health Doctor diagnostics or cron logs.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.database import Database

DEFAULT_WARN_STALE_HOURS = 12
DEFAULT_FAIL_STALE_HOURS = 48
DEFAULT_WARN_MISSING_PHONE = 3

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_NON_DIGIT_RE = re.compile(r"\D+")


def normalize_phone_digits(raw: str) -> str:
    """Normalize Bangla/English phone text to comparable digits (canonical 01XXXXXXXXX for BD)."""
    digits = _NON_DIGIT_RE.sub("", (raw or "").translate(_BN_DIGITS))
    if digits.startswith("880") and len(digits) == 13:
        return "0" + digits[3:]
    return digits


def mask_phone(raw: str) -> str:
    """Mask phone number for safe PII-free telemetry (e.g. 017****4567)."""
    norm = normalize_phone_digits(raw)
    if not norm:
        return ""
    if len(norm) <= 4:
        return "*" * len(norm)
    if len(norm) <= 7:
        return norm[:2] + "*" * (len(norm) - 4) + norm[-2:]
    return norm[:3] + "*" * (len(norm) - 7) + norm[-4:]


def _parse_utc(ts: str) -> datetime | None:
    raw = (ts or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def audit_lead_pipeline(
    db: Database,
    *,
    warn_stale_hours: int = DEFAULT_WARN_STALE_HOURS,
    fail_stale_hours: int = DEFAULT_FAIL_STALE_HOURS,
    warn_missing_phone_count: int = DEFAULT_WARN_MISSING_PHONE,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Run read-only SLA, duplicate-phone, and missing-phone audit on captured leads/orders."""
    now = now_utc or datetime.now(timezone.utc)

    with db.connect() as conn:
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM leads GROUP BY status"
        ).fetchall()
        new_rows = conn.execute(
            """
            SELECT id, platform, lead_type, phone, created_at
            FROM leads
            WHERE status = 'new'
            ORDER BY created_at ASC
            LIMIT 2000
            """
        ).fetchall()

    status_counts = {"new": 0, "confirmed": 0, "completed": 0, "cancelled": 0}
    for r in status_rows:
        st = str(r["status"] or "")
        if st in status_counts:
            status_counts[st] = int(r["cnt"] or 0)

    total_leads = sum(status_counts.values())
    converted = status_counts["confirmed"] + status_counts["completed"]
    conversion_rate_pct = round((converted / total_leads) * 100.0, 2) if total_leads > 0 else 0.0

    stale_warn_count = 0
    stale_fail_count = 0
    missing_phone_count = 0
    phone_counter: Counter[str] = Counter()
    stale_leads: list[dict[str, Any]] = []

    for r in new_rows:
        lead_id = int(r["id"])
        lead_type = str(r["lead_type"] or "lead")
        platform = str(r["platform"] or "whatsapp")
        raw_phone = str(r["phone"] or "").strip()
        norm_phone = normalize_phone_digits(raw_phone)

        if not norm_phone:
            missing_phone_count += 1
        else:
            phone_counter[norm_phone] += 1

        created_dt = _parse_utc(str(r["created_at"] or ""))
        age_hours = round(max(0.0, (now - created_dt).total_seconds() / 3600.0), 1) if created_dt else 0.0

        if age_hours >= float(fail_stale_hours):
            stale_fail_count += 1
            stale_warn_count += 1
            if len(stale_leads) < 10:
                stale_leads.append(
                    {
                        "id": lead_id,
                        "lead_type": lead_type,
                        "platform": platform,
                        "phone_masked": mask_phone(raw_phone),
                        "age_hours": age_hours,
                        "severity": "fail",
                    }
                )
        elif age_hours >= float(warn_stale_hours):
            stale_warn_count += 1
            if len(stale_leads) < 10:
                stale_leads.append(
                    {
                        "id": lead_id,
                        "lead_type": lead_type,
                        "platform": platform,
                        "phone_masked": mask_phone(raw_phone),
                        "age_hours": age_hours,
                        "severity": "warn",
                    }
                )

    duplicate_phone_groups = sum(1 for cnt in phone_counter.values() if cnt > 1)

    status = "ok"
    fix_hint = ""
    if stale_fail_count > 0:
        status = "fail"
        detail = (
            f"{stale_fail_count} unworked 'new' lead(s)/order(s) older than {fail_stale_hours}h "
            f"({status_counts['new']} open total, {conversion_rate_pct}% conversion)."
        )
        fix_hint = "Review and follow up on overdue leads immediately in the Orders & Leads tab."
    elif stale_warn_count > 0:
        status = "warn"
        detail = (
            f"{stale_warn_count} unworked 'new' lead(s)/order(s) older than {warn_stale_hours}h "
            f"({status_counts['new']} open total, {duplicate_phone_groups} duplicate phone group(s))."
        )
        fix_hint = "Contact pending leads in Orders & Leads or update their status to confirmed/completed."
    elif duplicate_phone_groups > 0:
        status = "warn"
        detail = (
            f"{duplicate_phone_groups} duplicate phone group(s) among {status_counts['new']} open 'new' leads "
            f"({conversion_rate_pct}% conversion)."
        )
        fix_hint = "Merge or close duplicate open leads in Orders & Leads to prevent double follow-ups."
    elif missing_phone_count >= int(warn_missing_phone_count):
        status = "warn"
        detail = (
            f"{missing_phone_count} open 'new' leads are missing a phone number "
            f"(out of {status_counts['new']} open)."
        )
        fix_hint = "Check inbox threads for open leads without phone numbers and request contact details."
    else:
        detail = (
            f"Lead pipeline healthy: {status_counts['new']} open 'new' lead(s), "
            f"0 overdue (>{warn_stale_hours}h), {total_leads} total ({conversion_rate_pct}% conversion)."
        )

    return {
        "status": status,
        "total_leads": total_leads,
        "status_counts": status_counts,
        "new_total": status_counts["new"],
        "stale_warn_count": stale_warn_count,
        "stale_fail_count": stale_fail_count,
        "missing_phone_count": missing_phone_count,
        "duplicate_phone_groups": duplicate_phone_groups,
        "conversion_rate_pct": conversion_rate_pct,
        "stale_leads": stale_leads,
        "detail": detail,
        "fix_hint": fix_hint,
    }
