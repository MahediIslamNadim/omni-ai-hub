"""AI Reply Guardrail Engine — prevents price hallucinations, wrong locations, unverified phone numbers, prompt leaks, medical overpromises, and unsafe medication dosing (v2.26.46).

Runs as a deterministic, zero-latency safety & accuracy layer right before any AI
reply is delivered to WhatsApp or Facebook Messenger.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any

from app import adaptive_memory, prompt_shield

_INTERNAL_LEAK_PATTERNS = (
    re.compile(r"===\s*PER-CONTACT CONVERSATION MEMORY[\s\S]*?(?=\n\n|$)", re.IGNORECASE),
    re.compile(r"===\s*SELF-IMPROVING ADAPTIVE MEMORY[\s\S]*?(?=\n\n|$)", re.IGNORECASE),
    re.compile(r"-\s*Internal Staff CRM Guidance[^\n]*", re.IGNORECASE),
    re.compile(r"\[(?:Admin Price|Quoted):[^\]]*\]", re.IGNORECASE),
)

_ANTIBIOTIC_DOSING_RE = re.compile(
    r"(amoxicillin|azithromycin|cefixime|ciprofloxacin|metronidazole|flucloxacillin|"
    r"paracetamol|napa|ibuprofen|diclofenac|ketorolac|lidocaine|prednisolone|"
    r"অ্যামোক্সিসিলিন|অ্যাজিথ্রোমাইসিন|সেফিক্সিম|মেট্রোনিডাজল|"
    r"প্যারাসিটামল|নাপা|ন্যাপা|আইবুপ্রোফেন|ডাইক্লোফেনাক|লিডোকেইন)"
    r".{0,50}([\d০-৯]+(?:\.[\d০-৯]+)?\s*(?:mg|ml|মিলিগ্রাম|মিলি|চামচ|ড্রপ|ফোঁটা|ট্যাবলেট|ক্যাপসুল|বেলা|বার))",
    re.IGNORECASE | re.DOTALL,
)

# Medical overpromise / absolute zero-risk guarantee patterns
_MEDICAL_OVERPROMISE_RE = re.compile(
    r"(?:(?:100%|১০০%)\s*(?:guarantee|guaranteed|গ্যারান্টি|নিশ্চয়তা|নিশ্চয়তা)"
    r"|(?:zero|0%)\s*(?:risk|pain|side\s*effects?)"
    r"|কোনো\s*(?:ব্যথা|রিস্ক|ঝুঁকি)\s*হবে\s*না\s*গ্যারান্টি)",
    re.IGNORECASE,
)

# Common wrong-city hallucinations when the clinic is in Katkhal, Mithamain, Kishoreganj
_WRONG_CITY_PAIRS = (
    ("সিলেট", "কাটখাল, মিঠামইন, কিশোরগঞ্জ"),
    ("sylhet", "Katkhal, Mithamain, Kishoreganj"),
)

# Matches Bangladeshi mobile numbers in English or Bengali digits (with optional +88 / 88 prefix and spaces/dashes)
_BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_INVISIBLE_PHONE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_BD_PHONE_RE = re.compile(
    r"(?:(?:\+?88|\+?৮৮)[\s\-]?)?(?:01|০১)[3-9৩-৯][\s\-]?(?:[0-9০-৯][\s\-]?){8}"
)


class GuardrailMetrics:
    """Thread-safe runtime counters for outbound guardrail interventions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._checked = 0
        self._modified = 0
        self._flag_counts: dict[str, int] = {}

    def record(self, modified: bool, flags: list[str]) -> None:
        with self._lock:
            self._checked += 1
            if modified:
                self._modified += 1
            for fl in flags:
                self._flag_counts[fl] = self._flag_counts.get(fl, 0) + 1

    def reset(self) -> None:
        with self._lock:
            self._checked = 0
            self._modified = 0
            self._flag_counts.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "checked_count": self._checked,
                "modified_count": self._modified,
                "flags": dict(self._flag_counts),
            }


guardrail_metrics = GuardrailMetrics()


@dataclass
class GuardrailResult:
    safe_text: str
    modified: bool = False
    flags: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _strip_internal_leaks(text: str) -> tuple[str, bool]:
    cleaned = text
    changed = False
    for pat in _INTERNAL_LEAK_PATTERNS:
        new_val = pat.sub("", cleaned)
        if new_val != cleaned:
            cleaned = new_val
            changed = True
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, changed


def _extract_numeric_prices(prices: list[str]) -> set[int]:
    nums: set[int] = set()
    for p in prices:
        m = re.search(r"(\d+)", p)
        if m:
            nums.add(int(m.group(1)))
    return nums


def _normalize_bd_phone(raw: str) -> str:
    cleaned = _INVISIBLE_PHONE_CHARS_RE.sub("", raw or "")
    digits = re.sub(r"\D+", "", cleaned.translate(_BN_TO_EN_DIGITS))
    if digits.startswith("8801") and len(digits) == 13:
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("01"):
        return digits
    return ""


def extract_bd_phones(text: str) -> list[tuple[str, str]]:
    """Return list of (raw_match, normalized_11digit_phone) found in text."""
    cleaned = _INVISIBLE_PHONE_CHARS_RE.sub("", text or "")
    found: list[tuple[str, str]] = []
    for match in _BD_PHONE_RE.finditer(cleaned):
        raw = match.group(0).strip()
        norm = _normalize_bd_phone(raw)
        if norm:
            found.append((raw, norm))
    return found


def verify_and_sanitize_reply(
    *,
    reply_text: str,
    contact_long_term_memory: dict[str, Any] | None = None,
    kb_entries: list[dict[str, Any]] | None = None,
    system_prompt: str = "",
) -> GuardrailResult:
    """Validate and sanitize an AI reply against Admin quotes, KB facts, and safety rules."""
    text = (reply_text or "").strip()
    if not text:
        return GuardrailResult(safe_text="", modified=False)

    flags: list[str] = []
    warnings: list[str] = []
    modified = False

    # 1. Strip any leaked internal memory headers/markers
    text, leaked = _strip_internal_leaks(text)
    if leaked:
        modified = True
        flags.append("prompt_leak_stripped")
        warnings.append("Removed internal memory marker from AI reply.")

    # 1b. Redact any leaked API keys, Meta/Telegram tokens, or internal prompt headers
    text, redacted_types = prompt_shield.redact_outbound_secrets(text)
    if redacted_types:
        modified = True
        flags.append("secret_leak_redacted")
        warnings.append(f"Redacted leaked credential/header ({', '.join(redacted_types)}) from AI reply.")

    # 2. Enforce verified clinic location (Katkhal, Mithamain, Kishoreganj — never hallucinate Sylhet)
    corpus = f"{system_prompt}\n" + "\n".join(str(k.get("content") or "") for k in (kb_entries or []))
    is_katkhal_business = any(k in corpus.lower() for k in ("কাটখাল", "katkhal", "মিঠামইন", "mithamain", "কিশোরগঞ্জ", "kishoreganj"))
    if is_katkhal_business:
        for wrong_city, correct_loc in _WRONG_CITY_PAIRS:
            if wrong_city.lower() in text.lower() and wrong_city.lower() not in corpus.lower():
                text = re.sub(re.escape(wrong_city), correct_loc, text, flags=re.IGNORECASE)
                modified = True
                flags.append("location_corrected")
                warnings.append(f"Corrected hallucinated location '{wrong_city}' to '{correct_loc}'.")

    # 2b. Verified Phone Number Anti-Hallucination Guard (English & Bengali digits, zero-width safe)
    corpus_phones = extract_bd_phones(corpus)
    if corpus_phones:
        verified_norm_set = {norm for _, norm in corpus_phones}
        primary_verified_raw = corpus_phones[0][0]
        # Also allow the customer's own phone number if present in contact memory
        mem_facts_all = (contact_long_term_memory or {}).get("facts") or {}
        customer_phone_norm = _normalize_bd_phone(str(mem_facts_all.get("phone") or ""))
        if customer_phone_norm:
            verified_norm_set.add(customer_phone_norm)

        cleaned_for_phone = _INVISIBLE_PHONE_CHARS_RE.sub("", text)
        reply_phones = extract_bd_phones(cleaned_for_phone)
        unverified_raws = [raw for raw, norm in reply_phones if norm not in verified_norm_set]
        if unverified_raws:
            text = cleaned_for_phone
            for bad_raw in dict.fromkeys(unverified_raws):
                text = text.replace(bad_raw, primary_verified_raw)
            modified = True
            flags.append("phone_number_corrected")
            warnings.append(
                f"Replaced hallucinated phone number(s) {unverified_raws} with verified '{primary_verified_raw}'."
            )

    # 3. Cross-check AI-quoted prices against Admin's locked price for THIS customer
    mem_facts = (contact_long_term_memory or {}).get("facts") or {}
    locked_price_str = str(mem_facts.get("admin_quoted_price") or "").strip()
    if locked_price_str:
        locked_nums = _extract_numeric_prices(adaptive_memory.extract_prices(locked_price_str))
        reply_prices = adaptive_memory.extract_prices(text)
        reply_nums = _extract_numeric_prices(reply_prices)
        if locked_nums and reply_nums and not (reply_nums & locked_nums):
            # AI contradicted the Admin's direct quote for this customer -> anchor politely to Admin's quote
            text = (
                f"{text}\n\n"
                f"(নোট: অ্যাডমিনের দেওয়া পূর্বে নির্ধারিত ফি অনুযায়ী আপনার জন্য {locked_price_str} প্রযোজ্য থাকবে।)"
            )
            modified = True
            flags.append("admin_price_enforced")
            warnings.append(f"AI quoted {reply_prices} which conflicted with Admin's locked price '{locked_price_str}'.")

    # 4. Unsafe antibiotic, analgesic, NSAID & pediatric medication dosing guard
    if _ANTIBIOTIC_DOSING_RE.search(text):
        if not any(m in text for m in ("ডাক্তার", "চিকিৎসক", "doctor", "পরামর্শ")):
            text = (
                f"{text}\n\n"
                "বিঃদ্রঃ যেকোনো ওষুধ বা ডোজ শুরু করার আগে অবশ্যই সরাসরি আমাদের চিকিৎসকের পরামর্শ নিন।"
            )
            modified = True
            flags.append("medical_dosing_disclaimer")
            warnings.append("Added doctor consultation disclaimer for medication dosing mention.")

    # 5. Temper absolute medical overpromises (e.g., "100% guarantee", "zero risk")
    if _MEDICAL_OVERPROMISE_RE.search(text):
        if "শারীরিক অবস্থার ওপর" not in text:
            text = (
                f"{text}\n\n"
                "বিঃদ্রঃ প্রতিটি রোগীর শারীরিক অবস্থার ওপর ফলাফল ও আরোগ্য নির্ভর করে; বিস্তারিত সরাসরি চিকিৎসকের পরামর্শে নিশ্চিত করা হয়।"
            )
            modified = True
            flags.append("medical_overpromise_tempered")
            warnings.append("Appended clinical nuance note for absolute medical guarantee wording.")

    guardrail_metrics.record(modified=modified, flags=flags)
    return GuardrailResult(safe_text=text, modified=modified, flags=flags, warnings=warnings)
