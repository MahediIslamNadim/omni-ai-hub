"""Cross-Lingual Bangla / Banglish / English Knowledge Base Retriever (v2.26.48).

Improves RAG accuracy for Bangladesh WhatsApp & Facebook Messenger customers
without adding any external ML dependencies or latency:
1. Strips invisible zero-width characters and normalizes Unicode Bengali variant
   characters (e.g. 'য়' vs 'য়', 'ড়' vs 'ড়', 'ঢ়' vs 'ঢ়').
2. Expands query tokens across bidirectional Bengali / Banglish / English intent groups
   (pricing, serial/booking, location, Katkhal/Kishoreganj clinic, opening hours,
   contact, medical safety/post-op care, delivery).
3. Ranks KB entries with weighted overlap (keyword > title > content) and falls back
   gracefully to top core entries for greetings or media-only messages.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any


_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_TOKEN_SPLIT = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)

# Pre-composed vs decomposed Bengali nukta variants -> canonical form
_BENGALI_NORM_TABLE = str.maketrans(
    {
        "\u09df": "\u09af\u09bc",  # য় -> য + ়
        "\u09dc": "\u09a1\u09bc",  # ড় -> ড + ়
        "\u09dd": "\u09a2\u09bc",  # ঢ় -> ঢ + ়
    }
)

# Bidirectional concept groups: Bengali + Banglish + English
_INTENT_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset(
        {
            "price",
            "cost",
            "fee",
            "fees",
            "charge",
            "rate",
            "package",
            "discount",
            "dam",
            "daam",
            "khoroch",
            "khoroc",
            "tk",
            "taka",
            "bdt",
            "দাম",
            "খরচ",
            "ফি",
            "চার্জ",
            "টাকা",
            "প্যাকেজ",
            "রেট",
            "ডিসকাউন্ট",
            "কত",
        }
    ),
    frozenset(
        {
            "appointment",
            "booking",
            "book",
            "serial",
            "schedule",
            "slot",
            "date",
            "sirial",
            "boking",
            "tarikh",
            "সিরিয়াল",
            "সিরিয়াল",
            "বুকিং",
            "অ্যাপয়েন্টমেন্ট",
            "অ্যাপয়েন্টমেন্ট",
            "তারিখ",
            "স্লট",
        }
    ),
    frozenset(
        {
            "location",
            "address",
            "map",
            "direction",
            "branch",
            "where",
            "thikana",
            "kothay",
            "kothai",
            "jayga",
            "elaka",
            "katkhal",
            "mithamain",
            "kishoreganj",
            "clinic",
            "center",
            "ঠিকানা",
            "কোথায়",
            "কোথায়",
            "লোকেশন",
            "ম্যাপ",
            "শাখা",
            "জায়গা",
            "জায়গা",
            "কাটখাল",
            "মিঠামইন",
            "কিশোরগঞ্জ",
            "ক্লিনিক",
            "সেন্টার",
        }
    ),
    frozenset(
        {
            "time",
            "hours",
            "open",
            "close",
            "closed",
            "timing",
            "when",
            "somoy",
            "shomoy",
            "khola",
            "bondho",
            "kokhon",
            "সময়",
            "সময়",
            "খোলা",
            "বন্ধ",
            "কখন",
            "রাত",
            "সকাল",
            "বিকেল",
        }
    ),
    frozenset(
        {
            "phone",
            "mobile",
            "number",
            "contact",
            "call",
            "whatsapp",
            "hotline",
            "nambar",
            "nombor",
            "jogajog",
            "ফোন",
            "মোবাইল",
            "নম্বর",
            "নাম্বার",
            "যোগাযোগ",
            "কল",
            "হোয়াটসঅ্যাপ",
            "হোয়াটসঅ্যাপ",
        }
    ),
    frozenset(
        {
            "circumcision",
            "device",
            "cosmetic",
            "laser",
            "stapler",
            "stitch",
            "ring",
            "musolmani",
            "musulmani",
            "khotna",
            "khutna",
            "sunnote",
            "selai",
            "মুসলমানি",
            "খতনা",
            "সুন্নতে",
            "ডিভাইস",
            "কসমেটিক",
            "সেলাইবিহীন",
            "সেলাই",
            "রিং",
            "লেজার",
        }
    ),
    frozenset(
        {
            "pain",
            "bleeding",
            "blood",
            "fever",
            "medicine",
            "doctor",
            "care",
            "healing",
            "recovery",
            "bandage",
            "dressing",
            "betha",
            "rokto",
            "jor",
            "osudh",
            "oushodh",
            "daktar",
            "prosrab",
            "fule",
            "ব্যথা",
            "ব্যাথা",
            "রক্তপাত",
            "রক্ত",
            "জ্বর",
            "ওষুধ",
            "ডাক্তার",
            "চিকিৎসক",
            "সুস্থ",
            "ব্যান্ডেজ",
            "ড্রেসিং",
            "প্রস্রাব",
            "ফুলে",
        }
    ),
    frozenset(
        {
            "age",
            "baby",
            "child",
            "kid",
            "son",
            "boy",
            "boyos",
            "boyosh",
            "baccha",
            "bacha",
            "shishu",
            "বয়স",
            "বয়স",
            "বাচ্চা",
            "শিশু",
            "ছেলে",
            "মাস",
            "বছর",
        }
    ),
    frozenset(
        {
            "order",
            "delivery",
            "courier",
            "shipping",
            "cash",
            "cod",
            "stock",
            "product",
            "অর্ডার",
            "ডেলিভারি",
            "কুরিয়ার",
            "কুরিয়ার",
            "পণ্য",
            "স্টক",
        }
    ),
    frozenset(
        {
            "refund",
            "cancel",
            "complaint",
            "issue",
            "problem",
            "return",
            "somossa",
            "রিফান্ড",
            "বাতিল",
            "ফেরত",
            "অভিযোগ",
            "সমস্যা",
        }
    ),
)

# Normalize all synonym group tokens once at module import
def _normalize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = _INVISIBLE_CHARS_RE.sub("", text)
    norm = unicodedata.normalize("NFC", cleaned).translate(_BENGALI_NORM_TABLE)
    return norm.lower()


_NORMALIZED_GROUPS: tuple[frozenset[str], ...] = tuple(
    frozenset(_normalize_text(tok) for tok in grp) for grp in _INTENT_SYNONYM_GROUPS
)

_TOKEN_TO_GROUPS: dict[str, list[frozenset[str]]] = {}
for _grp in _NORMALIZED_GROUPS:
    for _tok in _grp:
        _TOKEN_TO_GROUPS.setdefault(_tok, []).append(_grp)


def tokenize(text: str) -> set[str]:
    """Tokenize and Unicode-normalize Bengali/Banglish/English text."""
    norm = _normalize_text(text)
    return {tok for tok in _TOKEN_SPLIT.split(norm) if len(tok) >= 2}


def expand_query_tokens(query_tokens: set[str]) -> tuple[set[str], set[str]]:
    """Return (direct_tokens, synonym_only_tokens) for cross-lingual matching."""
    expanded: set[str] = set()
    for tok in query_tokens:
        for grp in _TOKEN_TO_GROUPS.get(tok, ()):
            expanded.update(grp)
    synonym_only = expanded - query_tokens
    return query_tokens, synonym_only


def score_kb_entries(
    user_message: str,
    kb_entries: list[dict[str, Any]],
) -> list[tuple[float, dict[str, Any]]]:
    """Score every KB entry using direct lexical + cross-lingual synonym overlap."""
    if not kb_entries:
        return []

    raw_tokens = tokenize(user_message)
    direct_tokens, syn_tokens = expand_query_tokens(raw_tokens)

    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in kb_entries:
        title_tokens = tokenize(str(entry.get("title") or ""))
        kw_tokens = tokenize(str(entry.get("keywords") or ""))
        body_tokens = tokenize(str(entry.get("content") or ""))

        direct_score = (
            3.0 * len(direct_tokens & kw_tokens)
            + 2.0 * len(direct_tokens & title_tokens)
            + 1.0 * len(direct_tokens & body_tokens)
        )
        # Synonyms match at most once per field-hit group so exact lexical matches always rank higher
        kw_syn = 1.8 if (syn_tokens & kw_tokens) else 0.0
        title_syn = 1.2 if (syn_tokens & title_tokens) else 0.0
        body_syn = 0.6 if (syn_tokens & body_tokens) else 0.0
        syn_score = kw_syn + title_syn + body_syn
        total = round(direct_score + syn_score, 3)
        scored.append((total, entry))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def retrieve_relevant_kb(
    user_message: str,
    kb_entries: list[dict[str, Any]],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Rank enabled KB entries by Bengali/Banglish/English direct + cross-lingual overlap."""
    if not kb_entries:
        return []
    scored = score_kb_entries(user_message, kb_entries)
    relevant = [entry for score, entry in scored if score > 0][:top_k]
    if relevant:
        return relevant
    # Generic greeting or media-only message: include up to 3 core KB entries as context
    return [entry for _, entry in scored[: min(3, len(scored))]]
