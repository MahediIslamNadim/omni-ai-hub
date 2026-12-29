"""Async Telegram Bot API client for instant handoff, medical escalation, and order/appointment alerts."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

logger = logging.getLogger("omni_ai_hub.telegram_client")

TELEGRAM_API_BASE = "https://api.telegram.org"
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BASE_DELAY = 0.4
MAX_RETRY_DELAY_SECONDS = 10.0


def _sanitize_error(err: str, bot_token: str) -> str:
    """Ensure the Telegram bot token never leaks into logs or error responses."""
    if bot_token and bot_token in err:
        return err.replace(bot_token, "***")
    return err


def _compute_retry_delay(attempt: int, base_delay: float, retry_after_header: str | None = None) -> float:
    if retry_after_header:
        try:
            parsed = float(retry_after_header.strip())
            if parsed >= 0:
                return min(parsed, MAX_RETRY_DELAY_SECONDS)
        except ValueError:
            pass
    if base_delay <= 0:
        return 0.0
    return min(base_delay * (2 ** attempt), MAX_RETRY_DELAY_SECONDS)


def format_handoff_alert(
    *,
    business_name: str,
    platform: str,
    customer_name: str,
    external_id: str,
    reason: str,
    message_text: str,
    category: str = "",
) -> str:
    header = "🩺🚨 [URGENT MEDICAL HANDOFF]" if category == "medical_urgent" else "🚨 [HUMAN HANDOFF]"
    return (
        f"{header} {business_name or 'OmniAI Hub'}\n"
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
    if lead_type == "appointment":
        header = "🩺 [NEW APPOINTMENT]"
    elif lead_type == "order":
        header = "🛒 [NEW ORDER]"
    else:
        header = "📋 [NEW LEAD]"
    item_label = "Service / Details" if lead_type == "appointment" else "Product"
    return (
        f"{header} {business_name or 'OmniAI Hub'}\n"
        f"Channel: {platform.upper()}\n"
        f"Customer: {customer_name or '-'}\n"
        f"Phone: {phone or '-'}\n"
        f"{item_label}: {product or '-'}\n"
        f"Address: {address or '-'}\n"
        f"Note: {(notes or '').strip()[:250]}"
    )


async def send_telegram_alert(
    *,
    bot_token: str,
    chat_id: str,
    text: str,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> dict[str, Any]:
    """Send a plain-text alert message via Telegram Bot API with transient retry resilience."""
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
    attempts = max(0, int(max_retries)) + 1

    try:
        for attempt in range(attempts):
            try:
                resp = await client.post(url, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt + 1 >= attempts:
                    raise RuntimeError(_sanitize_error(f"Telegram request failed: {exc}", token)) from exc
                delay = _compute_retry_delay(attempt, base_delay)
                logger.warning("Telegram transport error (attempt %d/%d); retrying in %.2fs", attempt + 1, attempts, delay)
                if delay > 0:
                    await asyncio.sleep(delay)
                continue

            if resp.status_code in RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                delay = _compute_retry_delay(attempt, base_delay, resp.headers.get("retry-after"))
                logger.warning("Telegram HTTP %d (attempt %d/%d); retrying in %.2fs", resp.status_code, attempt + 1, attempts, delay)
                if delay > 0:
                    await asyncio.sleep(delay)
                continue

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

        raise RuntimeError("Telegram request failed after retries.")
    except Exception as exc:
        if isinstance(exc, (RuntimeError, ValueError)):
            raise
        raise RuntimeError(_sanitize_error(f"Telegram request failed: {exc}", token)) from exc
    finally:
        if owns_client:
            await client.aclose()
