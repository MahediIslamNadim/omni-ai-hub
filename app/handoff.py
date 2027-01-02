"""Deterministic Bengali/Banglish/English Auto Human Handoff detector (v2.26.47)."""

from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from typing import Any

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")


def _normalize_text(text: str) -> str:
    """Normalize case, strip invisible zero-width chars, and unify Bengali NFC + nukta variants (ড়/ঢ়/য়)."""
    cleaned = _INVISIBLE_CHARS_RE.sub("", text or "")
    norm = unicodedata.normalize("NFC", cleaned)
    norm = (
        norm.replace("\u09a1\u09bc", "\u09dc")
        .replace("\u09a2\u09bc", "\u09dd")
        .replace("\u09af\u09bc", "\u09df")
    )
    return " ".join(norm.strip().lower().split())


_HUMAN_REQUEST_KEYWORDS = (
    "মানুষের সাথে কথা",
    "মানুষের সাথে",
    "সরাসরি কথা",
    "এজেন্ট",
    "অ্যাডমিন",
    "ম্যানেজার",
    "মালিক",
    "রিয়েল পার্সন",
    "কাস্টমার কেয়ার",
    "ফোনে কথা বলবো",
    "কল করুন আমাকে",
    "কল দিন আমাকে",
    "human",
    "real person",
    "live agent",
    "talk to a human",
    "speak to someone",
    "talk to manager",
    "customer care",
    "support agent",
    "manusher sathe",
    "manush er sathe",
    "admin er sathe",
    "manager er sathe",
    "sorasori kotha",
    "call den amake",
)

_REFUND_DISPUTE_KEYWORDS = (
    "রিফান্ড",
    "টাকা ফেরত",
    "টাকা রিটার্ন",
    "রিটার্ন চাই",
    "পণ্য নষ্ট",
    "নষ্ট প্রোডাক্ট",
    "ভাঙা প্রোডাক্ট",
    "ভাঙ্গা প্রোডাক্ট",
    "ভুল প্রোডাক্ট",
    "ড্যামেজ",
    "refund",
    "money back",
    "chargeback",
    "taka ferot",
    "taka back",
    "return money",
    "damaged product",
    "defective",
    "wrong item",
)

_ANGRY_ESCALATION_KEYWORDS = (
    "প্রতারক",
    "বাটপার",
    "ফ্রড",
    "চিটার",
    "বাজে সার্ভিস",
    "বাজে ব্যবহার",
    "জঘন্য",
    "অভিযোগ",
    "কেস করবো",
    "মামলা",
    "পুলিশ",
    "ভোক্তা অধিকার",
    "বিরক্তিকর",
    "scam",
    "scammer",
    "fraud",
    "cheater",
    "worst service",
    "terrible service",
    "pathetic",
    "complaint",
    "legal action",
    "baje service",
    "baje bebohar",
    "batpar",
    "protarok",
    "report korbo",
)

_MEDICAL_URGENT_KEYWORDS = (
    "রক্তপাত",
    "রক্ত পড়ছে",
    "রক্ত বের হচ্ছে",
    "রক্ত জমাট",
    "ইনফেকশন",
    "পুঁজ",
    "পুজ বের",
    "ফুলে গেছে",
    "তীব্র ব্যথা",
    "তীব্র ব্যাথা",
    "অতিরিক্ত ব্যথা",
    "অতিরিক্ত ব্যাথা",
    "রিং খুলে",
    "রিং আটকে",
    "সেলাই খুলে",
    "ব্যান্ডেজ খুলে",
    "ড্রেসিং খুলে",
    "প্রস্রাব আটকে",
    "প্রস্রাব হচ্ছে না",
    "প্রস্রাব করতে পারছে না",
    "কালো হয়ে গেছে",
    "নীল হয়ে গেছে",
    "ফোস্কা",
    "অ্যালার্জি",
    "জ্বর এসেছে",
    "ওষুধের ডোজ",
    "কোন ওষুধ",
    "প্রেসক্রিপশন",
    "ডাক্তারের সাথে কথা",
    "ডাক্তার দেখাতে",
    "জরুরি সমস্যা",
    "জরুরী সমস্যা",
    "bleeding",
    "infection",
    "pus",
    "swelling",
    "severe pain",
    "cannot urinate",
    "urine blocked",
    "allergy",
    "prescription",
    "dosage",
    "post-op",
    "complication",
    "emergency",
    "doctor er sathe",
    "doctor dekhate",
    "rokto porche",
    "rokto ber hocche",
    "rokto jomat",
    "fule geche",
    "beshi betha",
    "tibro betha",
    "ring khule",
    "selai khule",
    "bandage khule",
    "dressing khule",
    "prosrab atke",
    "prosrab hocche na",
    "kalo hoye geche",
    "puj ber hocche",
    "jor esheche",
)

_NORM_HUMAN = tuple(_normalize_text(k) for k in _HUMAN_REQUEST_KEYWORDS)
_NORM_REFUND = tuple(_normalize_text(k) for k in _REFUND_DISPUTE_KEYWORDS)
_NORM_ANGRY = tuple(_normalize_text(k) for k in _ANGRY_ESCALATION_KEYWORDS)
_NORM_MEDICAL = tuple(_normalize_text(k) for k in _MEDICAL_URGENT_KEYWORDS)


class HandoffMetrics:
    """Thread-safe runtime counters for deterministic human handoff triggers."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._checked = 0
        self._triggered = 0
        self._by_category: dict[str, int] = {}

    def record(self, category: str | None) -> None:
        with self._lock:
            self._checked += 1
            if category:
                self._triggered += 1
                self._by_category[category] = self._by_category.get(category, 0) + 1

    def reset(self) -> None:
        with self._lock:
            self._checked = 0
            self._triggered = 0
            self._by_category.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "checked_count": self._checked,
                "triggered_count": self._triggered,
                "by_category": dict(self._by_category),
            }


handoff_metrics = HandoffMetrics()


@dataclass
class HandoffTrigger:
    category: str  # "medical_urgent" | "human_request" | "refund_dispute" | "angry_escalation" | "custom_keyword"
    matched_keyword: str
    reason: str


def get_handoff_priority(trigger: HandoffTrigger | None) -> str:
    """Return triage priority label ('P0-URGENT', 'P1-HIGH', 'P2-NORMAL', or 'NONE')."""
    if trigger is None:
        return "NONE"
    if trigger.category == "medical_urgent":
        return "P0-URGENT"
    if trigger.category in ("angry_escalation", "refund_dispute"):
        return "P1-HIGH"
    return "P2-NORMAL"


def _parse_custom_keywords(raw: str) -> list[str]:
    return [
        _normalize_text(kw)
        for kw in (raw or "").split(",")
        if len(_normalize_text(kw)) >= 2
    ]


def detect_handoff_trigger(message_text: str, custom_keywords: str = "") -> HandoffTrigger | None:
    """Detect whether a customer message requires immediate human takeover."""
    low = _normalize_text(message_text)
    if not low:
        return None

    for kw in _parse_custom_keywords(custom_keywords):
        if kw in low:
            handoff_metrics.record("custom_keyword")
            return HandoffTrigger(
                category="custom_keyword",
                matched_keyword=kw,
                reason=f"Custom handoff keyword matched ({kw})",
            )

    for kw in _NORM_MEDICAL:
        if kw in low:
            handoff_metrics.record("medical_urgent")
            return HandoffTrigger(
                category="medical_urgent",
                matched_keyword=kw,
                reason=f"Medical / post-op urgent inquiry detected ({kw})",
            )

    for kw in _NORM_ANGRY:
        if kw in low:
            handoff_metrics.record("angry_escalation")
            return HandoffTrigger(
                category="angry_escalation",
                matched_keyword=kw,
                reason=f"Angry / complaint escalation detected ({kw})",
            )

    for kw in _NORM_REFUND:
        if kw in low:
            handoff_metrics.record("refund_dispute")
            return HandoffTrigger(
                category="refund_dispute",
                matched_keyword=kw,
                reason=f"Refund / damaged item dispute detected ({kw})",
            )

    for kw in _NORM_HUMAN:
        if kw in low:
            handoff_metrics.record("human_request")
            return HandoffTrigger(
                category="human_request",
                matched_keyword=kw,
                reason=f"Customer requested a human agent ({kw})",
            )

    handoff_metrics.record(None)
    return None
