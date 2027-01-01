"""Inbound Meta webhook parser and async AI auto-reply pipeline with debouncing, multimodal media, lead capture, and auto-handoff."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app import abuse_guard, adaptive_memory, business_hours, clinic_schedule_guard, contact_profile, context_memory, etiquette, followup_engine, handoff, inbound_hooks, lead_extractor, llm_client, media_replies, message_formatter, meta_client, price_redirect, reply_guardrail, telegram_client
from app.database import Database

if TYPE_CHECKING:
    from app.debouncer import MessageDebouncer
    from app.realtime import RealtimeHub

logger = logging.getLogger("omni_ai_hub.processor")


@dataclass
class MediaAttachment:
    kind: str  # "image" | "audio" | "video"
    media_id: str = ""
    url: str = ""
    mime_type: str = ""
    inline_bytes: bytes | None = None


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
        elif att.kind == "video":
            tags.append("[Video]")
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
                    elif msg_type == "video":
                        vid_obj = msg.get("video") or {}
                        media_id = str(vid_obj.get("id") or "").strip()
                        text = (vid_obj.get("caption") or "").strip()
                        if media_id:
                            attachments.append(
                                MediaAttachment(
                                    kind="video",
                                    media_id=media_id,
                                    mime_type=str(vid_obj.get("mime_type") or "video/mp4"),
                                )
                            )

                    if sender_id and (text or attachments):
                        extracted.append(
                            InboundMessage(
                                platform="whatsapp",
                                sender_id=sender_id,
                                sender_name=contact_profile.resolve_whatsapp_display_name(contacts_map.get(sender_id, ""), sender_id),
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
                    if att_type in ("image", "audio", "video") and att_url:
                        default_mime = {
                            "image": "image/jpeg",
                            "audio": "audio/mp4",
                            "video": "video/mp4",
                        }[att_type]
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


def ingest_inbound_message_with_record(db: Database, item: InboundMessage) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Deduplicate and persist an inbound customer message. Returns (contact, message) or None if duplicate."""
    if item.external_msg_id and db.message_exists(item.external_msg_id):
        logger.info("Duplicate webhook message skipped: %s", item.external_msg_id)
        return None

    existing_name = contact_profile.get_existing_contact_name(db, item.platform, item.sender_id)
    best_name = contact_profile.choose_best_display_name(
        item.platform,
        item.sender_id,
        item.sender_name,
        existing_name=existing_name,
    )
    contact = db.upsert_contact(item.platform, item.sender_id, best_name)
    msg = db.record_message(
        contact_id=contact["id"],
        platform=item.platform,
        direction="inbound",
        sender_type="customer",
        external_msg_id=item.external_msg_id or None,
        content=_format_stored_content(item),
        status="received",
    )
    try:
        followup_engine.cancel_pending_followups(db, contact["id"], reason="customer_replied")
    except Exception:
        pass
    return contact, msg


def ingest_inbound_message(db: Database, item: InboundMessage) -> dict[str, Any] | None:
    """Deduplicate and persist an inbound customer message immediately. Returns contact or None if duplicate."""
    res = ingest_inbound_message_with_record(db, item)
    return res[0] if res else None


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
    try:
        video_max_mb = max(1, min(20, int(settings.get("multimodal_video_max_mb") or "15")))
    except ValueError:
        video_max_mb = 15
    max_bytes = max_mb * 1024 * 1024
    video_max_bytes = video_max_mb * 1024 * 1024

    downloaded: list[dict[str, Any]] = []
    for att in item.attachments[:4]:  # cap to 4 attachments per merged turn
        att_limit = video_max_bytes if att.kind == "video" else max_bytes
        wa_fallback = {"image": "image/jpeg", "audio": "audio/ogg", "video": "video/mp4"}.get(att.kind, "application/octet-stream")
        fb_fallback = {"image": "image/jpeg", "audio": "audio/mp4", "video": "video/mp4"}.get(att.kind, "application/octet-stream")
        try:
            if att.inline_bytes:
                if len(att.inline_bytes) > att_limit:
                    continue
                data = att.inline_bytes
                mime = att.mime_type or wa_fallback
            elif item.platform == "whatsapp" and att.media_id:
                data, mime = await meta_client.download_whatsapp_media(
                    media_id=att.media_id,
                    access_token=settings.get("whatsapp_access_token", ""),
                    fallback_mime=att.mime_type or wa_fallback,
                    max_bytes=att_limit,
                )
            elif item.platform == "messenger" and att.url:
                data, mime = await meta_client.download_messenger_media(
                    media_url=att.url,
                    fallback_mime=att.mime_type or fb_fallback,
                    max_bytes=att_limit,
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


async def _send_telegram_safely(
    db: Database,
    platform: str,
    settings: dict[str, str],
    alert_text: str,
    context_label: str,
) -> bool:
    """Send a Telegram alert if enabled and configured; never raise into the webhook pipeline."""
    if settings.get("telegram_alerts_enabled") != "true":
        return False
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return False
    try:
        await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=alert_text)
        db.add_webhook_log(platform, "telegram_alert_sent", 200, f"Sent Telegram alert ({context_label})")
        return True
    except Exception as exc:
        logger.warning("Telegram alert failed (%s): %s", context_label, exc)
        db.add_webhook_log(platform, "telegram_alert_error", 502, f"Telegram alert failed ({context_label}): {str(exc)[:200]}")
        return False


async def _maybe_capture_lead(
    db: Database,
    contact: dict[str, Any],
    item: InboundMessage,
    prior_history: list[dict[str, Any]],
    kb_entries: list[dict[str, Any]],
    settings: dict[str, str],
    realtime: RealtimeHub | None = None,
) -> None:
    """Auto-extract and persist customer order/lead details, with optional Telegram alert on new orders."""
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

    existing_before = [
        r for r in db.list_leads(status="new", limit=20)
        if r.get("contact_id") == contact["id"]
    ]
    was_notifiable_before = bool(existing_before and existing_before[0].get("lead_type") in ("order", "appointment"))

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
    if realtime is not None:
        await realtime.broadcast("lead_captured", {"lead": saved, "created": created})

    should_notify_order = (
        settings.get("telegram_alert_on_order", "true") == "true"
        and saved["lead_type"] in ("order", "appointment")
        and (created or not was_notifiable_before)
    )
    if should_notify_order:
        alert_text = telegram_client.format_order_alert(
            business_name=settings.get("business_name", "OmniAI Hub"),
            platform=item.platform,
            lead_type=saved["lead_type"],
            customer_name=saved.get("customer_name", ""),
            phone=saved.get("phone", ""),
            product=saved.get("product", ""),
            address=saved.get("address", ""),
            notes=saved.get("notes", ""),
        )
        await _send_telegram_safely(db, item.platform, settings, alert_text, f"new {saved['lead_type']} #{saved['id']}")


async def _maybe_trigger_auto_handoff(
    db: Database,
    contact: dict[str, Any],
    item: InboundMessage,
    settings: dict[str, str],
    realtime: RealtimeHub | None = None,
) -> bool:
    """Detect angry/refund/human-request messages, pause AI, notify customer & Telegram."""
    if settings.get("auto_handoff_enabled", "true") != "true":
        return False
    trigger = handoff.detect_handoff_trigger(
        item.text,
        custom_keywords=settings.get("handoff_custom_keywords", ""),
    )
    if not trigger:
        return False

    db.set_contact_ai_paused(contact["id"], True)
    db.add_webhook_log(
        item.platform,
        "auto_handoff",
        200,
        f"Auto-paused AI for {contact['display_name']}: {trigger.reason}",
    )
    if realtime is not None:
        await realtime.broadcast(
            "handoff_triggered",
            {
                "contact_id": contact["id"],
                "display_name": contact.get("display_name", ""),
                "platform": item.platform,
                "ai_paused": 1,
                "reason": trigger.reason,
            },
        )

    ack_text = (settings.get("handoff_ack_message") or "").strip()
    if ack_text:
        try:
            if item.platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=item.sender_id,
                    text=ack_text,
                    reply_to_msg_id=item.external_msg_id or None,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=item.sender_id,
                    text=ack_text,
                )
            ack_msg = db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=ack_text,
                status="sent",
            )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": ack_msg})
        except Exception as exc:
            logger.exception("Handoff ack delivery failure for contact %s: %s", contact["id"], exc)
            db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                content=ack_text,
                status="failed",
                error_detail=str(exc),
            )
            db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))

    if settings.get("telegram_alert_on_handoff", "true") == "true":
        alert_text = telegram_client.format_handoff_alert(
            business_name=settings.get("business_name", "OmniAI Hub"),
            platform=item.platform,
            customer_name=contact.get("display_name", ""),
            external_id=item.sender_id,
            reason=trigger.reason,
            message_text=item.text,
            category=trigger.category,
        )
        await _send_telegram_safely(db, item.platform, settings, alert_text, f"handoff:{trigger.category}")

    return True



def _parse_iso_utc(raw: str | None) -> datetime | None:
    """Parse ISO-8601 UTC timestamps stored in SQLite (e.g. 2027-01-01T12:00:00Z)."""
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_auto_resume_status(
    contact: dict[str, Any],
    settings: dict[str, str],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute live Auto-Resume AI countdown metadata for Inbox UI and API responses."""
    paused = bool(contact.get("ai_paused"))
    enabled = settings.get("auto_resume_enabled", "true") == "true"
    try:
        configured_minutes = max(5, min(1440, int(settings.get("auto_resume_minutes") or "30")))
    except ValueError:
        configured_minutes = 30

    if not paused or not enabled:
        return {
            "paused": paused,
            "enabled": enabled,
            "configured_minutes": configured_minutes,
            "remaining_minutes": None,
            "ready_to_resume": False,
            "resume_at": None,
        }

    ref_ts = contact.get("last_message_at") or contact.get("created_at")
    last_dt = _parse_iso_utc(ref_ts)
    if last_dt is None:
        return {
            "paused": True,
            "enabled": True,
            "configured_minutes": configured_minutes,
            "remaining_minutes": configured_minutes,
            "ready_to_resume": False,
            "resume_at": None,
        }

    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    resume_dt = last_dt + timedelta(minutes=configured_minutes)
    remaining_secs = (resume_dt - ref_now).total_seconds()
    if remaining_secs <= 0:
        remaining_minutes = 0
        ready = True
    else:
        remaining_minutes = max(1, int((remaining_secs + 59) // 60))
        ready = False

    return {
        "paused": True,
        "enabled": True,
        "configured_minutes": configured_minutes,
        "remaining_minutes": remaining_minutes,
        "ready_to_resume": ready,
        "resume_at": resume_dt.isoformat(),
    }


def _should_auto_resume_ai(
    db: Database,
    contact: dict[str, Any],
    settings: dict[str, str],
    merged_count: int = 1,
) -> tuple[bool, int]:
    """Return (should_resume, configured_minutes) if a paused chat has been idle long enough."""
    if settings.get("auto_resume_enabled", "true") != "true":
        return False, 30
    try:
        resume_mins = max(5, min(1440, int(settings.get("auto_resume_minutes") or "30")))
    except ValueError:
        resume_mins = 30

    recent_msgs = db.get_contact_messages(contact["id"], limit=max(10, merged_count + 5))
    prior_msgs = recent_msgs[:-merged_count] if merged_count > 0 and len(recent_msgs) >= merged_count else []
    ref_ts = prior_msgs[-1].get("created_at") if prior_msgs else contact.get("created_at")
    last_dt = _parse_iso_utc(ref_ts)
    if last_dt is None:
        return False, resume_mins
    elapsed = datetime.now(timezone.utc) - last_dt
    return elapsed >= timedelta(minutes=resume_mins), resume_mins

async def dispatch_ai_reply(
    db: Database,
    contact_id: int,
    item: InboundMessage,
    merged_count: int = 1,
    realtime: RealtimeHub | None = None,
) -> None:
    """Generate and deliver one AI reply for a single or debounced-merged customer turn."""
    contact = db.get_contact(contact_id)
    if not contact:
        return

    settings = db.get_all_settings(masked=False)
    contact = await contact_profile.enrich_contact_identity(db, contact, settings)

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
        should_resume, resume_mins = _should_auto_resume_ai(db, contact, settings, merged_count=merged_count)
        if should_resume:
            db.set_contact_ai_paused(contact["id"], False)
            contact["ai_paused"] = 0
            db.add_webhook_log(
                item.platform,
                "auto_resumed_ai",
                200,
                f"Auto-resumed AI for {contact['display_name']} after {resume_mins}m idle",
            )
            if realtime is not None:
                await realtime.broadcast(
                    "contact_updated",
                    {
                        "contact_id": contact["id"],
                        "ai_paused": 0,
                        "reason": f"Auto-resumed after {resume_mins}m idle",
                    },
                )
        else:
            db.add_webhook_log(item.platform, "handoff", 200, f"Human takeover active for {contact['display_name']}")
            return

    schedule = business_hours.evaluate_business_hours(settings)
    if schedule.action == "pause_silent":
        db.add_webhook_log(item.platform, "schedule_paused", 200, schedule.reason)
        return
    if schedule.action == "send_away_message" and schedule.away_message:
        try:
            if item.platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=item.sender_id,
                    text=schedule.away_message,
                    reply_to_msg_id=item.external_msg_id or None,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=item.sender_id,
                    text=schedule.away_message,
                )
            away_msg = db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=schedule.away_message,
                status="sent",
            )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": away_msg})
            db.add_webhook_log(item.platform, "after_hours_away", 200, f"Sent off-hours auto-reply to {contact['display_name']}")
        except Exception as exc:
            logger.exception("After-hours away reply failure for contact %s: %s", contact["id"], exc)
            db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                content=schedule.away_message,
                status="failed",
                error_detail=str(exc),
            )
            db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))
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

    history_limit = max(4, min(30, int(settings.get("history_window") or str(context_memory.DEFAULT_VERBATIM_WINDOW))))
    deep_limit = max(history_limit * 4, context_memory.DEEP_HISTORY_FETCH_LIMIT)
    full_history = db.get_contact_messages(contact["id"], limit=deep_limit + merged_count)
    # Exclude the current burst tail so the merged text is sent cleanly as the latest user turn
    prior_history = full_history[:-merged_count] if merged_count > 0 and len(full_history) >= merged_count else []
    kb_entries = db.list_kb(only_enabled=True)

    await _maybe_capture_lead(db, contact, item, prior_history, kb_entries, settings, realtime=realtime)

    # v2.26.30: Exact verbatim Auto Welcome Message (First SMS) for brand-new customers
    welcome_text = (settings.get("welcome_message_text") or "").strip()
    is_first_customer_turn = not any(m.get("direction") == "outbound" for m in prior_history)
    if (
        settings.get("welcome_message_enabled", "false") == "true"
        and welcome_text
        and is_first_customer_turn
    ):
        try:
            if item.platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=item.sender_id,
                    text=welcome_text,
                    reply_to_msg_id=item.external_msg_id or None,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=item.sender_id,
                    text=welcome_text,
                )
            welcome_msg = db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=welcome_text,
                status="sent",
            )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": welcome_msg})
            db.add_webhook_log(
                item.platform,
                "welcome_message_sent",
                200,
                f"Sent first-SMS welcome message to {contact['display_name']}",
            )
        except Exception as exc:
            logger.exception("Welcome message delivery failure for contact %s: %s", contact["id"], exc)
            db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                content=welcome_text,
                status="failed",
                error_detail=str(exc),
            )
            db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))
        return

    # v2.7.0: Real-time reply-loop closure (appointment confirmation & post-visit feedback)
    try:
        await inbound_hooks.process_inbound_lifecycle_hooks(
            db,
            contact=contact,
            platform=item.platform,
            message_text=item.text,
            settings=settings,
            realtime=realtime,
        )
    except Exception as exc:
        logger.warning("Inbound lifecycle hook skipped for contact #%s: %s", contact['id'], exc)

    if await _maybe_trigger_auto_handoff(db, contact, item, settings, realtime=realtime):
        return

    # v2.2.0: Per-contact anti-spam flood circuit breaker & bot-to-bot loop guard
    abuse_res = abuse_guard.evaluate_inbound_guard(
        db,
        contact_id=contact["id"],
        user_text=item.text,
        settings=settings,
    )
    if not abuse_res.allowed:
        db.add_webhook_log(
            item.platform,
            f"abuse_{abuse_res.category or 'throttled'}",
            200,
            f"Skipped AI reply for {contact['display_name']}: {abuse_res.reason}",
        )
        cooldown_text = (settings.get("abuse_cooldown_message") or "").strip()
        if abuse_res.notify_cooldown and cooldown_text:
            try:
                if item.platform == "whatsapp":
                    c_ids = await meta_client.send_whatsapp_text(
                        phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                        access_token=settings.get("whatsapp_access_token", ""),
                        provider=settings.get("whatsapp_provider", "cloud_api"),
                        qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                        qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                        recipient_phone=item.sender_id,
                        text=cooldown_text,
                    )
                else:
                    c_ids = await meta_client.send_messenger_text(
                        page_access_token=settings.get("messenger_page_token", ""),
                        recipient_psid=item.sender_id,
                        text=cooldown_text,
                    )
                db.record_message(
                    contact_id=contact["id"],
                    platform=item.platform,
                    direction="outbound",
                    sender_type="ai",
                    external_msg_id=c_ids[0] if c_ids else None,
                    content=cooldown_text,
                    status="sent",
                )
            except Exception:
                pass
        return

    # v2.26.33: Deterministic direct-call redirect for pure price/fee inquiries (0 LLM tokens)
    if (
        settings.get("price_call_redirect_enabled", "false") == "true"
        and not item.attachments
        and price_redirect.is_pure_price_inquiry(item.text)
    ):
        price_reply = price_redirect.format_price_call_reply(settings)
        try:
            if item.platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=item.sender_id,
                    text=price_reply,
                    reply_to_msg_id=item.external_msg_id or None,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=item.sender_id,
                    text=price_reply,
                )
            p_msg = db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=price_reply,
                status="sent",
            )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": p_msg})
            db.add_webhook_log(
                item.platform,
                "price_call_redirect",
                200,
                f"Directed price/fee inquiry to direct call for {contact['display_name']}",
            )
        except Exception as exc:
            logger.exception("Price call-redirect delivery failure for contact %s: %s", contact["id"], exc)
            db.record_message(
                contact_id=contact["id"],
                platform=item.platform,
                direction="outbound",
                sender_type="ai",
                content=price_reply,
                status="failed",
                error_detail=str(exc),
            )
            db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))
        return

    media_items = await _download_inbound_media(db, item, settings)
    if not item.text.strip() and not media_items:
        # Media-only message where multimodal is disabled or download failed
        return

    reply_text = ""
    tokens_used = 0
    latency_ms = 0
    llm_error = ""
    provider_used = "primary"
    route_used = "text"
    model_used = ""

    try:
        llm_settings = dict(settings)
        base_prompt = (llm_settings.get("system_prompt") or "").strip()
        if base_prompt and "সালাম" not in base_prompt and "salam" not in base_prompt.lower():
            base_prompt = f"{base_prompt}\n\n{etiquette.MUSLIM_ADAB_SYSTEM_NOTE}".strip()
        if schedule.prompt_note:
            base_prompt = f"{base_prompt}\n\n{schedule.prompt_note}".strip()
        guard_note = clinic_schedule_guard.build_schedule_guard_prompt_context(db, settings)
        if guard_note:
            base_prompt = f"{base_prompt}\n\n{guard_note}".strip()

        if settings.get("context_memory_enabled", "true") != "false":
            contact_leads = db.list_leads(limit=50)
            adaptive_sec = adaptive_memory.build_adaptive_memory_section(
                db,
                contact_id=contact["id"],
                current_user_message=item.text,
            )
            mem_ctx = context_memory.build_contact_memory_context(
                contact=contact,
                all_messages=prior_history,
                current_user_message=item.text,
                leads=contact_leads,
                verbatim_limit=history_limit,
                adaptive_section=adaptive_sec,
            )
            base_prompt = f"{base_prompt}\n\n{mem_ctx.memory_block}".strip()
            selected_history = mem_ctx.recent_history
        else:
            selected_history = prior_history[-history_limit:]

        llm_settings["system_prompt"] = base_prompt

        llm_kwargs: dict[str, Any] = {
            "settings": llm_settings,
            "kb_entries": kb_entries,
            "history": selected_history,
            "user_message": item.text,
        }
        if media_items:
            llm_kwargs["media_items"] = media_items
        llm_res = await llm_client.generate_ai_reply(**llm_kwargs)
        reply_text = message_formatter.format_for_platform(llm_res.reply_text, item.platform)
        if etiquette.contains_salam(item.text):
            reply_text = etiquette.ensure_salam_prefix(item.text, reply_text)

        # v2.0 Pillar 1: AI Reply Guardrail (price consistency, verified location, leak & medical safety)
        ltm_snapshot = adaptive_memory.get_contact_long_term_memory(db, contact["id"])
        guard = reply_guardrail.verify_and_sanitize_reply(
            reply_text=reply_text,
            contact_long_term_memory=ltm_snapshot,
            kb_entries=kb_entries,
            system_prompt=settings.get("system_prompt") or "",
        )
        reply_text = guard.safe_text
        if guard.modified:
            db.add_webhook_log(
                item.platform,
                "guardrail_applied",
                200,
                f"Guardrail adjusted reply for {contact['display_name']}: {', '.join(guard.flags)}",
            )

        # v2.0 Pillar 3: Verified Rich Media & Location Auto-Reply enrichment
        reply_text, media_intents = media_replies.apply_rich_media_to_reply(
            user_message=item.text,
            reply_text=reply_text,
            settings=settings,
        )
        if media_intents:
            db.add_webhook_log(
                item.platform,
                "rich_media_enriched",
                200,
                f"Attached verified {', '.join(media_intents)} for {contact['display_name']}",
            )
        tokens_used = llm_res.tokens_used
        latency_ms = llm_res.latency_ms
        provider_used = llm_res.provider_used
        route_used = getattr(llm_res, "route_used", "text") or "text"
        model_used = getattr(llm_res, "model_used", "") or ""
        db.log_llm_usage(
            contact_id=contact["id"],
            platform=item.platform,
            route_used=route_used,
            provider_used=provider_used,
            model_used=model_used,
            status="fallback" if provider_used == "fallback" else "ok",
            tokens_used=tokens_used,
            latency_ms=latency_ms,
            fallback_reason=getattr(llm_res, "fallback_reason", "") or "",
        )
        if getattr(llm_res, "transcript", ""):
            db.add_webhook_log(
                item.platform,
                "voice_transcribed",
                200,
                f"Whisper STT transcript ({contact['display_name']}): {llm_res.transcript[:180]}",
            )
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
        db.log_llm_usage(
            contact_id=contact["id"],
            platform=item.platform,
            route_used=route_used,
            provider_used="error",
            model_used=model_used,
            status="error",
            tokens_used=0,
            latency_ms=0,
            error_detail=llm_error,
        )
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

    reply_text = message_formatter.format_for_platform(reply_text, item.platform)
    if settings.get("abuse_guard_enabled", "true") != "false" and abuse_guard.is_duplicate_recent_ai_reply(
        db, contact_id=contact["id"], candidate_reply=reply_text
    ):
        db.add_webhook_log(
            item.platform,
            "duplicate_reply_suppressed",
            200,
            f"Suppressed identical back-to-back AI reply to {contact['display_name']}",
        )
        return
    reply_chunks = message_formatter.split_message_chunks(reply_text, item.platform) or [reply_text]

    try:
        sent_ids: list[str] = []
        for chunk_idx, chunk in enumerate(reply_chunks):
            if item.platform == "whatsapp":
                chunk_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=item.sender_id,
                    text=chunk,
                    reply_to_msg_id=(item.external_msg_id or None) if chunk_idx == 0 else None,
                )
            else:
                chunk_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=item.sender_id,
                    text=chunk,
                )
            if chunk_ids:
                sent_ids.extend(chunk_ids)

        sent_msg = db.record_message(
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
        if realtime is not None:
            await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": sent_msg})
        merge_tag = f", merged {merged_count} msgs" if merged_count > 1 else ""
        media_tag = f", {len(media_items)} media" if media_items else ""
        route_tag = f", route={route_used}" if route_used not in ("text", "multimodal") else ""
        model_tag = f"/{model_used}" if (route_tag and model_used) else ""
        fallback_tag = ", via fallback LLM" if provider_used == "fallback" else ""
        db.add_webhook_log(
            item.platform,
            "ai_reply_sent",
            200,
            f"Replied to {contact['display_name']} ({latency_ms}ms, {tokens_used} tok{merge_tag}{media_tag}{route_tag}{model_tag}{fallback_tag})",
        )
        # v2.0 Pillar 2: Autonomous Smart Follow-Up Scheduling for Warm/Hot leads
        try:
            all_msgs_now = db.get_contact_messages(contact["id"], limit=40)
            leads_now = db.list_leads(limit=50)
            followup_engine.schedule_followup_if_eligible(
                db,
                contact=contact,
                messages=all_msgs_now,
                leads=leads_now,
                settings=settings,
            )
        except Exception as fup_exc:
            logger.debug("Follow-up scheduling skipped: %s", fup_exc)
    except Exception as exc:
        logger.exception("Meta delivery failure for contact %s: %s", contact["id"], exc)
        failed_msg = db.record_message(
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
        if realtime is not None:
            await realtime.broadcast("message_sent", {"contact_id": contact["id"], "message": failed_msg})
        db.add_webhook_log(item.platform, "delivery_error", 502, str(exc))


async def enqueue_inbound_message(
    db: Database,
    debouncer: MessageDebouncer,
    item: InboundMessage,
    realtime: RealtimeHub | None = None,
) -> None:
    """Ingest inbound message immediately, broadcast live update, then enqueue into the debouncer."""
    ingested = ingest_inbound_message_with_record(db, item)
    if ingested is None:
        return
    contact, msg = ingested
    settings = db.get_all_settings(masked=False)
    contact = await contact_profile.enrich_contact_identity(db, contact, settings)
    if realtime is not None:
        await realtime.broadcast("message_received", {"contact": contact, "message": msg})
    try:
        delay = float(settings.get("debounce_seconds") or "0")
    except ValueError:
        delay = 0.0
    await debouncer.enqueue(contact["id"], item, delay)


async def process_inbound_message(
    db: Database,
    item: InboundMessage,
    realtime: RealtimeHub | None = None,
) -> None:
    """Direct non-debounced processing helper."""
    ingested = ingest_inbound_message_with_record(db, item)
    if ingested is None:
        return
    contact, msg = ingested
    if realtime is not None:
        await realtime.broadcast("message_received", {"contact": contact, "message": msg})
    await dispatch_ai_reply(db, contact["id"], item, merged_count=1, realtime=realtime)
