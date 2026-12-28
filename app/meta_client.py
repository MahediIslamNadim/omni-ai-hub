"""Meta Graph API client for WhatsApp Cloud API and Facebook Messenger Send API."""

from __future__ import annotations

import httpx

from app.config import META_GRAPH_VERSION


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


async def send_whatsapp_text(
    *,
    phone_number_id: str,
    access_token: str,
    recipient_phone: str,
    text: str,
    reply_to_msg_id: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> list[str]:
    """Send text message(s) via Meta WhatsApp Cloud API."""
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
            resp = await client.post(url, headers=headers, json=payload)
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


async def send_messenger_text(
    *,
    page_access_token: str,
    recipient_psid: str,
    text: str,
    http_client: httpx.AsyncClient | None = None,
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
            resp = await client.post(url, params=params, json=payload)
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
