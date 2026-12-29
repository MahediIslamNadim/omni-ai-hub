"""Deterministic Bengali/Banglish/English Auto Human Handoff detector."""

from __future__ import annotations

from dataclasses import dataclass

_HUMAN_REQUEST_KEYWORDS = (
    "মানুষের সাথে কথা",
    "মানুষের সাথে",
    "সরাসরি কথা",
    "এজেন্ট",
    "অ্যাডমিন",
    "ম্যানেজার",
    "মালিক",
    "রিয়েল পার্সন",
    "রিয়েল পার্সন",
    "কাস্টমার কেয়ার",
    "কাস্টমার কেয়ার",
    "ফোনে কথা বলবো",
    "কল করুন আমাকে",
    "human",
    "real person",
    "live agent",
    "talk to a human",
    "speak to someone",
    "talk to manager",
    "customer care",
    "support agent",
    "manusher sathe",
    "admin er sathe",
    "manager er sathe",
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
    "batpar",
    "protarok",
    "report korbo",
)


_MEDICAL_URGENT_KEYWORDS = (
    "রক্তপাত",
    "রক্ত পড়ছে",
    "রক্ত পড়ছে",
    "ইনফেকশন",
    "পুঁজ",
    "ফুলে গেছে",
    "তীব্র ব্যথা",
    "অতিরিক্ত ব্যথা",
    "রিং খুলে",
    "রিং আটকে",
    "সেলাই খুলে",
    "জ্বর এসেছে",
    "ওষুধের ডোজ",
    "কোন ওষুধ",
    "প্রেসক্রিপশন",
    "ডাক্তারের সাথে কথা",
    "ডাক্তার দেখাতে",
    "জরুরি সমস্যা",
    "bleeding",
    "infection",
    "pus",
    "swelling",
    "severe pain",
    "prescription",
    "dosage",
    "post-op",
    "complication",
    "emergency",
    "doctor er sathe",
    "rokto porche",
    "fule geche",
)


@dataclass
class HandoffTrigger:
    category: str  # "medical_urgent" | "human_request" | "refund_dispute" | "angry_escalation" | "custom_keyword"
    matched_keyword: str
    reason: str


def _parse_custom_keywords(raw: str) -> list[str]:
    return [kw.strip().lower() for kw in (raw or "").split(",") if len(kw.strip()) >= 2]


def detect_handoff_trigger(message_text: str, custom_keywords: str = "") -> HandoffTrigger | None:
    """Detect whether a customer message requires immediate human takeover."""
    text = (message_text or "").strip()
    if not text:
        return None
    low = text.lower()

    for kw in _parse_custom_keywords(custom_keywords):
        if kw in low:
            return HandoffTrigger(
                category="custom_keyword",
                matched_keyword=kw,
                reason=f"Custom handoff keyword matched ({kw})",
            )

    for kw in _MEDICAL_URGENT_KEYWORDS:
        if kw in low:
            return HandoffTrigger(
                category="medical_urgent",
                matched_keyword=kw,
                reason=f"Medical / post-op urgent inquiry detected ({kw})",
            )

    for kw in _ANGRY_ESCALATION_KEYWORDS:
        if kw in low:
            return HandoffTrigger(
                category="angry_escalation",
                matched_keyword=kw,
                reason=f"Angry / complaint escalation detected ({kw})",
            )

    for kw in _REFUND_DISPUTE_KEYWORDS:
        if kw in low:
            return HandoffTrigger(
                category="refund_dispute",
                matched_keyword=kw,
                reason=f"Refund / damaged item dispute detected ({kw})",
            )

    for kw in _HUMAN_REQUEST_KEYWORDS:
        if kw in low:
            return HandoffTrigger(
                category="human_request",
                matched_keyword=kw,
                reason=f"Customer requested a human agent ({kw})",
            )

    return None
