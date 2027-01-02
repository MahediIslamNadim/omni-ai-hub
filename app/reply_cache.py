"""Smart FAQ Reply Cache with Content-Addressed Invalidation (v2.26.48).

Caches stateless single-turn FAQ replies in a thread-safe bounded LRU + TTL
cache to deliver <5ms instant answers and protect free-tier Gemini/Groq/Grok
API quotas from repetitive customer questions (e.g., "দাম কত?", "ভাইয়া ঠিকানা কোথায়?").

Safety & freshness guarantees:
- Cache keys hash the normalized query (with zero-width stripping and safe
  leading greeting/salutation normalization) + full resolved system prompt
  (which embeds business name, system instructions, and matched Knowledge Base
  entries) + target model/endpoint. Any KB or prompt edit invalidates stale
  entries in 0ms.
- Multi-turn conversations (non-empty history), media messages, English/Bengali/
  Banglish personal/booking/clinical-symptom queries, PII (email or English/
  Bengali phone numbers even with spaces/hyphens), high-temperature calls, and
  prompt-injection attempts are strictly bypassed and never cached.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from . import prompt_shield

DEFAULT_MAX_ENTRIES = 256
DEFAULT_TTL_SECONDS = 1800  # 30 minutes
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 86400

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_PUNCT_STRIP_RE = re.compile(r"[?!.,;:'\"()\[\]{}<>`~।|\\/]+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)
_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_PHONE_LIKE_RE = re.compile(r"\d{6,}")
_SPACED_PHONE_RE = re.compile(r"(?:\+?88[\s.\-]?)?01[3-9](?:[\s.\-]?\d){8}")

# Optional polite greeting/salutation prefixes stripped ONLY when a substantive question remains
_LEADING_GREETING_RE = re.compile(
    r"^(?:(?:assalamu\s*alaikum|as\s*salamu\s*alaikum|salam|hello|hi|hey|"
    r"আসসালামু\s*আলাইকুম|সালাম|হ্যালো|হাই|"
    r"bhaiya|vaiya|vai|bhai|sir|doctor|daktar|ভাইয়া|ভাইয়া|ভাই|স্যার)\s+)+",
    re.IGNORECASE | re.UNICODE,
)

# Keywords indicating personal, booking, order, or clinical-symptom messages
# that must always receive a fresh, personalized LLM response.
_NON_CACHEABLE_TERMS = (
    "book",
    "booking",
    "appointment",
    "serial",
    "sirial",
    "order",
    "cancel",
    "complain",
    "complaint",
    "my name",
    "amar nam",
    "amar chele",
    "amar baccha",
    "amar bacha",
    "patient",
    "age",
    "boyos",
    "boyosh",
    "bleeding",
    "infection",
    "swelling",
    "pain",
    "urgent",
    "emergency",
    "rokto",
    "betha",
    "fule",
    "prosrab",
    "puj",
    "jor",
    "somossa",
    "kalke",
    "shukrobar",
    "বুক",
    "বুকিং",
    "অ্যাপয়েন্টমেন্ট",
    "অ্যাপয়েন্টমেন্ট",
    "সিরিয়াল",
    "সিরিয়াল",
    "অর্ডার",
    "ক্যানসেল",
    "আমার নাম",
    "আমার ছেলে",
    "আমার বাচ্চা",
    "রোগী",
    "রোগীর",
    "বয়স",
    "বয়স",
    "রক্ত",
    "ব্যথা",
    "ব্যাথা",
    "ইনফেকশন",
    "ফুলে",
    "প্রস্রাব",
    "জরুরি",
    "জরুরী",
    "সমস্যা",
)


@dataclass
class CacheEntry:
    reply_text: str
    tokens_saved_estimate: int
    matched_kb_titles: list[str]
    model_used: str
    created_at: float
    expires_at: float
    hit_count: int = 0


def parse_cache_ttl(raw_val: str | None) -> int:
    try:
        val = int(float(raw_val or DEFAULT_TTL_SECONDS))
    except (TypeError, ValueError):
        return DEFAULT_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, val))


def _normalize_bengali_unicode(text: str) -> str:
    cleaned = _INVISIBLE_CHARS_RE.sub("", text or "")
    norm = unicodedata.normalize("NFC", cleaned)
    # Normalize Bengali nukta decomposed/precomposed pairs (ড়/ঢ়/য়)
    return (
        norm.replace("ড়", "ড়")
        .replace("ঢ়", "ঢ়")
        .replace("য়", "য়")
    )


def normalize_cache_query(text: str) -> str:
    """Normalize punctuation, whitespace, case, zero-width chars, Bengali nukta, and optional greeting prefix."""
    if not text:
        return ""
    norm = _normalize_bengali_unicode(text)
    norm = _PUNCT_STRIP_RE.sub(" ", norm)
    norm = _WHITESPACE_RE.sub(" ", norm).strip().lower()
    stripped = _LEADING_GREETING_RE.sub("", norm).strip()
    if len(stripped) >= 4:
        return stripped
    return norm


def _contains_pii(text: str) -> bool:
    raw = _INVISIBLE_CHARS_RE.sub("", text or "")
    if "@" in raw:
        return True
    ascii_digits = raw.translate(_BN_TO_EN_DIGITS)
    if _PHONE_LIKE_RE.search(ascii_digits):
        return True
    if _SPACED_PHONE_RE.search(ascii_digits):
        return True
    return False


def is_cacheable_query(
    *,
    user_message: str,
    history: list[dict[str, Any]] | None,
    media_items: list[dict[str, Any]] | None,
    temperature: float,
    enabled: bool = True,
) -> tuple[bool, str]:
    """Return (allowed, reason) deciding whether a query is safe to serve from FAQ cache."""
    if not enabled:
        return False, "disabled"
    if media_items:
        return False, "media_attached"
    if history:
        return False, "multi_turn_history"
    if temperature > 0.7:
        return False, "high_temperature"

    norm = normalize_cache_query(user_message)
    if len(norm) < 2:
        return False, "too_short"
    if len(norm) > 220:
        return False, "too_long"

    if _contains_pii(user_message):
        return False, "pii_detected"

    for term in _NON_CACHEABLE_TERMS:
        norm_term = _normalize_bengali_unicode(term).lower()
        if norm_term in norm:
            return False, "personal_or_booking"

    if prompt_shield.inspect_inbound_message(user_message).flagged:
        return False, "prompt_injection"

    return True, "ok"


def build_cache_key(
    *,
    user_message: str,
    system_text: str,
    base_url: str,
    model: str,
    max_tokens: int,
) -> str:
    """Build a content-addressed SHA-256 cache key that auto-invalidates on KB/prompt/model edits."""
    norm_query = normalize_cache_query(user_message)
    canonical_url = (base_url or "").strip().rstrip("/").lower()
    canonical_model = (model or "").strip().lower()
    payload = "\x1f".join(
        [
            "v1",
            norm_query,
            system_text or "",
            canonical_url,
            canonical_model,
            str(max_tokens),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SmartReplyCache:
    """Thread-safe bounded LRU + TTL cache for stateless FAQ replies."""

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        default_ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self._lock = threading.RLock()
        self._max_entries = max(16, int(max_entries))
        self._default_ttl = max(MIN_TTL_SECONDS, int(default_ttl_seconds))
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._bypassed = 0
        self._bypass_reasons: dict[str, int] = {}
        self._stores = 0
        self._evictions = 0
        self._tokens_saved = 0

    def _prune_expired_locked(self, now: float) -> None:
        expired_keys = [k for k, entry in self._entries.items() if entry.expires_at <= now]
        for k in expired_keys:
            self._entries.pop(k, None)

    def get(self, key: str, *, now: float | None = None) -> CacheEntry | None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            if entry.expires_at <= ts:
                self._entries.pop(key, None)
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            entry.hit_count += 1
            self._hits += 1
            self._tokens_saved += max(0, entry.tokens_saved_estimate)
            return entry

    def put(
        self,
        key: str,
        *,
        reply_text: str,
        tokens_used: int,
        matched_kb_titles: list[str],
        model_used: str,
        ttl_seconds: int | None = None,
        now: float | None = None,
    ) -> bool:
        clean_reply = (reply_text or "").strip()
        if len(clean_reply) < 4:
            return False
        ts = time.monotonic() if now is None else now
        ttl = self._default_ttl if ttl_seconds is None else max(MIN_TTL_SECONDS, int(ttl_seconds))
        with self._lock:
            self._prune_expired_locked(ts)
            if key in self._entries:
                self._entries.move_to_end(key)
            self._entries[key] = CacheEntry(
                reply_text=clean_reply,
                tokens_saved_estimate=max(0, int(tokens_used or 0)),
                matched_kb_titles=list(matched_kb_titles),
                model_used=model_used,
                created_at=ts,
                expires_at=ts + ttl,
            )
            self._stores += 1
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1
            return True

    def record_bypass(self, reason: str = "") -> None:
        label = (reason or "unspecified").strip().lower() or "unspecified"
        with self._lock:
            self._bypassed += 1
            self._bypass_reasons[label] = self._bypass_reasons.get(label, 0) + 1

    def invalidate_all(self) -> int:
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            return count

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self._hits = 0
            self._misses = 0
            self._bypassed = 0
            self._bypass_reasons.clear()
            self._stores = 0
            self._evictions = 0
            self._tokens_saved = 0

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._prune_expired_locked(ts)
            lookups = self._hits + self._misses
            hit_rate = round((self._hits / lookups) * 100.0, 1) if lookups > 0 else 0.0
            return {
                "active_entries": len(self._entries),
                "max_entries": self._max_entries,
                "default_ttl_seconds": self._default_ttl,
                "hits": self._hits,
                "misses": self._misses,
                "bypassed": self._bypassed,
                "bypass_reasons": dict(self._bypass_reasons),
                "stores": self._stores,
                "evictions": self._evictions,
                "tokens_saved": self._tokens_saved,
                "hit_rate_pct": hit_rate,
            }


faq_reply_cache = SmartReplyCache()
