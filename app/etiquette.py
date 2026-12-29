"""Islamic/Muslim courteous etiquette (Adab) helpers for customer-facing replies."""

from __future__ import annotations

import re

MUSLIM_ADAB_SYSTEM_NOTE = (
    "Follow warm, respectful Muslim etiquette (আদব ও শালীনতা): "
    "reply 'ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ' when greeted with Salam, "
    "or open politely with 'আসসালামু আলাইকুম ওয়া রহমাতুল্লাহ' on first contact; "
    "use natural Islamic expressions where fitting (ইনশাআল্লাহ, মাশাআল্লাহ, "
    "আলহামদুলিল্লাহ, জাযাকাল্লাহু খাইরান, ফি আমানিল্লাহ) without overusing them."
)

_SALAM_PATTERNS = re.compile(
    r"(?:"
    r"আস\s*সালামু\s*আলাইকুম|আসসালামু\s*আলাইকুম|সালাম\s*আলাইকুম|স্লামালাইকুম|"
    r"আস\s*সালামু|আসসালামু|আসসালাম|সালাম|"
    r"\bassalamu?\s*alaikum\b|\ba\.?s\.?\s*alaikum\b|"
    r"\bas\s*salamu\s*alaikum\b|\bslam\s*alaikum\b|\bsalam\b|\bsalaam\b|\bassalam\b"
    r")",
    re.IGNORECASE,
)

_GREETING_ONLY_RE = re.compile(
    r"^[\s.,!?;:\-–—।]+"
    r"|[\s.,!?;:\-–—।]+$"
)


def contains_salam(text: str) -> bool:
    """Return True if a customer message contains an Islamic Salam greeting."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return bool(_SALAM_PATTERNS.search(cleaned))


def is_salam_only(text: str) -> bool:
    """Return True when the message is solely a Salam greeting with no extra question."""
    cleaned = _GREETING_ONLY_RE.sub("", (text or "").strip())
    if not cleaned or not contains_salam(cleaned):
        return False
    remainder = _SALAM_PATTERNS.sub("", cleaned)
    remainder = re.sub(
        r"\b(?:wa|warahmatullah|warahmatullahi|wabarakatuh|vai|bhai|apu|sir|madam|ji)\b",
        "",
        remainder,
        flags=re.IGNORECASE,
    )
    remainder = re.sub(
        r"(?:ওয়া\s*রহমাতুল্লাহ|রহমাতুল্লাহ|বারাকাতুহু|ভাই|আপু|স্যার|জি|আছেন|কেমন)",
        "",
        remainder,
    )
    remainder = re.sub(r"[\s.,!?;:\-–—।]+", "", remainder)
    return len(remainder) <= 2


def has_islamic_greeting(text: str) -> bool:
    """Check whether an outgoing reply already opens with a Salam greeting."""
    sample = (text or "").strip()[:120].lower()
    if not sample:
        return False
    return any(
        token in sample
        for token in (
            "আসসালামু",
            "ওয়ালাইকুমুস",
            "ওয়ালাইকুমুস",
            "ওয়ালাইকুম",
            "ওয়ালাইকুম",
            "assalamu",
            "wa alaikum",
            "walaikum",
        )
    )


def ensure_salam_prefix(customer_message: str, reply_text: str) -> str:
    """Ensure a reply gracefully opens with Salam or Wa Alaikumus Salam if missing."""
    reply = (reply_text or "").strip()
    if not reply or has_islamic_greeting(reply):
        return reply
    prefix = (
        "ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ!"
        if contains_salam(customer_message)
        else "আসসালামু আলাইকুম!"
    )
    return f"{prefix} {reply}"
