"""Inbound Meta webhook parser and async AI auto-reply pipeline with debouncing, multimodal media, and lead capture."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app import lead_extractor, llm_client, meta_client
from app.database import Database

if TYPE_CHECKING:
    from app.debouncer import MessageDebouncer

logger = logging.getLogger("omni_ai_hub.processor")


@dataclass
class MediaAttachment:
    kind: str  # "image" | "audio"
    media_id: str = ""
    url: str = ""
    mime_type: str = ""


@dataclass
class InboundMessage:
    platform: str  # "whatsapp" | "messenger"
    sender_id: str
    sender_name: str
    external_msg_id: str
    text: str
    attachments: list[MediaAttachment] = field(default_factory=list)


def _format_stored_content(item: InboundMessage) -> str:
    """Format customer message text + media tags for readable Unified Inbox history."""
    tags: list[str] = []
    for att in item.attachments:
        if att.kind == "image":
            tags.append("[Image]")
        elif att.kind == "audio":
            tags.append("[Voice Note]")
    prefix = " ".join(tags)
    body = item.text.strip()
    if prefix and body:
        return f"{prefix} {body}"
    return prefix or body


def extract_meta_messages(payload: dict[str, Any]) -> list[InboundMessage]:
    """Parse WhatsApp Business Account and Facebook Page Messenger payloads (text, image, voice note)."""
    extracted: list[InboundMessage] = []
    obj_type = payload.get("object", "")

    if obj_type == "whatsapp_business_account":
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                contacts_map: dict[str, str] = {}
                for c in value.get("contacts") or []:
                    wa_id = c.get("wa_id") or ""
                    profile_name = (c.get("profile") or {}).get("name") or ""
                    if wa_id:
                        contacts_map[wa_id] = profile_name

                for msg in value.get("messages") or []:
                    msg_id = msg.get("id") or ""
                    sender_id = msg.get("from") or ""
                    msg_type = msg.get("type") or ""
                    text = ""
                    attachments: list[MediaAttachment] = []

                    if msg_type == "text":
                        text = ((msg.get("text") or {}).get("body") or "").strip()
                    elif msg_type == "button":
                        text = ((msg.get("button") or {}).get("text") or "").strip()
                    elif msg_type == "interactive":
                        interactive = msg.get("interactive") or {}
                        btn_reply = interactive.get("button_reply") or {}
                        list_reply = interactive.get("list_reply") or {}
                        text = (btn_reply.get("title") or list_reply.get("title") or "").strip()
                    elif msg_type == "image":
                        img_obj = msg.get("image") or {}
                        media_id = str(img_obj.get("id") or "").strip()
                        text = (img_obj.get("caption") or "").strip()
                        if media_id:
                            attachments.append(
                                MediaAttachment(
                                    kind="image",
                                    media_id=media_id,
                                    mime_type=str(img_obj.get("mime_type") or "image/jpeg"),
                                )
                            )
                    elif msg_type == "audio":
                        aud_obj = msg.get("audio") or {}
                        media_id = str(aud_obj.get("id") or "").strip()
                        if media_id:
                            attachments.append(
                                MediaAttachment(
                                    kind="audio",
                                    media_id=media_id,
                                    mime_type=str(aud_obj.get("mime_type") or "audio/ogg"),
                                )
                            )

                    if sender_id and (text or attachments):
                        extracted.append(
                            InboundMessage(
                                platform="whatsapp",
                                sender_id=sender_id,
                                sender_name=contacts_map.get(sender_id, sender_id),
                                external_msg_id=msg_id,
                                text=text,
                                attachments=attachments,
                            )
                        )

    elif obj_type == "page":
        for entry in payload.get("entry") or []:
            page_id = str(entry.get("id") or "")
            for event in entry.get("messaging") or []:
                sender_id = str((event.get("sender") or {}).get("id") or "")
                message_obj = event.get("message") or {}
                if message_obj.get("is_echo") or (page_id and sender_id == page_id):
                    continue
                msg_id = message_obj.get("mid") or ""
                text = (message_obj.get("text") or "").strip()
                if not text and event.get("postback"):
                    text = (event["postback"].get("title") or event["postback"].get("payload") or "").strip()

                attachments: list[MediaAttachment] = []
                for att in message_obj.get("attachments") or []:
                    att_type = (att.get("type") or "").lower()
                    att_url = ((att.get("payload") or {}).get("url") or "").strip()
                    if att_type in ("image", "audio") and att_url:
                        default_mime = "image/jpeg" if att_type == "image" else "audio/mp4"
                        attachments.append(
                            MediaAttachment(
                                kind=att_type,
                                url=att_url,
                                mime_type=default_mime,
                            )
                        )

                if sender_id and (text or attachments):
                    extracted.append(
                        InboundMessage(
                            platform="messenger",
                            sender_id=sender_id,
                            sender_name=f"FB User {sender_id[-6:]}",
                            external_msg_id=msg_id,
                            text=text,
                            attachments=attachments,
                        )
                    )

    return extracted


def ingest_inbound_message(db: Database, item: InboundMessage) -> dict[str, Any] | None:
    """Deduplicate and persist an inbound customer message immediately. Returns contact or None if duplicate."""
    if item.external_msg_id and db.message_exists(item.external_msg_id):
        logger.info("Duplicate webhook message skipped: %s", item.external_msg_id)
        return None

    contact = db.upsert_contact(item.platform, item.sender_id, item.sender_name)
    db.record_message(
        contact_id=contact["id"],
        platform=item.platform,
        direction="inbound",
        sender_type="customer",
        external_msg_id=item.external_msg_id or None,
        content=_format_stored_content(item),
        status="received",
    )
    return contact


async def _download_inbound_media(
    db: Database,
    item: InboundMessage,
    settings: dict[str, str],
) -> list[dict[str, Any]]:
    """Download attached images/voice notes from Meta Media API within configured MB limit."""
    if not item.attachments:
        return []

    if settings.get("multimodal_enabled", "true") != "true":
        db.add_webhook_log(
            item.platform,
            "media_skipped",
            200,
            f"Skipped {len(item.attachments)} media attachment(s) because multimodal mode is OFF",
        )
        return []

    try:
        max_mb = max(1, min(20, int(settings.get("multimodal_max_mb") or "10")))
    except ValueError:
        max_mb = 10
    max_bytes = max_mb * 1024 * 1024

    downloaded: list[dict[str, Any]] = []
    for att in item.attachments[:4]:  # cap to 4 attachments per merged turn
        try:
            if item.platform == "whatsapp" and att.media_id:
                data, mime = await meta_client.download_whatsapp_media(
                    media_id=att.media_id,
                    access_token=settings.get("whatsapp_access_token", ""),
                    fallback_mime=att.mime_type or ("image/jpeg" if att.kind == "image" else "audio/ogg"),
                    max_bytes=max_bytes,
                )
            elif item.platform == "messenger" and att.url:
                data, mime = await meta_client.download_messenger_media(
                    media_url=att.url,
                    fallback_mime=att.mime_type or ("image/jpeg" if att.kind == "image" else "audio/mp4"),
                    max_bytes=max_bytes,
                )
            else:
                continue

            downloaded.append({"kind": att.kind, "mime_type": mime, "data_bytes": data})
        except Exception as exc:
            logger.warning("Failed to download %s media (%s): %s", item.platform, att.kind, exc)
            db.add_webhook_log(
                item.platform,
                "media_error",
                502,
                f"Failed to download {att.kind}: {str(exc)[:200]}",
            )

    if downloaded:
        kinds = ", ".join(m["kind"] for m in downloaded)
        db.add_webhook_log(
            item.platform,
            "media_downloaded",
            200,
            f"Downloaded {len(downloaded)} media attachment(s) ({kinds}) for multimodal AI",
        )
    return downloaded


def _maybe_capture_lead(
    db: Database,
    contact: dict[str, Any],
    item: InboundMessage,
    prior_history: list[dict[str, Any]],
    kb_entries: list[dict[str, Any]],
    settings: dict[str, str],
) -> None:
    """Auto-extract and persist customer order/lead details when enabled."""
    if settings.get("lead_capture_enabled", "true") != "true":
        return
    if not item.text.strip():
        return

    recent_customer_msgs = [
        m.get("content", "")
        for m in prior_history
        if m.get("direction") == "inbound" and m.get("content")
    ]
    extracted = lead_extractor.extract_lead_from_chat(
        current_message=item.text,
        recent_customer_messages=recent_customer_msgs,
        contact_display_name=contact.get("display_name", ""),
        kb_entries=kb_entries,
    )
    if not extracted:
        return

    saved, created = db.upsert_captured_lead(
        contact_id=contact["id"],
        platform=item.platform,
        lead_type=extracted.lead_type,
        customer_name=extracted.customer_name,
        phone=extracted.phone,
        address=extracted.address,
        product=extracted.product,
        notes=extracted.notes,
        source_msg_id=item.external_msg_id or None,
    )
    event_type = "order_captured" if saved["lead_type"] == "order" else "lead_captured"
    action = "Captured new" if created else "Updated"
    details = " | ".join(
        p for p in [saved.get("customer_name"), saved.get("phone"), saved.get("product")] if p
    )
    db.add_webhook_log(item.platform, event_type, 200, f"{action} {saved['lead_type']}: {details or 'details saved'}")


async def dispatch_ai_reply(
    db: Database,
    contact_id: int,
    item: InboundMessage,
    merged_count: int = 1,
) -> None:
    """Generate and deliver one AI reply for a single or debounced-merged customer turn."""
    contact = db.get_contact(contact_id)
    if not contact:
        return

    settings = db.get_all_settings(masked=False)

    if settings.get("ai_master_enabled") != "true":
        db.add_webhook_log(item.platform, "skipped", 200, "AI master switch is OFF")
        return
    if item.platform == "whatsapp" and settings.get("whatsapp_enabled") != "true":
        db.add_webhook_log(item.platform, "skipped", 200, "WhatsApp channel AI is paused")
        return
    if item.platform == "messenger" and settings.get("messenger_enabled") != "true":
        db.add_webhook_log(item.platform, "skipped", 200, "Messenger channel AI is paused")
        return
    if contact.get("ai_paused"):
        db.add_webhook_log(item.platform, "handoff", 200, f"Human takeover active for {contact['display_name']}")
        return

    if item.platform == "whatsapp" and settings.get("whatsapp_enforce_quota") == "true":
        quota = int(settings.get("whatsapp_monthly_quota") or "1000")
        used = db.get_monthly_whatsapp_outbound_count()
        if used >= quota:
            db.add_webhook_log(
                "whatsapp",
                "quota_cap",
                200,
                f"WhatsApp monthly quota reached ({used}/{quota}); AI reply paused.",
            )
            return

    if merged_count > 1:
        db.add_webhook_log(
            item.platform,
            "debounced_merge",
            200,
            f"Merged {merged_count} rapid messages from {contact['display_name']} into 1 AI turn",
        )

    if item.platform == "whatsapp":
        await meta_client.mark_whatsapp_read(
            phone_number_id=settings.get("whatsapp_phone_number_id", ""),
            access_token=settings.get("whatsapp_access_token", ""),
            message_id=item.external_msg_id,
        )
    else:
        await meta_client.send_messenger_typing(
            page_access_token=settings.get("messenger_page_token", ""),
            recipient_psid=item.sender_id,
        )

    history_limit = max(2, min(30, int(settings.get("history_window") or "10")))
    full_history = db.get_contact_messages(contact["id"], limit=history_limit + merged_count)
    # Exclude the current burst tail so the merged text is sent cleanly as the latest user turn
    prior_history = full_history[:-merged_count] if merged_count > 0 and len(full_history) >= merged_count else []
    kb_entries = db.list_kb(only_enabled=True)

    _maybe_capture_lead(db, contact, item, prior_history, kb_entries, settings)

    media_items = await _download_inbound_media(db, item, settings)
    if not item.text.strip() and not media_items:
        # Media-only message where multimodal is disabled or download failed
        return

    reply_text = ""
    tokens_used = 0
    latency_ms = 0
    llm_error = ""
    provider_used = "primary"

    try:
        llm_kwargs: dict[str, Any] = {
            "settings": settings,
            "kb_entries": kb_entries,
            "history": prior_history[-history_limit:],
            "user_message": item.text,
        }
        if media_items:
            llm_kwargs["media_items"] = media_items
        llm_res = await llm_client.generate_ai_reply(**llm_kwargs)
        reply_text = llm_res.reply_text
        tokens_used = llm_res.tokens_used
        latency_ms = llm_res.latency_ms
        provider_used = llm_res.provider_used
        if llm_res.provider_used == "fallback":
            db.add_webhook_log(
                item.platform,
                "llm_fallback",
                200,
                f"Primary LLM failed ({llm_res.fallback_reason[:180]}); switched to fallback model {llm_res.model_used or 'secondary'}",
            )
    except Exception as exc:
        llm_error = str(exc)
        logger.exception("LLM failure for contact %s: %s", contact["id"], exc)
        reply_text = (settings.get("fallback_message") or "").strip()
        if not reply_text:
            db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                content="[AI Failed — No Fallback Configured]",
                status="failed",
                error_detail=llm_error,
            )
            db.add_webhook_log(item.platform, "llm_error", 500, llm_error)
            return

    try:
        if item.platform == "whatsapp":
            sent_ids = await meta_client.send_whatsapp_text(
                phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                access_token=settings.get("whatsapp_access_token", ""),
                recipient_phone=item.sender_id,
                text=reply_text,
                reply_to_msg_id=item.external_msg_id or None,
            )
        else:
            sent_ids = await meta_client.send_messenger_text(
                page_access_token=settings.get("messenger_page_token", ""),
                recipient_psid=item.sender_id,
                text=reply_text,
            )

        db.record_message(
            contact_id=contact["id"],
            platform=item.platform,
            direction="outbound",
            sender_type="ai",
            external_msg_id=sent_ids[0] if sent_ids else None,
            content=reply_text,
            status="sent",
            error_detail=llm_error,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )
        merge_tag = f", merged {merged_count} msgs" if merged_count > 1 else ""
        media_tag = f", {len(media_items)} media" if media_items else ""
        fallback_tag = ", via fallback LLM" if provider_used == "fallback" else ""
        db.add_webhook_log(
            item.platform,
            "ai_reply_sent",
            200,
            f"Replied to {contact['display_name']} ({latency_ms}ms, {tokens_used} tok{merge_tag}{media_tag}{fallback_tag})",
        )
    except Exception as exc:
        logger.exception("Meta delivery failure for contact %s: %s", contact["id"], exc)
        db.record_message(
            contact_id=contact["id"],
            platform=item.platform,
            direction="outbound",
            sender_type="ai",
            content=reply_text,
            status="failed",
            error_detail=str(exc),
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )
        db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))


async def enqueue_inbound_message(
    db: Database,
    debouncer: MessageDebouncer,
    item: InboundMessage,
) -> None:
    """Ingest inbound message immediately, then enqueue into the per-contact debouncer."""
    contact = ingest_inbound_message(db, item)
    if contact is None:
        return
    settings = db.get_all_settings(masked=False)
    try:
        delay = float(settings.get("debounce_seconds") or "0")
    except ValueError:
        delay = 0.0
    await debouncer.enqueue(contact["id"], item, delay)


async def process_inbound_message(db: Database, item: InboundMessage) -> None:
    """Direct non-debounced processing helper."""
    contact = ingest_inbound_message(db, item)
    if contact is None:
        return
    await dispatch_ai_reply(db, contact["id"], item, merged_count=1)
