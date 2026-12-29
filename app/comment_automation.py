"""Facebook Page Post Comment-to-DM webhook parser, keyword rule matcher, lead capture, and safety-guarded async executor."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.realtime import RealtimeHub

from app import etiquette, handoff, lead_extractor, message_formatter, meta_client, telegram_client
from app.database import Database

logger = logging.getLogger("omni_ai_hub.comment_automation")


@dataclass
class InboundComment:
    page_id: str
    post_id: str
    comment_id: str
    parent_id: str
    sender_id: str
    sender_name: str
    message: str


def extract_facebook_comments(payload: dict[str, Any]) -> list[InboundComment]:
    """Extract newly added Facebook Page post comments from Meta `feed` webhook payloads."""
    if payload.get("object") != "page":
        return []

    comments: list[InboundComment] = []
    for entry in payload.get("entry") or []:
        page_id = str(entry.get("id") or "")
        for change in entry.get("changes") or []:
            if change.get("field") != "feed":
                continue
            val = change.get("value") or {}
            if val.get("item") != "comment" or val.get("verb") != "add":
                continue

            sender = val.get("from") or {}
            sender_id = str(sender.get("id") or "")
            sender_name = str(sender.get("name") or "").strip()
            comment_id = str(val.get("comment_id") or "").strip()
            post_id = str(val.get("post_id") or "").strip()
            parent_id = str(val.get("parent_id") or "").strip()
            message = str(val.get("message") or "").strip()

            # Skip Page's own replies to prevent infinite loops
            if page_id and sender_id == page_id:
                continue
            if not comment_id or not message:
                continue

            comments.append(
                InboundComment(
                    page_id=page_id,
                    post_id=post_id,
                    comment_id=comment_id,
                    parent_id=parent_id,
                    sender_id=sender_id,
                    sender_name=sender_name,
                    message=message,
                )
            )
    return comments


def _rule_matches_keywords(message: str, keywords_csv: str) -> bool:
    raw = (keywords_csv or "").strip()
    if not raw or raw == "*":
        return True
    low = message.lower()
    tokens = [k.strip().lower() for k in raw.split(",") if k.strip()]
    if not tokens:
        return True
    return any(tok in low for tok in tokens)


def _is_wildcard_rule(rule: dict[str, Any]) -> bool:
    raw = (rule.get("keywords") or "").strip()
    return not raw or raw == "*"


def match_comment_rule(comment: InboundComment, rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Match an incoming comment against enabled rules (post-specific rules take precedence over global rules)."""
    enabled_rules = [r for r in rules if r.get("enabled")]
    post_specific = [r for r in enabled_rules if (r.get("post_id") or "").strip()]
    global_rules = [r for r in enabled_rules if not (r.get("post_id") or "").strip()]

    for rule in post_specific:
        if rule["post_id"].strip() == comment.post_id and _rule_matches_keywords(comment.message, rule.get("keywords", "")):
            return rule

    for rule in global_rules:
        if _rule_matches_keywords(comment.message, rule.get("keywords", "")):
            return rule

    return None


def render_template(template: str, sender_name: str) -> str:
    """Render {name} placeholder cleanly in Bengali/English reply templates."""
    safe_name = (sender_name or "").strip() or "Customer"
    return (template or "").replace("{name}", safe_name).strip()


async def _send_comment_telegram_safely(
    db: Database,
    settings: dict[str, str],
    alert_text: str,
    context_label: str,
) -> bool:
    if settings.get("telegram_alerts_enabled") != "true":
        return False
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not chat_id:
        return False
    try:
        await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=alert_text)
        db.add_webhook_log("messenger", "telegram_alert_sent", 200, f"Sent Telegram alert ({context_label})")
        return True
    except Exception as exc:
        logger.warning("Comment Telegram alert failed (%s): %s", context_label, exc)
        db.add_webhook_log("messenger", "telegram_alert_error", 502, f"Telegram alert failed ({context_label}): {str(exc)[:200]}")
        return False


async def _maybe_capture_comment_lead(
    db: Database,
    comment: InboundComment,
    settings: dict[str, str],
    realtime: RealtimeHub | None = None,
) -> dict[str, Any] | None:
    """Auto-capture phone/appointment/order leads dropped directly in Facebook post comments."""
    if settings.get("lead_capture_enabled", "true") != "true":
        return None
    kb_entries = db.list_kb(only_enabled=True)
    extracted = lead_extractor.extract_lead_from_chat(
        current_message=comment.message,
        contact_display_name=comment.sender_name,
        kb_entries=kb_entries,
    )
    if not extracted:
        return None

    external_id = comment.sender_id or f"comment:{comment.comment_id}"
    contact = db.upsert_contact("messenger", external_id, comment.sender_name or f"FB Commenter {external_id[-6:]}")
    existing_before = [
        r for r in db.list_leads(status="new", limit=20)
        if r.get("contact_id") == contact["id"]
    ]
    was_notifiable_before = bool(existing_before and existing_before[0].get("lead_type") in ("order", "appointment"))

    saved, created = db.upsert_captured_lead(
        contact_id=contact["id"],
        platform="messenger",
        lead_type=extracted.lead_type,
        customer_name=extracted.customer_name,
        phone=extracted.phone,
        address=extracted.address,
        product=extracted.product,
        notes=f"[FB Comment] {extracted.notes}"[:300],
        source_msg_id=comment.comment_id,
    )
    details = " | ".join(p for p in [saved.get("customer_name"), saved.get("phone"), saved.get("product")] if p)
    db.add_webhook_log(
        "messenger",
        "comment_lead_captured",
        200,
        f"Captured {saved['lead_type']} from FB comment: {details or 'details saved'}",
    )
    if realtime is not None:
        await realtime.broadcast("lead_captured", {"lead": saved, "created": created})

    should_notify = (
        settings.get("telegram_alert_on_order", "true") == "true"
        and saved["lead_type"] in ("order", "appointment")
        and (created or not was_notifiable_before)
    )
    if should_notify:
        alert_text = telegram_client.format_order_alert(
            business_name=settings.get("business_name", "OmniAI Hub"),
            platform="messenger",
            lead_type=saved["lead_type"],
            customer_name=saved.get("customer_name", ""),
            phone=saved.get("phone", ""),
            product=saved.get("product", ""),
            address=saved.get("address", ""),
            notes=saved.get("notes", ""),
        )
        await _send_comment_telegram_safely(db, settings, alert_text, f"comment {saved['lead_type']} #{saved['id']}")
    return saved


async def process_facebook_comment(db: Database, comment: InboundComment, realtime: RealtimeHub | None = None) -> bool:
    """Execute lead capture, safety guard, public comment reply, and private Messenger DM for a Facebook post comment."""
    if db.comment_processed(comment.comment_id):
        logger.info("Duplicate Facebook comment skipped: %s", comment.comment_id)
        return False

    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true":
        return False
    if settings.get("comment_automation_enabled", "true") != "true":
        db.add_webhook_log("messenger", "comment_skipped", 200, "Comment-to-DM automation is OFF")
        return False

    trigger = (
        handoff.detect_handoff_trigger(
            comment.message,
            custom_keywords=settings.get("handoff_custom_keywords", ""),
        )
        if settings.get("auto_handoff_enabled", "true") == "true"
        else None
    )

    # Capture leads/appointments dropped in comments, but skip mistaking medical emergencies (without a phone) for bookings
    if not (trigger and trigger.category == "medical_urgent" and not lead_extractor.extract_phone(comment.message)):
        await _maybe_capture_comment_lead(db, comment, settings, realtime=realtime)

    rules = db.list_comment_rules(only_enabled=True)
    matched = match_comment_rule(comment, rules)
    if not matched:
        return False

    # Safety guard: do not post generic wildcard promo replies under urgent medical or angry complaint comments
    if _is_wildcard_rule(matched) and trigger:
        db.mark_comment_processed(comment.comment_id, comment.post_id, matched["id"])
        db.add_webhook_log(
            "messenger",
            "comment_handoff_escalated",
            200,
            f"Skipped wildcard promo reply for {comment.sender_name or comment.sender_id}: {trigger.reason}",
        )
        if realtime is not None:
            await realtime.broadcast(
                "handoff_triggered",
                {
                    "display_name": comment.sender_name or comment.sender_id,
                    "platform": "messenger",
                    "reason": trigger.reason,
                },
            )
        if settings.get("telegram_alert_on_handoff", "true") == "true":
            alert_text = telegram_client.format_handoff_alert(
                business_name=settings.get("business_name", "OmniAI Hub"),
                platform="messenger",
                customer_name=comment.sender_name or comment.sender_id,
                external_id=comment.sender_id or comment.comment_id,
                reason=f"FB Comment: {trigger.reason}",
                message_text=comment.message,
                category=trigger.category,
            )
            await _send_comment_telegram_safely(db, settings, alert_text, f"comment_handoff:{trigger.category}")
        return False

    page_token = (settings.get("messenger_page_token") or "").strip()
    page_id = (comment.page_id or settings.get("messenger_page_id") or "me").strip()

    public_text = render_template(matched.get("public_reply", ""), comment.sender_name)
    dm_text = render_template(matched.get("private_dm", ""), comment.sender_name)
    if dm_text:
        dm_text = message_formatter.format_for_platform(dm_text, "messenger")
    if etiquette.contains_salam(comment.message):
        if public_text:
            public_text = etiquette.ensure_salam_prefix(comment.message, public_text)
        if dm_text:
            dm_text = etiquette.ensure_salam_prefix(comment.message, dm_text)

    if not public_text and not dm_text:
        return False

    # Mark processed before calling external APIs so webhook retries do not double-send
    db.mark_comment_processed(comment.comment_id, comment.post_id, matched["id"])

    actions_done: list[str] = []
    errors: list[str] = []

    if public_text:
        try:
            await meta_client.reply_to_facebook_comment(
                comment_id=comment.comment_id,
                page_access_token=page_token,
                message=public_text,
            )
            actions_done.append("public reply")
        except Exception as exc:
            logger.warning("Public comment reply failed (%s): %s", comment.comment_id, exc)
            errors.append(f"public: {exc}")

    if dm_text:
        try:
            await meta_client.send_messenger_private_reply(
                page_id=page_id,
                comment_id=comment.comment_id,
                page_access_token=page_token,
                text=dm_text,
            )
            actions_done.append("private DM")
        except Exception as exc:
            logger.warning("Private DM reply failed (%s): %s", comment.comment_id, exc)
            errors.append(f"dm: {exc}")

    if actions_done:
        db.add_webhook_log(
            "messenger",
            "comment_to_dm",
            200,
            f"Rule '{matched['name']}' triggered for {comment.sender_name or comment.sender_id} ({' + '.join(actions_done)})",
        )
        if realtime is not None:
            await realtime.broadcast(
                "comment_triggered",
                {
                    "rule_name": matched["name"],
                    "sender_name": comment.sender_name or comment.sender_id,
                    "actions": actions_done,
                },
            )
    if errors:
        db.add_webhook_log(
            "messenger",
            "comment_to_dm_error",
            502,
            f"Rule '{matched['name']}' partial/full error: {'; '.join(errors)[:300]}",
        )

    return bool(actions_done)
