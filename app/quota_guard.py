"""Daily LLM Token & Request Quota Budget Guard (v2.26.8).

Tracks daily UTC LLM API requests and token consumption in memory (thread-safe),
prevents runaway API costs or free-tier quota exhaustion during traffic spikes
or spam floods, and degrades gracefully with a configurable polite fallback
reply while still allowing zero-cost Smart FAQ Reply Cache hits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from typing import Any

DEFAULT_SOFT_WARN_PCT = 80
DEFAULT_BUDGET_EXCEEDED_REPLY = (
    "দুঃখিত, আজকের অটো-রিপ্লাই কোটা পূর্ণ হয়ে গেছে। "
    "আমাদের প্রতিনিধি খুব শীঘ্রই আপনার সাথে যোগাযোগ করবেন।"
)


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def parse_non_negative_int(raw: Any, default: int = 0) -> int:
    """Safely parse a non-negative integer setting (0 disables a cap)."""
    if raw is None or raw == "":
        return default
    try:
        val = int(float(str(raw).strip()))
        return max(0, val)
    except (TypeError, ValueError):
        return default


def parse_soft_warn_pct(raw: Any) -> int:
    val = parse_non_negative_int(raw, default=DEFAULT_SOFT_WARN_PCT)
    if val <= 0:
        return DEFAULT_SOFT_WARN_PCT
    return min(99, max(50, val))


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    status: str  # "ok" | "soft_warn" | "exceeded"
    reason: str
    tokens_used: int
    token_limit: int
    requests_used: int
    request_limit: int
    fallback_reply: str = ""


class DailyQuotaGuard:
    """Thread-safe UTC daily LLM token & request budget tracker and enforcer."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._date: str = _today_utc()
        self._tokens_used: int = 0
        self._requests_used: int = 0
        self._blocked_requests: int = 0
        self._soft_warnings: int = 0
        self._by_provider: dict[str, dict[str, int]] = {}

    def _rollover_if_needed(self, now_date: str | None = None) -> str:
        today = now_date or _today_utc()
        if today != self._date:
            self._date = today
            self._tokens_used = 0
            self._requests_used = 0
            self._blocked_requests = 0
            self._soft_warnings = 0
            self._by_provider.clear()
        return today

    def reset(self, *, now_date: str | None = None) -> None:
        with self._lock:
            self._date = now_date or _today_utc()
            self._tokens_used = 0
            self._requests_used = 0
            self._blocked_requests = 0
            self._soft_warnings = 0
            self._by_provider.clear()

    def record_usage(
        self,
        tokens: int,
        *,
        provider: str = "primary",
        model: str = "",
        now_date: str | None = None,
    ) -> None:
        """Record a completed upstream LLM API call's token and request usage."""
        safe_tokens = max(0, int(tokens or 0))
        prov_key = (provider or "primary").strip().lower() or "primary"
        with self._lock:
            self._rollover_if_needed(now_date)
            self._requests_used += 1
            self._tokens_used += safe_tokens
            bucket = self._by_provider.setdefault(prov_key, {"requests": 0, "tokens": 0})
            bucket["requests"] += 1
            bucket["tokens"] += safe_tokens

    def record_blocked(self, reason: str = "", *, now_date: str | None = None) -> None:
        with self._lock:
            self._rollover_if_needed(now_date)
            self._blocked_requests += 1

    def check_budget(
        self,
        settings: dict[str, str] | None = None,
        *,
        now_date: str | None = None,
    ) -> BudgetDecision:
        """Evaluate whether a new upstream LLM API call is permitted under today's budget."""
        cfg = settings or {}
        token_limit = parse_non_negative_int(cfg.get("llm_daily_token_budget"), default=0)
        request_limit = parse_non_negative_int(cfg.get("llm_daily_request_budget"), default=0)
        warn_pct = parse_soft_warn_pct(cfg.get("llm_budget_soft_warn_pct"))
        fallback_reply = (cfg.get("llm_budget_exceeded_reply") or "").strip() or DEFAULT_BUDGET_EXCEEDED_REPLY

        with self._lock:
            self._rollover_if_needed(now_date)
            t_used = self._tokens_used
            r_used = self._requests_used

            if token_limit > 0 and t_used >= token_limit:
                return BudgetDecision(
                    allowed=False,
                    status="exceeded",
                    reason=f"Daily LLM token budget reached ({t_used}/{token_limit} tokens).",
                    tokens_used=t_used,
                    token_limit=token_limit,
                    requests_used=r_used,
                    request_limit=request_limit,
                    fallback_reply=fallback_reply,
                )

            if request_limit > 0 and r_used >= request_limit:
                return BudgetDecision(
                    allowed=False,
                    status="exceeded",
                    reason=f"Daily LLM request budget reached ({r_used}/{request_limit} requests).",
                    tokens_used=t_used,
                    token_limit=token_limit,
                    requests_used=r_used,
                    request_limit=request_limit,
                    fallback_reply=fallback_reply,
                )

            warn_reasons: list[str] = []
            if token_limit > 0 and (t_used * 100) >= (token_limit * warn_pct):
                pct = round((t_used / token_limit) * 100, 1)
                warn_reasons.append(f"tokens {t_used}/{token_limit} ({pct}%)")
            if request_limit > 0 and (r_used * 100) >= (request_limit * warn_pct):
                pct = round((r_used / request_limit) * 100, 1)
                warn_reasons.append(f"requests {r_used}/{request_limit} ({pct}%)")

            if warn_reasons:
                self._soft_warnings += 1
                return BudgetDecision(
                    allowed=True,
                    status="soft_warn",
                    reason=f"Approaching daily LLM budget ({', '.join(warn_reasons)}).",
                    tokens_used=t_used,
                    token_limit=token_limit,
                    requests_used=r_used,
                    request_limit=request_limit,
                )

            return BudgetDecision(
                allowed=True,
                status="ok",
                reason="ok",
                tokens_used=t_used,
                token_limit=token_limit,
                requests_used=r_used,
                request_limit=request_limit,
            )

    def snapshot(
        self,
        settings: dict[str, str] | None = None,
        *,
        now_date: str | None = None,
    ) -> dict[str, Any]:
        """Return a safe, JSON-serializable telemetry snapshot for Health Doctor & dashboards."""
        decision = self.check_budget(settings, now_date=now_date)
        with self._lock:
            self._rollover_if_needed(now_date)
            token_pct = (
                round((self._tokens_used / decision.token_limit) * 100, 1)
                if decision.token_limit > 0
                else 0.0
            )
            request_pct = (
                round((self._requests_used / decision.request_limit) * 100, 1)
                if decision.request_limit > 0
                else 0.0
            )
            return {
                "date_utc": self._date,
                "status": decision.status,
                "allowed": decision.allowed,
                "reason": decision.reason,
                "tokens_used": self._tokens_used,
                "token_limit": decision.token_limit,
                "token_usage_pct": token_pct,
                "requests_used": self._requests_used,
                "request_limit": decision.request_limit,
                "request_usage_pct": request_pct,
                "blocked_requests": self._blocked_requests,
                "soft_warnings": self._soft_warnings,
                "by_provider": {k: dict(v) for k, v in self._by_provider.items()},
            }


daily_quota_guard = DailyQuotaGuard()
