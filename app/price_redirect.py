"""Price / Fee Inquiry Direct-Call Redirect guardrail for OmniAI Hub (v2.26.33)."""

from __future__ import annotations

import re

DEFAULT_BN_PRICE_CALL_MESSAGE = (
    "আসসালামু আলাইকুম! সঠিক ফি/খরচ ও বিস্তারিত জানতে অনুগ্রহ করে সরাসরি আমাদের হটলাইনে কল করুন: {phone}। "
    "আমাদের প্রতিনিধি ইনশাআল্লাহ আপনাকে বিস্তারিত জানিয়ে দেবেন।"
)

DEFAULT_BN_PRICE_CALL_MESSAGE_NO_PHONE = (
    "আসসালামু আলাইকুম! সঠিক ফি/খরচ ও বিস্তারিত জানতে অনুগ্রহ করে সরাসরি আমাদের হটলাইন নম্বরে কল করুন। "
    "আমাদের প্রতিনিধি ইনশাআল্লাহ আপনাকে বিস্তারিত জানিয়ে দেবেন।"
)

_PRICE_PATTERNS = re.compile(
    r"(?:"
    r"দাম|টাকা\s*কত|কত\s*টাকা|কতো\s*টাকা|টাকা\s*লাগবে|কত\s*লাগবে|কতো\s*লাগবে|খরচ|ফি\b|চার্জ|রেট|মূল্য|প্যাকেজ\s*কত|বাজেট"
    r"|\bdam\b|\bkoto\s*taka\b|\btaka\s*koto\b|\bkoto\s*tk\b|\btk\s*koto\b"
    r"|\bkoto\s*lagbe\b|\btaka\s*lagbe\b|\bkoto\s*porbe\b|\bkhoroch\b|\bkhoroc\b"
    r"|\bfee\b|\bfees\b|\bprice\b|\bpricing\b|\bcost\b|\bhow\s+much\b|\bcharge[s]?\b|\brate[s]?\b|\bquote\b|\bquotation\b"
    r")",
    re.IGNORECASE,
)

_NON_PRICE_TOPIC_PATTERNS = re.compile(
    r"(?:"
    r"ঠিকানা|কোথায়|কোথায়|লোকেশন|কয়টা|কয়টা|খোলা|বন্ধ|সময়|সময়|সিরিয়াল|সিরিয়াল|বুকিং|ব্যথা|রক্ত|বয়স|বয়স|ডাক্তার|রিপোর্ট"
    r"|\baddress\b|\blocation\b|\bwhere\b|\bopen\b|\bclose\b|\bhours?\b|\btime\b|\bserial\b|\bappointment\b|\bbook(?:ing)?\b|\bpain\b|\bdoctor\b"
    r")",
    re.IGNORECASE,
)


def is_price_inquiry(text: str | None) -> bool:
    """Return True if the customer message asks about price, fee, charge, or cost."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return bool(_PRICE_PATTERNS.search(cleaned))


def is_pure_price_inquiry(text: str | None) -> bool:
    """Return True for focused price/fee questions that can be answered deterministically without calling the LLM."""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) > 140:
        return False
    if not _PRICE_PATTERNS.search(cleaned):
        return False
    if _NON_PRICE_TOPIC_PATTERNS.search(cleaned):
        return False
    return True


def format_price_call_reply(settings: dict[str, str]) -> str:
    """Build the customer-facing direct-call message for price/fee inquiries."""
    phone = (settings.get("price_call_redirect_phone") or "").strip()
    template = (settings.get("price_call_redirect_message") or "").strip()

    if template:
        if "{phone}" in template:
            return template.replace("{phone}", phone or "আমাদের অফিস নম্বর").strip()
        if phone and phone not in template:
            return f"{template}\nসরাসরি কল করুন: {phone}"
        return template

    if phone:
        return DEFAULT_BN_PRICE_CALL_MESSAGE.format(phone=phone)
    return DEFAULT_BN_PRICE_CALL_MESSAGE_NO_PHONE


def build_price_call_directive(settings: dict[str, str] | None) -> str:
    """Return a strict system-prompt directive when Price/Fee Direct-Call Redirect is enabled."""
    if not settings or settings.get("price_call_redirect_enabled", "false") != "true":
        return ""
    phone = (settings.get("price_call_redirect_phone") or "").strip()
    phone_clause = f" directly at {phone}" if phone else " directly by phone"
    return (
        "STRICT PRICE / FEE INQUIRY POLICY: NEVER quote, estimate, or guess any price, fee, cost, or charge in chat "
        "(even if the customer asks alongside other questions like address or hours). "
        f"For any price/fee/cost question, politely ask the customer to call{phone_clause} for exact fee details."
    )
