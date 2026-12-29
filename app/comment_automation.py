"""Facebook Page Post Comment-to-DM webhook parser, keyword rule matcher, and async executor."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.realtime import RealtimeHub

from app import meta_client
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


async def process_facebook_comment(db: Database, comment: InboundComment, realtime: RealtimeHub | None = None) -> bool:
    """Execute public comment reply and private Messenger DM for a matching Facebook post comment."""
    if db.comment_processed(comment.comment_id):
        logger.info("Duplicate Facebook comment skipped: %s", comment.comment_id)
        return False

    settings = db.get_all_settings(masked=False)
    if settings.get("ai_master_enabled") != "true":
        return False
    if settings.get("comment_automation_enabled", "true") != "true":
        db.add_webhook_log("messenger", "comment_skipped", 200, "Comment-to-DM automation is OFF")
        return False

    rules = db.list_comment_rules(only_enabled=True)
    matched = match_comment_rule(comment, rules)
    if not matched:
        return False

    page_token = (settings.get("messenger_page_token") or "").strip()
    page_id = (comment.page_id or settings.get("messenger_page_id") or "me").strip()

    public_text = render_template(matched.get("public_reply", ""), comment.sender_name)
    dm_text = render_template(matched.get("private_dm", ""), comment.sender_name)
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
