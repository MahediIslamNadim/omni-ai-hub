"""Async Telegram Bot API client for instant handoff and new order alerts."""

from __future__ import annotations

from typing import Any

import httpx

TELEGRAM_API_BASE = "https://api.telegram.org"


def _sanitize_error(err: str, bot_token: str) -> str:
    """Ensure the Telegram bot token never leaks into logs or error responses."""
    if bot_token and bot_token in err:
        return err.replace(bot_token, "***")
    return err


def format_handoff_alert(
    *,
    business_name: str,
    platform: str,
    customer_name: str,
    external_id: str,
    reason: str,
    message_text: str,
) -> str:
    return (
        f"🚨 [HUMAN HANDOFF] {business_name or 'OmniAI Hub'}\n"
        f"Channel: {platform.upper()}\n"
        f"Customer: {customer_name or external_id} ({external_id})\n"
        f"Trigger: {reason}\n"
        f"Message: {(message_text or '').strip()[:400]}\n"
        f"Status: AI auto-reply has been PAUSED for this customer."
    )


def format_order_alert(
    *,
    business_name: str,
    platform: str,
    lead_type: str,
    customer_name: str,
    phone: str,
    product: str,
    address: str,
    notes: str,
) -> str:
    header = "🛒 [NEW ORDER]" if lead_type == "order" else "📋 [NEW LEAD]"
    return (
        f"{header} {business_name or 'OmniAI Hub'}\n"
        f"Channel: {platform.upper()}\n"
        f"Customer: {customer_name or '-'}\n"
        f"Phone: {phone or '-'}\n"
        f"Product: {product or '-'}\n"
        f"Address: {address or '-'}\n"
        f"Note: {(notes or '').strip()[:250]}"
    )


async def send_telegram_alert(
    *,
    bot_token: str,
    chat_id: str,
    text: str,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Send a plain-text alert message via Telegram Bot API."""
    token = (bot_token or "").strip()
    target_chat = (chat_id or "").strip()
    if not token or not target_chat:
        raise ValueError("Telegram Bot Token and Chat ID are required.")

    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": target_chat,
        "text": (text or "")[:4000],
        "disable_web_page_preview": True,
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(
                _sanitize_error(f"Telegram API error ({resp.status_code}): {resp.text[:250]}", token)
            )
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(
                _sanitize_error(f"Telegram API returned ok=false: {data.get('description', 'unknown')}", token)
            )
        return data
    except Exception as exc:
        if isinstance(exc, (RuntimeError, ValueError)):
            raise
        raise RuntimeError(_sanitize_error(f"Telegram request failed: {exc}", token)) from exc
    finally:
        if owns_client:
            await client.aclose()
