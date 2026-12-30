"""Per-Contact Anti-Spam Flood Circuit Breaker, Bot-Loop Guard & Duplicate-Echo Shield (v2.2.0).

Protects free/paid LLM quotas and WhatsApp monthly message quotas from:
  1. Bot-to-bot infinite auto-reply loops (away messages / automated greetings).
  2. Repeated identical message spam from a single contact.
  3. High-frequency message floods (5-minute burst & 60-minute per-contact caps).
  4. Duplicate back-to-back AI reply echoes within a short window.
"""

from __future__ import annotations

import re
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

_BOT_AUTO_REPLY_PATTERNS = (
    re.compile(r"\b(?:automated\s+(?:response|reply|message)|auto[- ]?reply|out\s+of\s+office)\b", re.IGNORECASE),
    re.compile(r"\b(?:thank(?:s|\s+you)\s+for\s+(?:contacting|messaging)\s+us.*?(?:away|shortly|soon|unavailable))\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\b(?:we(?:'re|\s+are)\s+currently\s+(?:away|closed|unavailable))\b", re.IGNORECASE),
    re.compile(r"(?:অটোমেটেড\s+রিপ্লাই|অটো\s*রিপ্লাই|এই\s+মুহূর্তে\s+অনলাইনে\s+নেই|অফিস\s+টাইম\s+এখন\s+শেষ)", re.IGNORECASE),
)


@dataclass
class AbuseCheckResult:
    allowed: bool
    reason: str = ""
    category: str = ""
    notify_cooldown: bool = False


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _safe_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(str(val or default).strip())))
    except (TypeError, ValueError):
        return default


def is_automated_bot_message(text: str) -> bool:
    """Return True if an inbound text strongly resembles another business account's auto-reply."""
    cleaned = (text or "").strip()
    if len(cleaned) < 10:
        return False
    return any(pat.search(cleaned) for pat in _BOT_AUTO_REPLY_PATTERNS)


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
        return AbuseCheckResult(
            allowed=False,
            reason="Detected automated away/bot message; suppressed AI reply to prevent loop.",
            category="bot_loop",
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
                return AbuseCheckResult(
                    allowed=False,
                    reason=f"5-minute AI reply burst limit reached ({cnt_5m}/{burst_limit}).",
                    category="burst_flood",
                    notify_cooldown=not already_notified,
                )
            return AbuseCheckResult(
                allowed=False,
                reason=f"Hourly per-contact AI reply cap reached ({cnt_60m}/{hourly_limit}).",
                category="hourly_quota",
                notify_cooldown=not already_notified,
            )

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
