"""Meta Graph API client for WhatsApp Cloud API, Messenger Send API, and Media Downloads.

Includes automatic exponential backoff retries for transient 429/5xx/network errors
and SSRF host allowlist validation for Meta media downloads.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from urllib.parse import urlparse

import httpx

from app.config import META_GRAPH_VERSION

logger = logging.getLogger("omni_ai_hub.meta_client")

DEFAULT_MAX_MEDIA_BYTES = 10 * 1024 * 1024  # 10 MB
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BASE_DELAY = 0.4
MAX_RETRY_DELAY_SECONDS = 10.0

ALLOWED_MEDIA_HOST_SUFFIXES: tuple[str, ...] = (
    "fbcdn.net",
    "fbsbx.com",
    "facebook.com",
    "whatsapp.net",
    "cdninstagram.com",
    "meta.com",
)


def _chunk_text(text: str, max_len: int) -> list[str]:
    """Split long replies cleanly on line/word boundaries within platform limits."""
    text = text.strip()
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break
        split_at = text.rfind("\n", 0, max_len)
        if split_at < max_len // 2:
            split_at = text.rfind(" ", 0, max_len)
        if split_at < max_len // 2:
            split_at = max_len
        chunks.append(text[:split_at].strip())
        text = text[split_at:].strip()
    return [c for c in chunks if c]


def _clean_mime(content_type: str | None, fallback: str) -> str:
    if not content_type:
        return fallback
    return content_type.split(";")[0].strip().lower() or fallback


def validate_media_url(url: str) -> str:
    """Validate that a Meta media download URL is HTTPS and points to an official Meta CDN host."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Media attachment URL must be HTTPS with a valid hostname.")

    host = parsed.hostname.lower().rstrip(".")
    # Block localhost / internal suffixes and any raw IP literals (loopback, private, link-local, metadata)
    if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Blocked untrusted internal media host: {host}")
    try:
        ipaddress.ip_address(host)
        raise ValueError(f"Blocked raw IP media host: {host}")
    except ValueError as exc:
        if "Blocked raw IP" in str(exc):
            raise

    if not any(host == suffix or host.endswith(f".{suffix}") for suffix in ALLOWED_MEDIA_HOST_SUFFIXES):
        raise ValueError(f"Blocked non-Meta media host: {host}")

    return cleaned


def _compute_retry_delay(attempt: int, base_delay: float, retry_after_header: str | None = None) -> float:
    """Compute bounded retry delay, honoring numeric Retry-After when provided."""
    if retry_after_header:
        try:
            parsed_delay = float(retry_after_header.strip())
            if parsed_delay >= 0:
                return min(parsed_delay, MAX_RETRY_DELAY_SECONDS)
        except ValueError:
            pass
    if base_delay <= 0:
        return 0.0
    return min(base_delay * (2 ** attempt), MAX_RETRY_DELAY_SECONDS)


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    **kwargs,
) -> httpx.Response:
    """Execute an HTTP request with bounded exponential backoff on 429/5xx and transport errors."""
    attempts = max(0, int(max_retries)) + 1
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            resp = await client.request(method, url, **kwargs)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt + 1 >= attempts:
                raise
            delay = _compute_retry_delay(attempt, base_delay)
            logger.warning(
                "Meta API transport error on %s %s (attempt %d/%d): %s; retrying in %.2fs",
                method,
                url,
                attempt + 1,
                attempts,
                exc,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)
            continue

        if resp.status_code in RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
            delay = _compute_retry_delay(attempt, base_delay, resp.headers.get("retry-after"))
            logger.warning(
                "Meta API HTTP %d on %s %s (attempt %d/%d); retrying in %.2fs",
                resp.status_code,
                method,
                url,
                attempt + 1,
                attempts,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)
            continue

        return resp

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Meta API request failed without a response.")


async def send_whatsapp_text(
    *,
    phone_number_id: str,
    access_token: str,
    recipient_phone: str,
    text: str,
    reply_to_msg_id: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    provider: str = "cloud_api",
    qr_bridge_url: str = "",
    qr_bridge_secret: str = "",
) -> list[str]:
    """Send text message(s) via Meta WhatsApp Cloud API or local Baileys QR Bridge."""
    if (provider or "").strip().lower() == "qr_bridge":
        from app import whatsapp_qr_bridge

        sent_ids: list[str] = []
        for chunk in _chunk_text(text, 4000):
            ok, detail = await whatsapp_qr_bridge.send_via_qr_bridge(
                bridge_url=qr_bridge_url,
                bridge_secret=qr_bridge_secret,
                recipient_id=recipient_phone,
                text=chunk,
            )
            if not ok:
                raise RuntimeError(f"WhatsApp QR Bridge send failed: {detail}")
            sent_ids.append(detail)
        return sent_ids

    if not phone_number_id or not access_token:
        raise ValueError("WhatsApp Phone Number ID or Access Token is not configured.")

    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    sent_ids: list[str] = []
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)

    try:
        for idx, chunk in enumerate(_chunk_text(text, 4000)):
            payload: dict = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient_phone,
                "type": "text",
                "text": {"preview_url": False, "body": chunk},
            }
            if reply_to_msg_id and idx == 0:
                payload["context"] = {"message_id": reply_to_msg_id}
            resp = await _request_with_retry(
                client,
                "POST",
                url,
                max_retries=max_retries,
                base_delay=base_delay,
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"WhatsApp API {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            msg_id = ((data.get("messages") or [{}])[0]).get("id")
            if msg_id:
                sent_ids.append(msg_id)
        return sent_ids
    finally:
        if owns_client:
            await client.aclose()


async def mark_whatsapp_read(
    *,
    phone_number_id: str,
    access_token: str,
    message_id: str,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Best-effort read receipt for incoming WhatsApp messages."""
    if not phone_number_id or not access_token or not message_id:
        return
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        await client.post(
            url,
            headers=headers,
            json={
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": message_id,
            },
        )
    except Exception:
        pass
    finally:
        if owns_client:
            await client.aclose()


async def download_whatsapp_media(
    *,
    media_id: str,
    access_token: str,
    fallback_mime: str = "application/octet-stream",
    max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> tuple[bytes, str]:
    """Two-step Meta Media API download for WhatsApp images and voice notes."""
    if not media_id or not access_token:
        raise ValueError("WhatsApp Media ID or Access Token is missing.")

    meta_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{media_id}"
    headers = {"Authorization": f"Bearer {access_token}"}
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=25.0, follow_redirects=True)

    try:
        meta_resp = await _request_with_retry(
            client,
            "GET",
            meta_url,
            max_retries=max_retries,
            base_delay=base_delay,
            headers=headers,
        )
        if meta_resp.status_code >= 400:
            raise RuntimeError(f"WhatsApp Media lookup {meta_resp.status_code}: {meta_resp.text[:200]}")
        meta_data = meta_resp.json()
        download_url = validate_media_url(meta_data.get("url") or "")
        declared_size = int(meta_data.get("file_size") or 0)
        if declared_size and declared_size > max_bytes:
            raise ValueError(f"Media file exceeds {max_bytes // (1024 * 1024)} MB limit.")

        bin_resp = await _request_with_retry(
            client,
            "GET",
            download_url,
            max_retries=max_retries,
            base_delay=base_delay,
            headers=headers,
        )
        if bin_resp.status_code >= 400:
            raise RuntimeError(f"WhatsApp Media download {bin_resp.status_code}")
        validate_media_url(str(bin_resp.url))
        data = bin_resp.content
        if len(data) > max_bytes:
            raise ValueError(f"Downloaded media exceeds {max_bytes // (1024 * 1024)} MB limit.")
        mime_type = _clean_mime(
            meta_data.get("mime_type") or bin_resp.headers.get("content-type"),
            fallback_mime,
        )
        return data, mime_type
    finally:
        if owns_client:
            await client.aclose()


async def download_messenger_media(
    *,
    media_url: str,
    fallback_mime: str = "application/octet-stream",
    max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> tuple[bytes, str]:
    """Download an image or voice-note attachment from a validated Facebook Messenger HTTPS CDN URL."""
    cleaned_url = validate_media_url(media_url)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=25.0, follow_redirects=True)

    try:
        resp = await _request_with_retry(
            client,
            "GET",
            cleaned_url,
            max_retries=max_retries,
            base_delay=base_delay,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Messenger Media download {resp.status_code}")
        validate_media_url(str(resp.url))
        data = resp.content
        if len(data) > max_bytes:
            raise ValueError(f"Downloaded media exceeds {max_bytes // (1024 * 1024)} MB limit.")
        mime_type = _clean_mime(resp.headers.get("content-type"), fallback_mime)
        return data, mime_type
    finally:
        if owns_client:
            await client.aclose()


async def send_messenger_text(
    *,
    page_access_token: str,
    recipient_psid: str,
    text: str,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> list[str]:
    """Send text message(s) via Meta Facebook Messenger Send API (2000-char limit)."""
    if not page_access_token:
        raise ValueError("Facebook Page Access Token is not configured.")

    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/me/messages"
    params = {"access_token": page_access_token}
    sent_ids: list[str] = []
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)

    try:
        for chunk in _chunk_text(text, 1900):
            payload = {
                "recipient": {"id": recipient_psid},
                "messaging_type": "RESPONSE",
                "message": {"text": chunk},
            }
            resp = await _request_with_retry(
                client,
                "POST",
                url,
                max_retries=max_retries,
                base_delay=base_delay,
                params=params,
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Messenger API {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            if data.get("message_id"):
                sent_ids.append(data["message_id"])
        return sent_ids
    finally:
        if owns_client:
            await client.aclose()


async def send_messenger_typing(
    *,
    page_access_token: str,
    recipient_psid: str,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Best-effort typing indicator on Facebook Messenger."""
    if not page_access_token or not recipient_psid:
        return
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/me/messages"
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0)
    try:
        await client.post(
            url,
            params={"access_token": page_access_token},
            json={"recipient": {"id": recipient_psid}, "sender_action": "typing_on"},
        )
    except Exception:
        pass
    finally:
        if owns_client:
            await client.aclose()


async def reply_to_facebook_comment(
    *,
    comment_id: str,
    page_access_token: str,
    message: str,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> str:
    """Post a public reply to a Facebook Page post comment via Graph API."""
    if not page_access_token or not comment_id:
        raise ValueError("Facebook Page Access Token and Comment ID are required.")
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{comment_id}/comments"
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        resp = await _request_with_retry(
            client,
            "POST",
            url,
            max_retries=max_retries,
            base_delay=base_delay,
            params={"access_token": page_access_token},
            json={"message": (message or "").strip()[:8000]},
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Facebook Comment Reply API {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        return str(data.get("id") or "")
    finally:
        if owns_client:
            await client.aclose()


async def send_messenger_private_reply(
    *,
    page_id: str,
    comment_id: str,
    page_access_token: str,
    text: str,
    http_client: httpx.AsyncClient | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
) -> str:
    """Send a Private Reply DM in Messenger triggered by a Facebook Page post comment."""
    if not page_access_token or not comment_id:
        raise ValueError("Facebook Page Access Token and Comment ID are required.")
    target_page = (page_id or "me").strip() or "me"
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{target_page}/messages"
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        resp = await _request_with_retry(
            client,
            "POST",
            url,
            max_retries=max_retries,
            base_delay=base_delay,
            params={"access_token": page_access_token},
            json={
                "recipient": {"comment_id": comment_id},
                "message": {"text": (text or "").strip()[:1900]},
            },
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Facebook Private Reply API {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        return str(data.get("message_id") or "")
    finally:
        if owns_client:
            await client.aclose()
