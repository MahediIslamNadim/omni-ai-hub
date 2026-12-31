"""24h LLM SLO Latency (p50/p95), Error-Rate & Fallback Telemetry Engine (v2.26.13).

Computes rolling Service Level Objective (SLO) telemetry from `llm_usage_logs`
on Ubuntu VPS deployments so admins catch slow providers (p95 latency spikes),
elevated fallback churn, or API error-rate degradation before customers notice.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from app import security
from app.database import Database

DEFAULT_WINDOW_HOURS = 24
DEFAULT_WARN_P95_MS = 8000
DEFAULT_FAIL_P95_MS = 18000
DEFAULT_WARN_ERROR_RATE_PCT = 10.0
DEFAULT_FAIL_ERROR_RATE_PCT = 30.0
DEFAULT_WARN_FALLBACK_RATE_PCT = 25.0
DEFAULT_MIN_SAMPLES = 5


def _percentile(sorted_vals: list[int], pct: float) -> int:
    """Nearest-rank percentile over a pre-sorted list of non-negative integers."""
    if not sorted_vals:
        return 0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = max(1, min(len(sorted_vals), math.ceil((pct / 100.0) * len(sorted_vals))))
    return sorted_vals[rank - 1]


def compute_llm_slo_report(
    db: Database,
    *,
    window_hours: int = DEFAULT_WINDOW_HOURS,
    warn_p95_ms: int = DEFAULT_WARN_P95_MS,
    fail_p95_ms: int = DEFAULT_FAIL_P95_MS,
    warn_error_rate_pct: float = DEFAULT_WARN_ERROR_RATE_PCT,
    fail_error_rate_pct: float = DEFAULT_FAIL_ERROR_RATE_PCT,
    warn_fallback_rate_pct: float = DEFAULT_WARN_FALLBACK_RATE_PCT,
    min_samples_for_alerts: int = DEFAULT_MIN_SAMPLES,
) -> dict[str, Any]:
    """Compute rolling LLM latency percentiles, error/fallback rates, and per-route/model stats."""
    hours = max(1, int(window_hours))
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT route_used, provider_used, model_used, status, tokens_used, latency_ms, fallback_reason
            FROM llm_usage_logs
            WHERE created_at >= ?
            ORDER BY id DESC
            LIMIT 10000
            """,
            (cutoff_iso,),
        ).fetchall()

    total_calls = len(rows)
    if total_calls == 0:
        return {
            "status": "ok",
            "window_hours": hours,
            "total_calls": 0,
            "ok_calls": 0,
            "fallback_calls": 0,
            "error_calls": 0,
            "error_rate_pct": 0.0,
            "fallback_rate_pct": 0.0,
            "total_tokens": 0,
            "avg_tokens_per_call": 0,
            "latency_ms": {"p50": 0, "p95": 0, "max": 0, "avg": 0},
            "by_route": {},
            "by_model": [],
            "top_fallback_reasons": [],
            "detail": f"No LLM calls recorded in the last {hours}h (SLO idle/healthy).",
            "fix_hint": "",
        }

    ok_calls = 0
    fallback_calls = 0
    error_calls = 0
    total_tokens = 0
    latencies: list[int] = []
    route_buckets: dict[str, dict[str, Any]] = {}
    model_buckets: dict[str, dict[str, Any]] = {}
    fb_reasons: Counter[str] = Counter()

    for r in rows:
        route = str(r["route_used"] or "text").strip().lower() or "text"
        model = str(r["model_used"] or "unknown").strip() or "unknown"
        st = str(r["status"] or "ok").strip().lower()
        toks = max(0, int(r["tokens_used"] or 0))
        lat = max(0, int(r["latency_ms"] or 0))
        fb_reason = str(r["fallback_reason"] or "").strip()

        total_tokens += toks
        latencies.append(lat)

        if st == "error":
            error_calls += 1
        elif st == "fallback":
            fallback_calls += 1
        else:
            ok_calls += 1

        if fb_reason:
            safe_reason = security.redact_secrets(fb_reason)[:120]
            fb_reasons[safe_reason] += 1

        rb = route_buckets.setdefault(route, {"calls": 0, "errors": 0, "tokens": 0, "lats": []})
        rb["calls"] += 1
        if st == "error":
            rb["errors"] += 1
        rb["tokens"] += toks
        rb["lats"].append(lat)

        mb = model_buckets.setdefault(model, {"model": model, "calls": 0, "errors": 0, "fallbacks": 0, "tokens": 0, "lat_sum": 0})
        mb["calls"] += 1
        if st == "error":
            mb["errors"] += 1
        elif st == "fallback":
            mb["fallbacks"] += 1
        mb["tokens"] += toks
        mb["lat_sum"] += lat

    latencies.sort()
    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    max_lat = latencies[-1]
    avg_lat = round(sum(latencies) / total_calls)

    error_rate_pct = round((error_calls / total_calls) * 100.0, 2)
    fallback_rate_pct = round((fallback_calls / total_calls) * 100.0, 2)
    avg_tokens = round(total_tokens / total_calls)

    by_route: dict[str, dict[str, int]] = {}
    for rk, rv in route_buckets.items():
        rlats = sorted(rv["lats"])
        by_route[rk] = {
            "calls": rv["calls"],
            "errors": rv["errors"],
            "tokens": rv["tokens"],
            "p95_ms": _percentile(rlats, 95),
        }

    by_model = sorted(
        (
            {
                "model": mv["model"],
                "calls": mv["calls"],
                "errors": mv["errors"],
                "fallbacks": mv["fallbacks"],
                "tokens": mv["tokens"],
                "avg_ms": round(mv["lat_sum"] / mv["calls"]) if mv["calls"] else 0,
            }
            for mv in model_buckets.values()
        ),
        key=lambda x: (-x["calls"], x["model"]),
    )[:10]

    top_fb = [{"reason": k, "count": v} for k, v in fb_reasons.most_common(5)]

    status = "ok"
    fix_hint = ""
    if total_calls >= int(min_samples_for_alerts):
        if error_rate_pct >= float(fail_error_rate_pct):
            status = "fail"
            detail = (
                f"Critical {hours}h LLM error rate: {error_rate_pct}% ({error_calls}/{total_calls} failed; "
                f"p50={p50}ms, p95={p95}ms)."
            )
            fix_hint = "Inspect primary/fallback API keys, provider status, and run 'venv/bin/python scripts/vps_llm_telemetry.py'."
        elif p95 >= int(fail_p95_ms):
            status = "fail"
            detail = (
                f"Critical {hours}h LLM latency spike: p95={p95}ms (p50={p50}ms across {total_calls} calls; "
                f"errors={error_rate_pct}%)."
            )
            fix_hint = "Switch primary LLM to a faster provider/model (e.g. Groq or Gemini Flash-Lite) in Automation & Models."
        elif error_rate_pct >= float(warn_error_rate_pct):
            status = "warn"
            detail = (
                f"Elevated {hours}h LLM error rate: {error_rate_pct}% ({error_calls}/{total_calls} failed; "
                f"p95={p95}ms)."
            )
            fix_hint = "Verify upstream provider quota and ensure Secondary Auto-Fallback LLM is enabled."
        elif p95 >= int(warn_p95_ms):
            status = "warn"
            detail = (
                f"Elevated {hours}h LLM latency: p95={p95}ms (p50={p50}ms across {total_calls} calls)."
            )
            fix_hint = "Check provider latency or trim oversized Knowledge Base entries to speed up replies."
        elif fallback_rate_pct >= float(warn_fallback_rate_pct):
            status = "warn"
            detail = (
                f"High {hours}h LLM fallback churn: {fallback_rate_pct}% ({fallback_calls}/{total_calls} calls fell back; "
                f"p95={p95}ms)."
            )
            fix_hint = "Primary LLM endpoint is unstable — inspect quota or swap primary and fallback providers."
        else:
            detail = (
                f"{hours}h SLO healthy: {total_calls} calls, p50={p50}ms, p95={p95}ms, "
                f"errors={error_rate_pct}%, fallbacks={fallback_rate_pct}%, {total_tokens} tokens."
            )
    else:
        if error_calls == total_calls:
            status = "warn"
            detail = f"All {total_calls} LLM call(s) in the last {hours}h failed (p95={p95}ms)."
            fix_hint = "Test LLM connectivity in Automation & Models to verify API key and endpoint."
        else:
            detail = (
                f"{hours}h low-volume SLO OK: {total_calls} call(s), p50={p50}ms, p95={p95}ms, "
                f"errors={error_rate_pct}%, {total_tokens} tokens."
            )

    return {
        "status": status,
        "window_hours": hours,
        "total_calls": total_calls,
        "ok_calls": ok_calls,
        "fallback_calls": fallback_calls,
        "error_calls": error_calls,
        "error_rate_pct": error_rate_pct,
        "fallback_rate_pct": fallback_rate_pct,
        "total_tokens": total_tokens,
        "avg_tokens_per_call": avg_tokens,
        "latency_ms": {"p50": p50, "p95": p95, "max": max_lat, "avg": avg_lat},
        "by_route": by_route,
        "by_model": by_model,
        "top_fallback_reasons": top_fb,
        "detail": detail,
        "fix_hint": fix_hint,
    }
