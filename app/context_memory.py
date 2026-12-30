"""Per-contact long-term conversation memory, rolling summary, and continuity engine.

Builds an isolated, rich Customer Memory Dossier for each individual contact so
the AI remembers prior messages, extracted customer facts, captured leads/orders,
staff CRM notes/tags, conversation stage, preferred language, and anti-repetition
rules across long multi-turn or multi-day conversations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app import contact_profile

DEFAULT_VERBATIM_WINDOW = 20
MAX_VERBATIM_WINDOW = 30
DEEP_HISTORY_FETCH_LIMIT = 100

_PHONE_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")
_BENGALI_CHAR_RE = re.compile(r"[\u0980-\u09FF]")
_AGE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:বছর|বস|মাস|year|years|yr|yrs|month|months)\b",
    re.IGNORECASE,
)
_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_NAME_PATTERNS = (
    re.compile(r"(?:আমার\s+নাম|নাম)\s*[:\-ঃ]?\s*([^\n,।?!]{2,40})"),
    re.compile(r"(?:my\s+name\s+is|i\s+am|this\s+is|name\s*[:\-])\s*([A-Za-z][A-Za-z .'-]{1,38})", re.IGNORECASE),
)

_ADDRESS_PATTERNS = (
    re.compile(r"(?:ঠিকানা|বাসা|এলাকা|থাকি)\s*[:\-ঃ]?\s*([^\n।?!]{3,70})"),
    re.compile(r"(?:address|location|from)\s*[:\-]?\s*([A-Za-z0-9 ,./-]{3,70})", re.IGNORECASE),
)

_SCHEDULE_PATTERNS = (
    re.compile(
        r"(আগামীকাল|আজকে|পরশু|শুক্রবার|শনিবার|রবিবার|সোমবার|মঙ্গলবার|বুধবার|বৃহস্পতিবার|"
        r"সকাল|দুপুর|বিকাল|সন্ধ্যা|রাত|"
        r"today|tomorrow|friday|saturday|sunday|monday|tuesday|wednesday|thursday|morning|afternoon|evening)",
        re.IGNORECASE,
    ),
)

_BOOKING_KEYWORDS = (
    "বুক", "বুকিং", "অর্ডার", "সিরিয়াল", "সিরিয়াল", "অ্যাপয়েন্টমেন্ট", "অ্যাপয়েন্টমেন্ট",
    "কনফার্ম", "আসবো", "আসব", "করাবো", "করাব", "নিবো", "নিব",
    "book", "booking", "order", "appointment", "serial", "confirm", "schedule",
)

_SUPPORT_KEYWORDS = (
    "সমস্যা", "ব্যাথা", "ব্যথা", "রক্ত", "ফুলে", "ওষুধ", "ঔষধ", "রিফান্ড", "অভিযোগ",
    "problem", "pain", "swelling", "medicine", "refund", "issue", "help", "follow up", "followup",
)

_GREETING_MARKERS = (
    "আসসালামু", "ওয়ালাইকুম", "ওয়ালাইকুম", "সালাম",
    "assalamu", "walaikum", "salam", "hello", "hi ", "welcome", "স্বাগতম",
)

_BANGLISH_TOKENS = {
    "vai", "bhai", "koto", "kothay", "lagbe", "korbo", "ache", "ase", "taka",
    "apni", "ami", "amar", "nam", "kemon", "asen", "hobe", "korate", "chai",
    "kobe", "dam", "cheler", "boyos", "thikana", "ashbo", "korte", "dibo",
}


@dataclass
class ContactMemoryContext:
    memory_block: str
    recent_history: list[dict[str, Any]]
    older_summary_lines: list[str] = field(default_factory=list)
    extracted_facts: dict[str, str] = field(default_factory=dict)
    stage: str = "active_inquiry"
    already_greeted_recently: bool = False
    preferred_language: str = "bengali"
    is_returning_customer: bool = False


def _parse_iso_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def detect_preferred_language(messages: list[dict[str, Any]], current_user_message: str) -> str:
    """Detect whether the customer writes primarily in Bengali script, Banglish, or English."""
    samples: list[str] = []
    for msg in messages[-6:]:
        if msg.get("direction") == "inbound":
            txt = str(msg.get("content") or "").strip()
            if txt:
                samples.append(txt)
    if current_user_message.strip():
        samples.append(current_user_message.strip())

    combined = " ".join(samples)
    if not combined:
        return "bengali"

    bengali_chars = len(_BENGALI_CHAR_RE.findall(combined))
    latin_chars = len(re.findall(r"[A-Za-z]", combined))

    if bengali_chars >= 4:
        return "bengali"

    tokens = set(re.findall(r"[a-z]+", combined.lower()))
    if tokens & _BANGLISH_TOKENS:
        return "banglish"

    if latin_chars > bengali_chars:
        return "english"
    return "bengali"


def _extract_facts_from_history(
    contact: dict[str, Any],
    all_messages: list[dict[str, Any]],
    current_user_message: str,
    leads: list[dict[str, Any]],
) -> dict[str, str]:
    """Extract persistent structured customer facts strictly from this contact's records."""
    facts: dict[str, str] = {}

    platform = str(contact.get("platform") or "")
    external_id = str(contact.get("external_id") or "")
    display_name = str(contact.get("display_name") or "").strip()

    if display_name and not contact_profile.is_placeholder_name(display_name, external_id=external_id, platform=platform):
        facts["customer_name"] = display_name

    if platform == "whatsapp" and external_id:
        facts["phone"] = contact_profile.format_phone_display(external_id)

    # Pull structured facts from leads captured for this contact
    contact_id = contact.get("id")
    matched_leads = [
        ld for ld in (leads or [])
        if contact_id is not None and ld.get("contact_id") == contact_id
    ]
    if matched_leads:
        latest = matched_leads[0]
        if latest.get("customer_name") and not contact_profile.is_placeholder_name(
            str(latest["customer_name"]), external_id=external_id, platform=platform
        ):
            facts["customer_name"] = str(latest["customer_name"]).strip()[:80]
        if latest.get("phone"):
            facts["phone"] = str(latest["phone"]).strip()[:32]
        if latest.get("address"):
            facts["address"] = str(latest["address"]).strip()[:120]
        if latest.get("product"):
            facts["service_or_product"] = str(latest["product"]).strip()[:120]
        if latest.get("status"):
            facts["lead_status"] = f"{latest.get('lead_type', 'lead')} ({latest['status']})"

    # Scan inbound messages (oldest to newest so latest correction wins)
    inbound_texts = [
        str(m.get("content") or "").strip()
        for m in all_messages
        if m.get("direction") == "inbound" and str(m.get("content") or "").strip()
    ]
    if current_user_message.strip():
        inbound_texts.append(current_user_message.strip())

    for raw_text in inbound_texts:
        norm_text = raw_text.translate(_BENGALI_DIGITS)

        phone_match = _PHONE_RE.search(norm_text)
        if phone_match:
            facts["phone"] = contact_profile.format_phone_display(phone_match.group(0))

        age_match = _AGE_RE.search(norm_text)
        if age_match:
            facts["mentioned_age"] = age_match.group(0).strip()

        if "customer_name" not in facts:
            for pat in _NAME_PATTERNS:
                m = pat.search(raw_text)
                if m:
                    candidate = m.group(1).strip(" .,-:")
                    if 2 <= len(candidate) <= 40:
                        facts["customer_name"] = candidate
                        break

        for pat in _ADDRESS_PATTERNS:
            m = pat.search(raw_text)
            if m:
                candidate = m.group(1).strip(" .,-:")
                if 3 <= len(candidate) <= 70:
                    facts["address"] = candidate
                    break

        for pat in _SCHEDULE_PATTERNS:
            found = pat.findall(raw_text)
            if found:
                unique_days = list(dict.fromkeys(str(x).strip() for x in found))
                facts["preferred_schedule"] = ", ".join(unique_days[:3])

    return facts


def _summarize_older_messages(older_messages: list[dict[str, Any]], max_bullets: int = 6) -> list[str]:
    """Compress earlier messages outside the verbatim window into concise memory bullets."""
    if not older_messages:
        return []

    bullets: list[str] = []
    seen_prefixes: set[str] = set()

    # Walk from oldest to newest, prioritizing substantive customer asks and key AI commitments
    for msg in older_messages:
        content = re.sub(r"\s+", " ", str(msg.get("content") or "").strip())
        if len(content) < 4:
            continue
        direction = msg.get("direction")
        role_label = "Customer" if direction == "inbound" else ("Admin/Human" if msg.get("sender_type") == "human" else "AI")

        # Skip pure one-word filler in older summary
        if content.lower() in {"ok", "okay", "hm", "hmm", "হুম", "আচ্ছা", "ঠিক আছে", "thanks", "ধন্যবাদ"}:
            continue

        snippet = content[:130] + ("..." if len(content) > 130 else "")
        key = f"{role_label}:{snippet[:40].lower()}"
        if key in seen_prefixes:
            continue
        seen_prefixes.add(key)
        bullets.append(f"{role_label}: {snippet}")

    if len(bullets) <= max_bullets:
        return bullets

    # Keep the earliest 2 context anchors + most recent (max_bullets - 2) older turns
    head = bullets[:2]
    tail = bullets[-(max_bullets - 2):]
    return head + tail


def _detect_stage(
    *,
    all_messages: list[dict[str, Any]],
    current_user_message: str,
    facts: dict[str, str],
    is_returning: bool,
) -> str:
    combined_recent = " ".join(
        [str(m.get("content") or "") for m in all_messages[-6:]] + [current_user_message]
    ).lower()

    if facts.get("lead_status") and any(s in facts["lead_status"].lower() for s in ("confirmed", "completed")):
        return "confirmed_or_lead_captured"
    if any(k in combined_recent for k in _SUPPORT_KEYWORDS):
        return "support_or_followup"
    if any(k in combined_recent for k in _BOOKING_KEYWORDS) or facts.get("lead_status"):
        return "booking_or_order_in_progress"
    if is_returning:
        return "returning_customer"
    if len(all_messages) <= 1:
        return "new_greeting"
    return "active_inquiry"


def _was_greeted_recently(recent_messages: list[dict[str, Any]]) -> bool:
    """Return True if the AI/staff already greeted this contact in the last 6 messages."""
    for msg in recent_messages[-6:]:
        if msg.get("direction") == "outbound":
            low = str(msg.get("content") or "").lower()
            if any(marker in low for marker in _GREETING_MARKERS):
                return True
    return False


def _is_returning_after_gap(all_messages: list[dict[str, Any]], gap_hours: float = 12.0) -> bool:
    """Return True if the contact has prior history separated by >= gap_hours."""
    if len(all_messages) < 2:
        return False
    prev_ts = _parse_iso_ts(all_messages[-1].get("created_at"))
    first_ts = _parse_iso_ts(all_messages[0].get("created_at"))
    if prev_ts is None:
        return False
    now = datetime.now(timezone.utc)
    if (now - prev_ts).total_seconds() >= gap_hours * 3600:
        return True
    if first_ts is not None and (prev_ts - first_ts).total_seconds() >= gap_hours * 3600:
        return True
    return False


def build_contact_memory_context(
    *,
    contact: dict[str, Any],
    all_messages: list[dict[str, Any]],
    current_user_message: str,
    leads: list[dict[str, Any]] | None = None,
    verbatim_limit: int = DEFAULT_VERBATIM_WINDOW,
    adaptive_section: str = "",
) -> ContactMemoryContext:
    """Build an isolated per-contact memory dossier and select the verbatim recent turn window."""
    safe_limit = max(4, min(MAX_VERBATIM_WINDOW, int(verbatim_limit or DEFAULT_VERBATIM_WINDOW)))
    recent_history = all_messages[-safe_limit:] if all_messages else []
    older_messages = all_messages[:-safe_limit] if len(all_messages) > safe_limit else []

    extracted_facts = _extract_facts_from_history(
        contact=contact,
        all_messages=all_messages,
        current_user_message=current_user_message,
        leads=leads or [],
    )
    older_summary_lines = _summarize_older_messages(older_messages)
    is_returning = _is_returning_after_gap(all_messages)
    already_greeted = _was_greeted_recently(recent_history)
    preferred_language = detect_preferred_language(recent_history, current_user_message)
    stage = _detect_stage(
        all_messages=all_messages,
        current_user_message=current_user_message,
        facts=extracted_facts,
        is_returning=is_returning,
    )

    lines: list[str] = [
        "=== PER-CONTACT CONVERSATION MEMORY (STRICTLY FOR THIS CUSTOMER ONLY) ===",
        f"- Platform: {contact.get('platform', 'unknown')} | Total prior messages in this chat: {len(all_messages)}",
        f"- Conversation Stage: {stage}" + (" (Returning customer from earlier session)" if is_returning else ""),
    ]

    if extracted_facts:
        lines.append("- Known Customer Facts:")
        label_map = {
            "customer_name": "Name",
            "phone": "Phone",
            "address": "Address/Area",
            "mentioned_age": "Mentioned Age",
            "service_or_product": "Service/Product Interest",
            "preferred_schedule": "Preferred Day/Time",
            "lead_status": "CRM Lead/Order Status",
        }
        for key, label in label_map.items():
            if extracted_facts.get(key):
                lines.append(f"  * {label}: {extracted_facts[key]}")

    tags = str(contact.get("tags") or "").strip()
    notes = str(contact.get("notes") or "").strip()
    if tags or notes:
        lines.append("- Internal Staff CRM Guidance (use silently, never quote raw internal tags/notes):")
        if tags:
            lines.append(f"  * Tags: {tags}")
        if notes:
            lines.append(f"  * Staff Note: {notes[:300]}")

    if older_summary_lines:
        lines.append("- Earlier Conversation Summary (before the recent verbatim turns):")
        for bullet in older_summary_lines:
            lines.append(f"  * {bullet}")

    # Continuity & anti-repetition rules
    rules: list[str] = [
        "Remember and stay consistent with everything this customer already told you in this chat.",
    ]
    if already_greeted:
        rules.append(
            "You already greeted this customer recently—do NOT repeat a full opening greeting/Salam unless they sent a fresh Salam."
        )
    if extracted_facts:
        known_keys = ", ".join(extracted_facts.keys())
        rules.append(
            f"Do NOT re-ask for details already known ({known_keys}); acknowledge or build on them directly."
        )
    if preferred_language == "bengali":
        rules.append("Customer is writing in Bengali—reply naturally in clear Bengali.")
    elif preferred_language == "banglish":
        rules.append("Customer is writing in Banglish/Romanized Bengali—reply clearly in natural Bengali or matching polite tone.")
    else:
        rules.append("Customer is writing in English—reply clearly in polite English.")

    lines.append("- Continuity Rules:")
    for rule in rules:
        lines.append(f"  * {rule}")

    memory_text = "\n".join(lines)
    if (adaptive_section or "").strip():
        memory_text = f"{memory_text}\n\n{adaptive_section.strip()}"

    return ContactMemoryContext(
        memory_block=memory_text,
        recent_history=recent_history,
        older_summary_lines=older_summary_lines,
        extracted_facts=extracted_facts,
        stage=stage,
        already_greeted_recently=already_greeted,
        preferred_language=preferred_language,
        is_returning_customer=is_returning,
    )
