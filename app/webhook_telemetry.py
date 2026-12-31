"""24h Webhook Traffic, HMAC Auth-Failure & 5xx Error Telemetry Auditor (v2.26.14).

Audits `webhook_logs` on Ubuntu VPS deployments to detect:
  1. Inbound Meta/QR-Bridge 5xx processing errors before Meta auto-disables webhooks.
  2. Spikes in 401/403 HMAC signature or secret mismatches (misconfigured App Secret
     or spoofed inbound webhook probes).
  3. Elevated 429 webhook rate-limit rejections and per-platform traffic volume.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from app import security
from app.database import Database

DEFAULT_WINDOW_HOURS = 24
DEFAULT_WARN_AUTH_FAILURES = 10
DEFAULT_FAIL_AUTH_FAILURES = 50
DEFAULT_WARN_SERVER_ERRORS = 5
DEFAULT_FAIL_SERVER_ERROR_PCT = 20.0
DEFAULT_WARN_RATE_LIMITS = 20


def audit_webhook_traffic(
    db: Database,
    *,
    window_hours: int = DEFAULT_WINDOW_HOURS,
    warn_auth_failures: int = DEFAULT_WARN_AUTH_FAILURES,
    fail_auth_failures: int = DEFAULT_FAIL_AUTH_FAILURES,
    warn_server_errors: int = DEFAULT_WARN_SERVER_ERRORS,
    fail_server_error_pct: float = DEFAULT_FAIL_SERVER_ERROR_PCT,
    warn_rate_limits: int = DEFAULT_WARN_RATE_LIMITS,
) -> dict[str, Any]:
    """Compute rolling 24h webhook success, 401/403 auth-failure, 429, and 5xx telemetry."""
    hours = max(1, int(window_hours))
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT platform, event_type, status_code, summary
            FROM webhook_logs
            WHERE created_at >= ?
            ORDER BY id DESC
            LIMIT 10000
            """,
            (cutoff_iso,),
        ).fetchall()

    total_events = len(rows)
    if total_events == 0:
        return {
            "status": "ok",
            "window_hours": hours,
            "total_events": 0,
            "success_2xx": 0,
            "auth_failures_401_403": 0,
            "rate_limited_429": 0,
            "client_errors_4xx": 0,
            "server_errors_5xx": 0,
            "server_error_rate_pct": 0.0,
            "by_platform": {},
            "top_error_summaries": [],
            "detail": f"No webhook events recorded in the last {hours}h (0 auth/5xx errors).",
            "fix_hint": "",
        }

    success_2xx = 0
    auth_failures = 0
    rate_limited = 0
    client_errors = 0
    server_errors = 0
    by_platform: dict[str, dict[str, int]] = {}
    error_summaries: Counter[str] = Counter()

    for r in rows:
        platform = str(r["platform"] or "unknown").strip().lower() or "unknown"
        code = int(r["status_code"] or 0)
        summary = str(r["summary"] or "").strip()

        pb = by_platform.setdefault(platform, {"total": 0, "ok_2xx": 0, "auth_fail": 0, "err_5xx": 0})
        pb["total"] += 1

        if 200 <= code < 300:
            success_2xx += 1
            pb["ok_2xx"] += 1
        elif code in (401, 403):
            auth_failures += 1
            client_errors += 1
            pb["auth_fail"] += 1
            if summary:
                error_summaries[security.redact_secrets(summary)[:120]] += 1
        elif code == 429:
            rate_limited += 1
            client_errors += 1
            if summary:
                error_summaries[security.redact_secrets(summary)[:120]] += 1
        elif 400 <= code < 500:
            client_errors += 1
            if summary:
                error_summaries[security.redact_secrets(summary)[:120]] += 1
        elif code >= 500:
            server_errors += 1
            pb["err_5xx"] += 1
            if summary:
                error_summaries[security.redact_secrets(summary)[:120]] += 1

    server_error_pct = round((server_errors / total_events) * 100.0, 2)
    top_errors = [{"summary": k, "count": v} for k, v in error_summaries.most_common(5)]

    status = "ok"
    fix_hint = ""
    if server_errors >= int(warn_server_errors) and server_error_pct >= float(fail_server_error_pct):
        status = "fail"
        detail = (
            f"Critical {hours}h webhook 5xx failure rate: {server_error_pct}% "
            f"({server_errors}/{total_events} server errors)."
        )
        fix_hint = "Inspect 'sudo journalctl -u omni-ai-hub -n 50' immediately before Meta pauses webhook delivery."
    elif auth_failures >= int(fail_auth_failures):
        status = "fail"
        detail = (
            f"Critical {hours}h webhook auth/HMAC rejection spike: {auth_failures} HTTP 401/403 events "
            f"(out of {total_events})."
        )
        fix_hint = "Verify Meta App Secret / X-Bridge-Secret alignment and check Nginx/Firewall for spoofed traffic."
    elif server_errors >= int(warn_server_errors):
        status = "warn"
        detail = (
            f"Elevated {hours}h webhook 5xx errors: {server_errors} server error(s) "
            f"({server_error_pct}% of {total_events} events)."
        )
        fix_hint = "Run 'venv/bin/python scripts/vps_webhook_audit.py' to inspect failing webhook event types."
    elif auth_failures >= int(warn_auth_failures):
        status = "warn"
        detail = (
            f"Elevated {hours}h webhook auth/HMAC rejections: {auth_failures} HTTP 401/403 events "
            f"(out of {total_events})."
        )
        fix_hint = "Confirm Meta App Secret and WhatsApp QR Bridge secret match your .env and dashboard settings."
    elif rate_limited >= int(warn_rate_limits):
        status = "warn"
        detail = (
            f"Elevated {hours}h webhook rate-limiting: {rate_limited} HTTP 429 events "
            f"(out of {total_events})."
        )
        fix_hint = "Review OMNI_WEBHOOK_RATE_LIMIT in .env if legitimate Meta/QR traffic is being throttled."
    else:
        detail = (
            f"{hours}h webhook traffic healthy: {total_events} event(s), "
            f"{success_2xx} OK, {auth_failures} auth fail(s), {server_errors} 5xx error(s)."
        )

    return {
        "status": status,
        "window_hours": hours,
        "total_events": total_events,
        "success_2xx": success_2xx,
        "auth_failures_401_403": auth_failures,
        "rate_limited_429": rate_limited,
        "client_errors_4xx": client_errors,
        "server_errors_5xx": server_errors,
        "server_error_rate_pct": server_error_pct,
        "by_platform": by_platform,
        "top_error_summaries": top_errors,
        "detail": detail,
        "fix_hint": fix_hint,
    }
