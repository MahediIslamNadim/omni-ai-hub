"""Real contact identity resolution for Facebook Messenger and WhatsApp.

Resolves real Facebook account names via Meta Graph API (with graceful fallback
and negative-lookup TTL caching), formats WhatsApp numbers cleanly when a user
has no display name, and prevents placeholders from overwriting known real names.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

logger = logging.getLogger("omni_ai_hub.contact_profile")

DEFAULT_GRAPH_VERSION = "v22.0"
DEFAULT_FAIL_TTL_SECONDS = 900.0  # 15 minutes before retrying a failed FB profile lookup

# In-memory negative cache: psid -> unix timestamp when lookup last failed
_FB_PROFILE_FAIL_CACHE: dict[str, float] = {}

_PLACEHOLDER_PATTERNS = (
    re.compile(r"^fb\s*user\b", re.IGNORECASE),
    re.compile(r"^facebook\s*user\b", re.IGNORECASE),
    re.compile(r"^messenger\s*user\b", re.IGNORECASE),
    re.compile(r"^whatsapp\s*user\b", re.IGNORECASE),
    re.compile(r"^unknown(?:\s+user)?$", re.IGNORECASE),
    re.compile(r"^customer(?:\s+\d+)?$", re.IGNORECASE),
    re.compile(r"^user[\s_-]*\d*$", re.IGNORECASE),
)

_HAS_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)


def clear_profile_cache() -> None:
    """Clear in-memory Facebook profile negative lookup cache (useful for tests)."""
    _FB_PROFILE_FAIL_CACHE.clear()


def _strip_jid(raw_id: str) -> str:
    val = (raw_id or "").strip()
    if "@" in val:
        val = val.split("@", 1)[0]
    if ":" in val:
        val = val.split(":", 1)[0]
    return val.strip()


def format_phone_display(raw_id: str) -> str:
    """Format a WhatsApp phone ID / JID into a clean human-readable phone number."""
    cleaned = _strip_jid(raw_id)
    if not cleaned:
        return "WhatsApp User"

    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return cleaned[:40]

    # Bangladesh mobile with country code: 8801XXXXXXXXX (13 digits)
    if len(digits) == 13 and digits.startswith("8801"):
        return f"+880 {digits[3:7]}-{digits[7:]}"

    # Bangladesh local mobile: 01XXXXXXXXX (11 digits)
    if len(digits) == 11 and digits.startswith("01"):
        return f"+880 {digits[1:5]}-{digits[5:]}"

    # Standard international E.164 range (8-15 digits)
    if 8 <= len(digits) <= 15:
        return f"+{digits}"

    return digits[:40]


def is_placeholder_name(name: str, external_id: str = "", platform: str = "") -> bool:
    """Return True if the name is empty, a synthetic placeholder, raw JID, or raw phone digits."""
    val = (name or "").strip()
    if not val:
        return True

    if "@" in val and any(s in val.lower() for s in ("@s.whatsapp.net", "@lid", "@c.us", "@g.us")):
        return True

    for pat in _PLACEHOLDER_PATTERNS:
        if pat.match(val):
            return True

    ext_clean = _strip_jid(external_id)
    val_digits = re.sub(r"\D", "", val)
    ext_digits = re.sub(r"\D", "", ext_clean)

    # Purely numeric / phone-formatted string (no real letters)
    if not _HAS_LETTER_RE.search(val):
        return True

    if ext_clean and val.lower() == ext_clean.lower():
        return True

    if platform == "messenger" and ext_digits and val_digits == ext_digits:
        return True

    return False


def resolve_whatsapp_display_name(raw_name: str, sender_id: str) -> str:
    """Return real WhatsApp display name if valid, otherwise clean formatted phone number."""
    cleaned = re.sub(r"\s+", " ", (raw_name or "").strip())
    if cleaned and not is_placeholder_name(cleaned, external_id=sender_id, platform="whatsapp"):
        return cleaned[:120]
    return format_phone_display(sender_id)


def choose_best_display_name(
    platform: str,
    external_id: str,
    incoming_name: str,
    existing_name: str = "",
) -> str:
    """Pick the best display name without letting a placeholder overwrite an existing real name."""
    existing = re.sub(r"\s+", " ", (existing_name or "").strip())
    incoming = re.sub(r"\s+", " ", (incoming_name or "").strip())

    if platform == "whatsapp":
        normalized_incoming = resolve_whatsapp_display_name(incoming, external_id)
        existing_is_real = bool(existing) and not is_placeholder_name(existing, external_id=external_id, platform="whatsapp")
        incoming_is_real = not is_placeholder_name(normalized_incoming, external_id=external_id, platform="whatsapp")

        if incoming_is_real:
            return normalized_incoming
        if existing_is_real:
            return existing
        return normalized_incoming

    # Messenger (or other platforms)
    existing_is_real = bool(existing) and not is_placeholder_name(existing, external_id=external_id, platform=platform)
    incoming_is_real = bool(incoming) and not is_placeholder_name(incoming, external_id=external_id, platform=platform)

    if incoming_is_real:
        return incoming[:120]
    if existing_is_real:
        return existing[:120]
    if incoming:
        return incoming[:120]
    if existing:
        return existing[:120]
    if platform == "messenger" and external_id:
        return f"FB User {external_id[-6:]}"
    return external_id or "Customer"


def get_existing_contact_name(db: Any, platform: str, external_id: str) -> str:
    """Fetch existing display_name from SQLite if contact already exists."""
    try:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT display_name FROM contacts WHERE platform = ? AND external_id = ?",
                (platform, external_id),
            ).fetchone()
            return str(row["display_name"] or "") if row else ""
    except Exception:
        return ""


async def fetch_facebook_user_profile(
    psid: str,
    page_access_token: str,
    *,
    graph_version: str = DEFAULT_GRAPH_VERSION,
    timeout: float = 4.5,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, str] | None:
    """Fetch a Facebook Messenger user's real account name via Meta Graph API.

    Gracefully returns None if token is absent, permission is restricted, or Graph API times out.
    """
    clean_psid = (psid or "").strip()
    token = (page_access_token or "").strip()
    if not clean_psid or not token:
        return None

    url = f"https://graph.facebook.com/{graph_version}/{clean_psid}"
    params = {
        "fields": "first_name,last_name,name,profile_pic",
        "access_token": token,
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout)
    try:
        resp = await client.get(url, params=params)
        if resp.status_code != 200:
            logger.debug("FB profile lookup HTTP %s for PSID %s", resp.status_code, clean_psid[-6:])
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None

        first_name = str(data.get("first_name") or "").strip()
        last_name = str(data.get("last_name") or "").strip()
        full_name = str(data.get("name") or "").strip()
        if not full_name:
            full_name = " ".join(part for part in (first_name, last_name) if part).strip()
        full_name = re.sub(r"\s+", " ", full_name)[:120]

        if not full_name or is_placeholder_name(full_name, external_id=clean_psid, platform="messenger"):
            return None

        return {
            "name": full_name,
            "first_name": first_name[:60],
            "last_name": last_name[:60],
            "profile_pic": str(data.get("profile_pic") or "").strip()[:500],
        }
    except Exception as exc:
        logger.debug("FB profile lookup failed for PSID %s: %s", clean_psid[-6:], exc)
        return None
    finally:
        if owns_client:
            await client.aclose()


async def enrich_contact_identity(
    db: Any,
    contact: dict[str, Any],
    settings: dict[str, str],
    *,
    http_client: httpx.AsyncClient | None = None,
    fail_ttl_seconds: float = DEFAULT_FAIL_TTL_SECONDS,
) -> dict[str, Any]:
    """Upgrade placeholder contact names to real Facebook account names or formatted WhatsApp numbers."""
    if not contact:
        return contact

    platform = str(contact.get("platform") or "")
    external_id = str(contact.get("external_id") or "")
    current_name = str(contact.get("display_name") or "").strip()

    if platform == "whatsapp":
        # Upgrade raw unformatted digits/JIDs to clean formatted phone number while keeping real names
        if is_placeholder_name(current_name, external_id=external_id, platform="whatsapp"):
            formatted = format_phone_display(external_id)
            if formatted and formatted != current_name:
                return db.upsert_contact("whatsapp", external_id, formatted)
        return contact

    if platform == "messenger":
        if not is_placeholder_name(current_name, external_id=external_id, platform="messenger"):
            return contact

        token = (settings.get("messenger_page_token") or "").strip()
        if not token:
            return contact

        now = time.monotonic()
        last_fail = _FB_PROFILE_FAIL_CACHE.get(external_id)
        if last_fail is not None and (now - last_fail) < fail_ttl_seconds:
            return contact

        profile = await fetch_facebook_user_profile(
            external_id,
            token,
            http_client=http_client,
        )
        if profile and profile.get("name"):
            _FB_PROFILE_FAIL_CACHE.pop(external_id, None)
            updated = db.upsert_contact("messenger", external_id, profile["name"])
            try:
                db.add_webhook_log(
                    "messenger",
                    "profile_resolved",
                    200,
                    f"Resolved Facebook account name: {profile['name']} (PSID ...{external_id[-6:]})",
                )
            except Exception:
                pass
            return updated

        _FB_PROFILE_FAIL_CACHE[external_id] = now
        return contact

    return contact
