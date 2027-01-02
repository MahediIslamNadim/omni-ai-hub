"""Deterministic Bengali/Banglish/English Order & Lead extractor for customer chats (v2.26.47)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")

# Bangladesh mobile numbers (013-019, optional +880/880/+88/88, optional spaces/hyphens/dots/parens) or international +...
_BD_PHONE_RE = re.compile(
    r"(?:\+?88[\s.\-]?)?\(?(01[3-9])\)?(?:[\s.\-]?\d){8}\b"
    r"|(?:\+?880[\s.\-]?)\(?(1[3-9])\)?(?:[\s.\-]?\d){8}\b"
)
_INTL_PHONE_RE = re.compile(r"(?<!\d)(\+\d{1,3}[\s-]?\d{7,12})\b")

_ORDER_KEYWORDS = (
    "অর্ডার",
    "order",
    "কনফার্ম",
    "confirm",
    "নিব",
    "নেব",
    "নিতে চাই",
    "পাঠিয়ে দিন",
    "পাঠিয়ে দিন",
    "পাঠান",
    "ডেলিভারি",
    "delivery",
    "বুক",
    "book",
    "cash on delivery",
    "cod",
    "কিনব",
    "কিনতে চাই",
)


_APPOINTMENT_KEYWORDS = (
    "সিরিয়াল",
    "সিরিয়াল",
    "serial",
    "অ্যাপয়েন্টমেন্ট",
    "অ্যাপয়েন্টমেন্ট",
    "appointment",
    "বুকিং",
    "booking",
    "মুসলমানি",
    "খতনা",
    "সুন্নতে খতনা",
    "circumcision",
    "ডিভাইস",
    "কসমেটিক",
    "musolmani",
    "musalmani",
    "khotna",
    "khatna",
    "sunnote khotna",
    "device khotna",
    "cosmetic khotna",
)

_AGE_PATTERN = re.compile(
    r"(?:বয়স|বয়স|age|boyosh|boyos|boish)\s*[:=\-]?\s*"
    r"(\d{1,2}\s*(?:বছর|মাস|দিন|years?|yrs?|months?|mos?|bochor|bosor|mash|mas|din)|[০-৯]{1,2}\s*(?:বছর|মাস|দিন))"
    r"|(\b\d{1,2}\s*(?:বছর|মাস|years?|yrs?|months?|bochor|bosor|mash|mas)\b)",
    re.IGNORECASE,
)

_DATE_HINT_PATTERN = re.compile(
    r"(শুক্রবার|শনিবার|রবিবার|সোমবার|মঙ্গলবার|বুধবার|বৃহস্পতিবার|আগামীকাল|কালকে|পরশু|আজকে|"
    r"friday|saturday|sunday|monday|tuesday|wednesday|thursday|tomorrow|today|"
    r"shukrobar|shonibar|robibar|sombar|mongolbar|budhbar|brihoshpotibar|agamikal|kalke|porshu|ajke|"
    r"\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b)",
    re.IGNORECASE,
)

_LEAD_KEYWORDS = (
    "কল দিন",
    "কল করুন",
    "call me",
    "call back",
    "যোগাযোগ",
    "নাম্বার দিলাম",
    "ফোন নাম্বার",
    "ঠিকানা",
    "address",
    "phone",
    "mobile",
    "number",
    "namber",
    "call den",
    "jogajog",
)

_NAME_PATTERNS = [
    re.compile(r"(?:^|[\n,;])\s*(?:নাম|name|customer\s*name|nam)\s*[:=\-]\s*([^\n,;]{2,60})", re.IGNORECASE),
    re.compile(r"(?:আমার\s+নাম|my\s+name\s+is|amar\s+nam)\s+([^\n,;.।]{2,50})", re.IGNORECASE),
]

_ADDRESS_PATTERNS = [
    re.compile(
        r"(?:^|[\n;])\s*(?:ঠিকানা|address|location|delivery\s*address|বাসা|এলাকা|thikana|gram)\s*[:=\-]\s*([^\n;]{3,160})",
        re.IGNORECASE,
    ),
]

_PRODUCT_PATTERNS = [
    re.compile(
        r"(?:^|[\n;])\s*(?:প্রোডাক্ট|পণ্য|product|item|model|মডেল|সার্ভিস|service|অর্ডার)\s*[:=\-]\s*([^\n;]{2,120})",
        re.IGNORECASE,
    ),
]

_ADDRESS_HINTS = (
    "ঢাকা",
    "dhaka",
    "সিলেট",
    "sylhet",
    "চট্টগ্রাম",
    "chittagong",
    "chattogram",
    "রাজশাহী",
    "খুলনা",
    "বরিশাল",
    "রংপুর",
    "ময়মনসিংহ",
    "কুমিল্লা",
    "গাজীপুর",
    "নারায়ণগঞ্জ",
    "মিরপুর",
    "mirpur",
    "ধানমন্ডি",
    "dhanmondi",
    "উত্তরা",
    "uttara",
    "গুলশান",
    "বনানী",
    "মোহাম্মদপুর",
    "রোড",
    "road",
    "হাউজ",
    "house",
    "বাড়ি",
    "বাড়ি",
    "থানা",
    "জেলা",
    "বাজার",
    "bazar",
    "bazaar",
    "কাটখাল",
    "katkhal",
    "মিঠামইন",
    "mithamain",
    "কিশোরগঞ্জ",
    "kishoreganj",
    "ইটনা",
    "itna",
    "অষ্টগ্রাম",
    "austagram",
    "astagram",
    "নিকলী",
    "nikli",
    "করিমগঞ্জ",
    "karimganj",
    "বাজিতপুর",
    "bajitpur",
    "ভৈরব",
    "bhairab",
    "কদমচাল",
    "kodomchal",
    "কটিয়াদী",
    "কটিয়াদী",
    "katiadi",
    "হোসেনপুর",
    "hossainpur",
    "পাকুন্দিয়া",
    "পাকুন্দিয়া",
    "pakundia",
    "তাড়াইল",
    "তাড়াইল",
    "tarail",
    "উপজেলা",
    "upazila",
    "গ্রাম",
    "gram",
)


@dataclass
class ExtractedLead:
    lead_type: str  # "order" | "appointment" | "lead"
    customer_name: str
    phone: str
    address: str
    product: str
    notes: str


def normalize_digits(text: str) -> str:
    cleaned = _INVISIBLE_CHARS_RE.sub("", text or "")
    return cleaned.translate(_BENGALI_DIGITS)


def extract_phone(text: str) -> str:
    normalized = normalize_digits(text)
    bd_match = _BD_PHONE_RE.search(normalized)
    if bd_match:
        digits = re.sub(r"\D+", "", bd_match.group(0))
        if digits.startswith("8801") and len(digits) == 13:
            digits = digits[2:]
        if len(digits) == 11 and digits.startswith("01"):
            return digits
    intl_match = _INTL_PHONE_RE.search(normalized)
    if intl_match:
        cleaned = re.sub(r"[\s-]+", "", intl_match.group(1))
        if 10 <= len(cleaned) <= 16:
            return cleaned
    return ""


def _extract_by_patterns(text: str, patterns: list[re.Pattern[str]]) -> str:
    for pat in patterns:
        m = pat.search(text)
        if m:
            val = m.group(1).strip(" .।,-")
            if val:
                return val
    return ""


def _extract_address_fallback(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if len(stripped) < 6:
            continue
        low = stripped.lower()
        if any(hint in low for hint in _ADDRESS_HINTS):
            # Remove phone number from address snippet if on the same line
            cleaned = _BD_PHONE_RE.sub("", normalize_digits(stripped)).strip(" ,.-:")
            if len(cleaned) >= 4:
                return cleaned[:160]
    return ""


def _match_kb_product(text: str, kb_entries: list[dict[str, Any]]) -> str:
    low = text.lower()
    best_title = ""
    best_score = 0
    for entry in kb_entries:
        title = (entry.get("title") or "").strip()
        if not title:
            continue
        score = 0
        if title.lower() in low:
            score += 5
        for kw in (entry.get("keywords") or "").split(","):
            kw_clean = kw.strip().lower()
            if len(kw_clean) >= 3 and kw_clean in low:
                score += 2
        if score > best_score:
            best_score = score
            best_title = title
    return best_title if best_score >= 2 else ""


def extract_lead_from_chat(
    *,
    current_message: str,
    recent_customer_messages: list[str] | None = None,
    contact_display_name: str = "",
    kb_entries: list[dict[str, Any]] | None = None,
) -> ExtractedLead | None:
    """Extract structured order/lead fields from Bengali, Banglish, or English customer chats."""
    combined_parts = [m.strip() for m in (recent_customer_messages or [])[-3:] if m and m.strip()]
    if current_message.strip():
        if not combined_parts or combined_parts[-1] != current_message.strip():
            combined_parts.append(current_message.strip())
    combined = "\n".join(combined_parts)
    if not combined:
        return None

    low_combined = combined.lower()
    low_current = current_message.lower()

    phone = extract_phone(current_message) or extract_phone(combined)
    has_appointment_intent = any(kw in low_combined for kw in _APPOINTMENT_KEYWORDS)
    has_order_intent = any(kw in low_combined for kw in _ORDER_KEYWORDS)
    has_lead_intent = any(kw in low_current for kw in _LEAD_KEYWORDS) or any(kw in low_combined for kw in _LEAD_KEYWORDS)

    normalized_combined = normalize_digits(combined)
    age_match = _AGE_PATTERN.search(normalized_combined)
    child_age = (age_match.group(1) or age_match.group(2)).strip() if age_match else ""
    date_match = _DATE_HINT_PATTERN.search(normalized_combined)
    preferred_date = date_match.group(1).strip() if date_match else ""

    # Only trigger capture when a phone number is shared, or strong order/appointment intent with details exists
    address = _extract_by_patterns(current_message, _ADDRESS_PATTERNS) or _extract_by_patterns(combined, _ADDRESS_PATTERNS)
    if not address and (phone or has_order_intent or has_appointment_intent):
        address = _extract_address_fallback(combined)

    product = _extract_by_patterns(current_message, _PRODUCT_PATTERNS) or _extract_by_patterns(combined, _PRODUCT_PATTERNS)
    if not product and kb_entries:
        product = _match_kb_product(combined, kb_entries)

    has_explicit_details = bool(phone or address or child_age or preferred_date or product)
    if not phone and not ((has_order_intent or has_appointment_intent) and has_explicit_details):
        return None

    if has_appointment_intent:
        parts = [product or "ডিভাইস কসমেটিক মুসলমানি"]
        if child_age and "বয়স:" not in parts[0]:
            parts.append(f"বয়স: {child_age}")
        if preferred_date and "তারিখ:" not in parts[0]:
            parts.append(f"তারিখ: {preferred_date}")
        product = " | ".join(parts)
    if not phone and not has_lead_intent and not has_order_intent and not has_appointment_intent:
        return None

    name = (
        _extract_by_patterns(current_message, _NAME_PATTERNS)
        or _extract_by_patterns(combined, _NAME_PATTERNS)
        or (contact_display_name.strip() if contact_display_name else "")
    )

    lead_type = "appointment" if has_appointment_intent else ("order" if has_order_intent else "lead")
    notes = current_message.strip()[:300]

    return ExtractedLead(
        lead_type=lead_type,
        customer_name=name[:100],
        phone=phone[:32],
        address=address[:200],
        product=product[:160],
        notes=notes,
    )
