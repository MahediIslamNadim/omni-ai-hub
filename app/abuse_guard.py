"""Per-Contact Anti-Spam Flood Circuit Breaker, Bot-Loop Guard & Duplicate-Echo Shield (v2.26.49).

Protects free/paid LLM quotas and WhatsApp monthly message quotas from:
  1. Bot-to-bot infinite auto-reply loops (English, Bengali & Banglish away/greeting bots).
  2. Oversized payload & repeated-character flood spam that drains LLM tokens.
  3. Repeated identical inbound message spam (resilient to zero-width obfuscation).
  4. High-frequency message floods (5-minute burst & 60-minute per-contact caps).
  5. Duplicate back-to-back AI reply echoes within a short window.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app import database as _db_mod

_db_mod.DEFAULT_SETTINGS.setdefault("abuse_guard_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("contact_burst_max_per_5min", "6")
_db_mod.DEFAULT_SETTINGS.setdefault("contact_max_ai_replies_per_hour", "20")
_db_mod.DEFAULT_SETTINGS.setdefault(
    "abuse_cooldown_message",
    "আপনার অনেকগুলো মেসেজ একসাথে এসেছে। একটু অপেক্ষা করুন, আমাদের টিম শীঘ্রই উত্তর দেবে।",
)

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_REPEATED_CHAR_FLOOD_RE = re.compile(r"(.)\1{29,}", re.DOTALL)
MAX_INBOUND_CHARS_FOR_AI = 3500

_BOT_AUTO_REPLY_PATTERNS = (
    re.compile(r"\b(?:automated\s+(?:response|reply|message)|auto[- ]?reply|out\s+of\s+office)\b", re.IGNORECASE),
    re.compile(r"\b(?:this\s+is\s+an?\s+automated\s+(?:message|reply|response))\b", re.IGNORECASE),
    re.compile(r"\b(?:thank(?:s|\s+you)\s+for\s+(?:contacting|messaging|reaching\s+out\s+to)\s+us.*?(?:away|shortly|soon|unavailable|get\s+back))\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\b(?:we(?:'re|\s+are)\s+currently\s+(?:away|closed|unavailable))\b", re.IGNORECASE),
    re.compile(r"\b(?:we\s+have\s+received\s+your\s+message.*?(?:reply|respond|get\s+back)\s+(?:soon|shortly))\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"(?:অটোমেটেড\s+রিপ্লাই|অটো\s*রিপ্লাই|এই\s+মুহূর্তে\s+অনলাইনে\s+নেই|অফিস\s+টাইম\s+এখন\s+শেষ)", re.IGNORECASE),
    re.compile(r"(?:আপনার\s+মেসেজের\s+জন্য\s+ধন্যবাদ.*?(?:শীঘ্রই|শিগগিরই)\s*(?:উত্তর|যোগাযোগ))", re.IGNORECASE | re.DOTALL),
    re.compile(r"(?:ধন্যবাদ\s+মেসেজ\s+করার\s+জন্য.*?(?:প্রতিনিধি|টিম).*?(?:শীঘ্রই|শিগগিরই))", re.IGNORECASE | re.DOTALL),
    re.compile(r"\b(?:apnar\s+message\s+er\s+jonno\s+dhonnobad.*?(?:shighroi|soon|uttor|jogajog))\b", re.IGNORECASE | re.DOTALL),
)


class AbuseGuardMetrics:
    """Thread-safe runtime counters for inbound abuse-guard evaluations."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._checked = 0
        self._blocked = 0
        self._by_category: dict[str, int] = {}

    def record(self, allowed: bool, category: str = "") -> None:
        with self._lock:
            self._checked += 1
            if not allowed:
                self._blocked += 1
                key = (category or "other").strip().lower() or "other"
                self._by_category[key] = self._by_category.get(key, 0) + 1

    def reset(self) -> None:
        with self._lock:
            self._checked = 0
            self._blocked = 0
            self._by_category.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "checked_count": self._checked,
                "blocked_count": self._blocked,
                "by_category": dict(self._by_category),
            }


abuse_guard_metrics = AbuseGuardMetrics()


@dataclass
class AbuseCheckResult:
    allowed: bool
    reason: str = ""
    category: str = ""
    notify_cooldown: bool = False


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_text(text: str) -> str:
    cleaned = _INVISIBLE_CHARS_RE.sub("", text or "")
    return re.sub(r"\s+", " ", cleaned.strip().lower())


def _safe_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(str(val or default).strip())))
    except (TypeError, ValueError):
        return default


def is_automated_bot_message(text: str) -> bool:
    """Return True if an inbound text strongly resembles another business account's auto-reply."""
    cleaned = _INVISIBLE_CHARS_RE.sub("", (text or "").strip())
    if len(cleaned) < 10:
        return False
    return any(pat.search(cleaned) for pat in _BOT_AUTO_REPLY_PATTERNS)


def is_gibberish_or_flood_spam(text: str) -> tuple[bool, str]:
    """Detect oversized payloads or single-character flood walls that waste LLM tokens."""
    raw = text or ""
    if len(raw) > MAX_INBOUND_CHARS_FOR_AI:
        return True, f"Oversized inbound message ({len(raw)} chars > {MAX_INBOUND_CHARS_FOR_AI} limit)."
    if _REPEATED_CHAR_FLOOD_RE.search(raw):
        return True, "Repeated-character spam flood detected (30+ identical consecutive characters)."
    return False, ""


def evaluate_inbound_guard(
    db: Any,
    *,
    contact_id: int,
    user_text: str,
    settings: dict[str, str],
    now_utc: datetime | None = None,
) -> AbuseCheckResult:
    """Check whether an AI reply is safe to generate for this contact right now."""
    if settings.get("abuse_guard_enabled", "true") == "false":
        return AbuseCheckResult(allowed=True)

    # 1. Bot-to-bot auto-reply loop prevention (never reply back to another bot's away message)
    if is_automated_bot_message(user_text):
        abuse_guard_metrics.record(False, "bot_loop")
        return AbuseCheckResult(
            allowed=False,
            reason="Detected automated away/bot message; suppressed AI reply to prevent loop.",
            category="bot_loop",
            notify_cooldown=False,
        )

    # 1b. Oversized / repeated-character token-drain flood prevention
    is_flood, flood_reason = is_gibberish_or_flood_spam(user_text)
    if is_flood:
        abuse_guard_metrics.record(False, "flood_spam")
        return AbuseCheckResult(
            allowed=False,
            reason=flood_reason,
            category="flood_spam",
            notify_cooldown=False,
        )

    now = now_utc or _utc_now()
    burst_limit = _safe_int(settings.get("contact_burst_max_per_5min"), 6, 2, 100)
    hourly_limit = _safe_int(settings.get("contact_max_ai_replies_per_hour"), 20, 4, 500)

    since_3m = (now - timedelta(minutes=3)).isoformat(timespec="seconds")
    since_5m = (now - timedelta(minutes=5)).isoformat(timespec="seconds")
    since_15m = (now - timedelta(minutes=15)).isoformat(timespec="seconds")
    since_60m = (now - timedelta(minutes=60)).isoformat(timespec="seconds")

    norm_current = _normalize_text(user_text)

    with db.connect() as conn:
        # 2. Repeated identical inbound spam (>= 3 identical texts within 3 minutes)
        if len(norm_current) >= 3:
            recent_in = conn.execute(
                """
                SELECT content FROM messages
                WHERE contact_id = ? AND direction = 'inbound' AND created_at >= ?
                ORDER BY id DESC LIMIT 10
                """,
                (contact_id, since_3m),
            ).fetchall()
            same_count = sum(1 for r in recent_in if _normalize_text(r["content"]) == norm_current)
            if same_count >= 3:
                abuse_guard_metrics.record(False, "duplicate_spam")
                return AbuseCheckResult(
                    allowed=False,
                    reason=f"Identical inbound message repeated {same_count} times in 3m.",
                    category="duplicate_spam",
                    notify_cooldown=False,
                )

        # 3. Per-contact 5-minute burst & 60-minute AI reply circuit breaker
        row_5m = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM messages
            WHERE contact_id = ? AND direction = 'outbound' AND sender_type = 'ai'
              AND status = 'sent' AND created_at >= ?
            """,
            (contact_id, since_5m),
        ).fetchone()
        cnt_5m = int(row_5m["cnt"] or 0)

        row_60m = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM messages
            WHERE contact_id = ? AND direction = 'outbound' AND sender_type = 'ai'
              AND status = 'sent' AND created_at >= ?
            """,
            (contact_id, since_60m),
        ).fetchone()
        cnt_60m = int(row_60m["cnt"] or 0)

        if cnt_5m >= burst_limit or cnt_60m >= hourly_limit:
            cooldown_msg = _normalize_text(settings.get("abuse_cooldown_message") or "")
            already_notified = False
            if cooldown_msg:
                recent_out = conn.execute(
                    """
                    SELECT content FROM messages
                    WHERE contact_id = ? AND direction = 'outbound' AND created_at >= ?
                    ORDER BY id DESC LIMIT 5
                    """,
                    (contact_id, since_15m),
                ).fetchall()
                already_notified = any(_normalize_text(r["content"]) == cooldown_msg for r in recent_out)

            if cnt_5m >= burst_limit:
                abuse_guard_metrics.record(False, "burst_flood")
                return AbuseCheckResult(
                    allowed=False,
                    reason=f"5-minute AI reply burst limit reached ({cnt_5m}/{burst_limit}).",
                    category="burst_flood",
                    notify_cooldown=not already_notified,
                )
            abuse_guard_metrics.record(False, "hourly_quota")
            return AbuseCheckResult(
                allowed=False,
                reason=f"Hourly per-contact AI reply cap reached ({cnt_60m}/{hourly_limit}).",
                category="hourly_quota",
                notify_cooldown=not already_notified,
            )

    abuse_guard_metrics.record(True)
    return AbuseCheckResult(allowed=True)


def is_duplicate_recent_ai_reply(
    db: Any,
    *,
    contact_id: int,
    candidate_reply: str,
    window_seconds: int = 120,
    now_utc: datetime | None = None,
) -> bool:
    """Return True if the exact same AI reply was already sent to this contact recently."""
    norm = _normalize_text(candidate_reply)
    if not norm:
        return False
    since = ((now_utc or _utc_now()) - timedelta(seconds=max(10, window_seconds))).isoformat(timespec="seconds")
    with db.connect() as conn:
        row = conn.execute(
            """
            SELECT content FROM messages
            WHERE contact_id = ? AND direction = 'outbound' AND sender_type = 'ai'
              AND status = 'sent' AND created_at >= ?
            ORDER BY id DESC LIMIT 1
            """,
            (contact_id, since),
        ).fetchone()
    if not row:
        return False
    return _normalize_text(row["content"]) == norm
