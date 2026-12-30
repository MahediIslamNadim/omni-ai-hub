"""WhatsApp Web QR-Code Bridge (Baileys) client and webhook normalizer for OmniAI Hub.

Enables running AI auto-replies alongside the user's active mobile WhatsApp app
(keeping direct voice/video calls and manual phone replies working on the same number).
"""

from __future__ import annotations

import base64
import hmac
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app import contact_profile

DEFAULT_QR_BRIDGE_URL = "http://127.0.0.1:3010"


_LAST_DISCONNECT_ALERT_TS: float = 0.0
DISCONNECT_ALERT_COOLDOWN_SECONDS = 900.0


@dataclass
class QRInboundEvent:
    contact_id: str
    contact_name: str
    text: str
    message_id: str
    from_me: bool = False
    media_type: str = ""
    media_base64: str = ""
    media_mime: str = ""
    is_status_event: bool = False
    connection_status: str = ""
    disconnect_reason: str = ""


def normalize_wa_jid(raw_id: str) -> str:
    """Extract clean numeric WhatsApp phone ID from a JID (e.g. '8801624025914@s.whatsapp.net')."""
    val = (raw_id or "").strip()
    if "@" in val:
        val = val.split("@", 1)[0]
    if ":" in val:
        val = val.split(":", 1)[0]
    digits = re.sub(r"\D", "", val)
    return digits or val


def verify_bridge_secret(provided: str | None, expected: str | None) -> bool:
    """Constant-time verification of X-Bridge-Secret header between Node bridge and FastAPI."""
    exp = (expected or "").strip()
    if not exp:
        return True
    prov = (provided or "").strip()
    if not prov:
        return False
    return hmac.compare_digest(prov, exp)


def parse_qr_webhook_payload(payload: dict[str, Any]) -> QRInboundEvent | None:
    """Parse an inbound webhook event forwarded by the local Baileys QR bridge."""
    if not isinstance(payload, dict):
        return None
    if payload.get("event") == "connection_status":
        return QRInboundEvent(
            contact_id="",
            contact_name="",
            text="",
            message_id="",
            is_status_event=True,
            connection_status=str(payload.get("status") or "disconnected").strip(),
            disconnect_reason=str(payload.get("reason") or "").strip()[:240],
        )
    raw_from = str(payload.get("from") or payload.get("contact_id") or "").strip()
    # Ignore group chats and status broadcasts
    if "@g.us" in raw_from or "status@broadcast" in raw_from:
        return None

    contact_id = normalize_wa_jid(raw_from)
    if not contact_id:
        return None

    text = str(payload.get("text") or "").strip()
    media_type = str(payload.get("media_type") or "").strip().lower()
    if not text and not media_type:
        return None
    if not text and media_type:
        text = f"[{media_type.upper()} received]"

    raw_name = str(payload.get("push_name") or payload.get("contact_name") or "").strip()
    contact_name = contact_profile.resolve_whatsapp_display_name(raw_name, contact_id)
    message_id = str(payload.get("message_id") or "").strip()[:128]
    from_me = bool(payload.get("from_me", False))

    media_base64 = str(payload.get("media_base64") or "").strip()
    media_mime = str(payload.get("media_mime") or "").strip()[:80]

    return QRInboundEvent(
        contact_id=contact_id,
        contact_name=contact_name,
        text=text[:4000],
        message_id=message_id,
        from_me=from_me,
        media_type=media_type,
        media_base64=media_base64,
        media_mime=media_mime,
    )


def decode_qr_media_bytes(event: QRInboundEvent, max_bytes: int = 8 * 1024 * 1024) -> bytes | None:
    """Safely base64-decode inline image/audio bytes forwarded by the QR bridge."""
    if not event.media_base64:
        return None
    try:
        raw = base64.b64decode(event.media_base64, validate=False)
        if not raw or len(raw) > max_bytes:
            return None
        return raw
    except Exception:
        return None


async def handle_qr_disconnect_alert(
    db: Any,
    settings: dict[str, str],
    *,
    status: str,
    reason: str = "",
    cooldown_seconds: float = DISCONNECT_ALERT_COOLDOWN_SECONDS,
) -> bool:
    """Log WhatsApp QR disconnect and push an instant Telegram alert (with spam cooldown)."""
    global _LAST_DISCONNECT_ALERT_TS
    from app import telegram_client

    db.add_webhook_log(
        "whatsapp",
        "qr_bridge_disconnected",
        503,
        f"WhatsApp QR Bridge status={status} ({reason or 'connection closed'})",
    )

    if settings.get("telegram_alerts_enabled") != "true":
        return False
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return False

    now = time.monotonic()
    if _LAST_DISCONNECT_ALERT_TS and (now - _LAST_DISCONNECT_ALERT_TS) < cooldown_seconds:
        return False

    biz = settings.get("business_name") or "OmniAI Hub"
    alert_text = (
        f"⚠️ WhatsApp QR Bridge Disconnected ({biz})\n"
        f"Status: {status}\n"
        f"Reason: {reason or 'Session closed'}\n"
        "Action: Open /whatsapp-qr on your dashboard to re-scan if needed."
    )
    try:
        await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=alert_text)
        _LAST_DISCONNECT_ALERT_TS = now
        return True
    except Exception:
        return False


def _clean_bridge_url(bridge_url: str) -> str:
    base = (bridge_url or "").strip().rstrip("/")
    return base or DEFAULT_QR_BRIDGE_URL


def _bridge_headers(bridge_secret: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if (bridge_secret or "").strip():
        headers["X-Bridge-Secret"] = bridge_secret.strip()
    return headers


async def get_qr_bridge_status(
    *,
    bridge_url: str,
    bridge_secret: str = "",
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Fetch current connection state and base64 QR PNG from the local Node Baileys bridge."""
    url = f"{_clean_bridge_url(bridge_url)}/status"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, headers=_bridge_headers(bridge_secret))
            if resp.status_code >= 400:
                return {
                    "reachable": False,
                    "connected": False,
                    "status": "error",
                    "error": f"Bridge returned HTTP {resp.status_code}",
                    "qr_data_url": "",
                }
            data = resp.json()
            data["reachable"] = True
            return data
    except Exception as exc:
        return {
            "reachable": False,
            "connected": False,
            "status": "offline",
            "error": f"QR bridge not reachable at {url}: {exc}",
            "qr_data_url": "",
        }


async def send_via_qr_bridge(
    *,
    bridge_url: str,
    bridge_secret: str,
    recipient_id: str,
    text: str,
    timeout: float = 15.0,
) -> tuple[bool, str]:
    """Send a WhatsApp text message through the local Baileys QR bridge."""
    clean_to = normalize_wa_jid(recipient_id)
    if not clean_to:
        return False, "Missing WhatsApp recipient number"
    url = f"{_clean_bridge_url(bridge_url)}/send"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                url,
                headers=_bridge_headers(bridge_secret),
                json={"to": clean_to, "text": text},
            )
            data = resp.json() if resp.content else {}
            if resp.status_code < 400 and data.get("ok") is True:
                return True, str(data.get("message_id") or "sent_via_qr_bridge")
            return False, str(data.get("error") or f"Bridge HTTP {resp.status_code}")
    except Exception as exc:
        return False, f"QR bridge send failed: {exc}"


async def logout_qr_bridge(
    *,
    bridge_url: str,
    bridge_secret: str = "",
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Disconnect the currently linked WhatsApp phone and reset auth state."""
    url = f"{_clean_bridge_url(bridge_url)}/logout"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=_bridge_headers(bridge_secret))
            data = resp.json() if resp.content else {}
            if resp.status_code < 400 and data.get("ok") is True:
                return True, "WhatsApp phone disconnected"
            return False, str(data.get("error") or f"Bridge HTTP {resp.status_code}")
    except Exception as exc:
        return False, str(exc)
