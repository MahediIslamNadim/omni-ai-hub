"""Safe Segmented Patient/Customer Broadcast & Announcement Engine (v2.15.0).

Allows Admins to send targeted Bengali/English announcements (e.g., Eid holiday
clinic hours, special camp schedules, doctor timing updates) to segmented
WhatsApp and Facebook Messenger contacts with strict anti-spam guardrails:
  1. Audience segmentation (`all_active`, `whatsapp`, `messenger`,
     `confirmed_leads`, `new_leads`, `completed_leads`, `tag:<name>`).
  2. Automatic opt-out tag protection (`opt-out`, `optout`, `unsubscribe`,
     `dnd`, `stop`, `বন্ধ`) and default skipping of `ai_paused=1` chats.
  3. Quiet-night hours guard (default 22:00–08:00 Asia/Dhaka) so customers
     are never disturbed late at night unless explicitly overridden.
  4. Safe `{name}` personalization (no Python format-string injection), hard
     per-campaign recipient cap (default 50, max 200), and idempotent
     per-recipient SQLite tracking (`broadcast_campaigns`, `broadcast_recipients`).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app import followup_engine, meta_client

logger = logging.getLogger("omni_ai_hub.broadcast_engine")

STATIC_SEGMENTS: frozenset[str] = frozenset(
    {
        "all_active",
        "whatsapp",
        "messenger",
        "confirmed_leads",
        "new_leads",
        "completed_leads",
    }
)

OPT_OUT_TAGS: frozenset[str] = frozenset(
    {"opt-out", "optout", "unsubscribe", "dnd", "stop", "বন্ধ"}
)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def ensure_tables(db: Any) -> None:
    """Idempotently create broadcast_campaigns and broadcast_recipients tables."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS broadcast_campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                segment TEXT NOT NULL,
                message_template TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'completed',
                total_matched INTEGER NOT NULL DEFAULT 0,
                sent_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                created_by TEXT NOT NULL DEFAULT 'admin',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS broadcast_recipients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER NOT NULL,
                contact_id INTEGER NOT NULL,
                platform TEXT NOT NULL,
                external_id TEXT NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                error_detail TEXT NOT NULL DEFAULT '',
                sent_at TEXT NOT NULL,
                UNIQUE(campaign_id, contact_id)
            );
            CREATE INDEX IF NOT EXISTS idx_broadcast_recipients_campaign
                ON broadcast_recipients(campaign_id, status);
            """
        )


def _parse_tags(raw_tags: str) -> set[str]:
    return {t.strip().lower() for t in (raw_tags or "").split(",") if t.strip()}


def _is_opted_out(contact: dict[str, Any]) -> bool:
    return bool(_parse_tags(str(contact.get("tags") or "")) & OPT_OUT_TAGS)


def render_broadcast_message(template: str, contact: dict[str, Any]) -> str:
    """Safely render `{name}` placeholder without exposing Python str.format() injection."""
    display_name = str(contact.get("display_name") or "").strip() or "সম্মানিত গ্রাহক"
    return (template or "").strip().replace("{name}", display_name)


def validate_segment(segment: str) -> str:
    """Normalize and validate segment selector."""
    seg = (segment or "all_active").strip().lower()
    if seg in STATIC_SEGMENTS:
        return seg
    if seg.startswith("tag:") and len(seg) > 4:
        return seg
    raise ValueError(
        "Invalid segment. Use one of: all_active, whatsapp, messenger, "
        "confirmed_leads, new_leads, completed_leads, or tag:<tag_name>."
    )


def select_audience(
    db: Any,
    *,
    segment: str = "all_active",
    include_paused: bool = False,
    max_recipients: int = 50,
) -> dict[str, Any]:
    """Select eligible contacts for a broadcast segment with opt-out and pause filtering."""
    norm_seg = validate_segment(segment)
    safe_cap = max(1, min(200, int(max_recipients or 50)))

    with db.connect() as conn:
        if norm_seg in ("confirmed_leads", "new_leads", "completed_leads"):
            lead_status = norm_seg.replace("_leads", "")
            rows = conn.execute(
                """
                SELECT DISTINCT c.id, c.platform, c.external_id, c.display_name, c.tags, c.ai_paused
                FROM contacts c
                INNER JOIN leads l ON l.contact_id = c.id
                WHERE l.status = ?
                ORDER BY c.id DESC
                """,
                (lead_status,),
            ).fetchall()
        elif norm_seg in ("whatsapp", "messenger"):
            rows = conn.execute(
                """
                SELECT id, platform, external_id, display_name, tags, ai_paused
                FROM contacts
                WHERE platform = ?
                ORDER BY id DESC
                """,
                (norm_seg,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, platform, external_id, display_name, tags, ai_paused
                FROM contacts
                ORDER BY id DESC
                """
            ).fetchall()

    tag_filter = norm_seg[4:].strip().lower() if norm_seg.startswith("tag:") else ""
    eligible: list[dict[str, Any]] = []
    skipped_opt_out = 0
    skipped_paused = 0

    for row in rows:
        c = dict(row)
        if tag_filter and tag_filter not in _parse_tags(str(c.get("tags") or "")):
            continue
        if _is_opted_out(c):
            skipped_opt_out += 1
            continue
        if not include_paused and bool(c.get("ai_paused")):
            skipped_paused += 1
            continue
        eligible.append(c)
        if len(eligible) >= safe_cap:
            break

    return {
        "segment": norm_seg,
        "recipients": eligible,
        "matched_count": len(eligible),
        "skipped_opt_out": skipped_opt_out,
        "skipped_paused": skipped_paused,
    }


def preview_broadcast_audience(
    db: Any,
    *,
    segment: str,
    message_template: str,
    include_paused: bool = False,
    max_recipients: int = 50,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Dry-run preview returning matched audience count, quiet-hours flag, and sample messages."""
    text = (message_template or "").strip()
    if len(text) < 3:
        raise ValueError("Broadcast message must be at least 3 characters.")
    aud = select_audience(
        db,
        segment=segment,
        include_paused=include_paused,
        max_recipients=max_recipients,
    )
    settings = db.get_all_settings(masked=True)
    tz_name = settings.get("business_timezone") or followup_engine.DEFAULT_TIMEZONE
    quiet_now = followup_engine.is_quiet_hours(now_utc, tz_name)

    samples = [
        {
            "contact_id": c["id"],
            "display_name": c.get("display_name") or "",
            "platform": c["platform"],
            "rendered_message": render_broadcast_message(text, c),
        }
        for c in aud["recipients"][:5]
    ]
    return {
        "segment": aud["segment"],
        "matched_count": aud["matched_count"],
        "skipped_opt_out": aud["skipped_opt_out"],
        "skipped_paused": aud["skipped_paused"],
        "quiet_hours_active": quiet_now,
        "samples": samples,
    }


async def dispatch_broadcast_campaign(
    db: Any,
    *,
    title: str,
    segment: str,
    message_template: str,
    created_by: str = "admin",
    include_paused: bool = False,
    max_recipients: int = 50,
    ignore_quiet_hours: bool = False,
    realtime: Any = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Create and execute a targeted broadcast campaign with full audit logging."""
    ensure_tables(db)
    clean_title = (title or "").strip()[:120]
    clean_template = (message_template or "").strip()
    if len(clean_title) < 2:
        raise ValueError("Campaign title must be at least 2 characters.")
    if len(clean_template) < 3:
        raise ValueError("Broadcast message must be at least 3 characters.")

    aud = select_audience(
        db,
        segment=segment,
        include_paused=include_paused,
        max_recipients=max_recipients,
    )
    settings = db.get_all_settings(masked=False)
    tz_name = settings.get("business_timezone") or followup_engine.DEFAULT_TIMEZONE
    now_iso = _utc_iso(now_utc)
    skipped_total = aud["skipped_opt_out"] + aud["skipped_paused"]

    if not ignore_quiet_hours and followup_engine.is_quiet_hours(now_utc, tz_name):
        with db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO broadcast_campaigns (
                    title, segment, message_template, status,
                    total_matched, sent_count, failed_count, skipped_count,
                    created_by, created_at
                )
                VALUES (?, ?, ?, 'deferred_quiet_hours', ?, 0, 0, ?, ?, ?)
                """,
                (
                    clean_title,
                    aud["segment"],
                    clean_template,
                    aud["matched_count"],
                    skipped_total,
                    created_by,
                    now_iso,
                ),
            )
            campaign_id = int(cur.lastrowid)
        return {
            "campaign_id": campaign_id,
            "title": clean_title,
            "segment": aud["segment"],
            "status": "deferred_quiet_hours",
            "total_matched": aud["matched_count"],
            "sent_count": 0,
            "failed_count": 0,
            "skipped_count": skipped_total,
        }

    recipients = aud["recipients"]
    initial_status = "empty" if not recipients else "sending"
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO broadcast_campaigns (
                title, segment, message_template, status,
                total_matched, sent_count, failed_count, skipped_count,
                created_by, created_at
            )
            VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            (
                clean_title,
                aud["segment"],
                clean_template,
                initial_status,
                len(recipients),
                skipped_total,
                created_by,
                now_iso,
            ),
        )
        campaign_id = int(cur.lastrowid)

    if not recipients:
        return {
            "campaign_id": campaign_id,
            "title": clean_title,
            "segment": aud["segment"],
            "status": "empty",
            "total_matched": 0,
            "sent_count": 0,
            "failed_count": 0,
            "skipped_count": skipped_total,
        }

    sent_count = 0
    failed_count = 0

    for contact in recipients:
        rendered = render_broadcast_message(clean_template, contact)
        platform = str(contact["platform"])
        ext_id = str(contact["external_id"])
        cid = int(contact["id"])
        dname = str(contact.get("display_name") or "")
        try:
            if platform == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=ext_id,
                    text=rendered,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=ext_id,
                    text=rendered,
                )

            rec_msg = db.record_message(
                contact_id=cid,
                platform=platform,
                direction="outbound",
                sender_type="human",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=rendered,
                status="sent",
            )
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO broadcast_recipients (
                        campaign_id, contact_id, platform, external_id,
                        display_name, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'sent', '', ?)
                    """,
                    (campaign_id, cid, platform, ext_id, dname, _utc_iso(now_utc)),
                )
            if realtime is not None:
                await realtime.broadcast("message_sent", {"contact_id": cid, "message": rec_msg})
            sent_count += 1
        except Exception as exc:
            logger.warning("Broadcast #%s to contact #%s failed: %s", campaign_id, cid, exc)
            with db.connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO broadcast_recipients (
                        campaign_id, contact_id, platform, external_id,
                        display_name, status, error_detail, sent_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'failed', ?, ?)
                    """,
                    (campaign_id, cid, platform, ext_id, dname, str(exc)[:240], _utc_iso(now_utc)),
                )
            failed_count += 1

    final_status = "completed" if failed_count == 0 else ("partial" if sent_count > 0 else "failed")
    with db.connect() as conn:
        conn.execute(
            """
            UPDATE broadcast_campaigns
            SET status = ?, sent_count = ?, failed_count = ?
            WHERE id = ?
            """,
            (final_status, sent_count, failed_count, campaign_id),
        )

    db.add_webhook_log(
        "system",
        "broadcast_campaign_sent",
        200 if sent_count > 0 else 502,
        f"Campaign #{campaign_id} '{clean_title}' [{aud['segment']}]: sent={sent_count}, failed={failed_count}, skipped={skipped_total}",
    )

    return {
        "campaign_id": campaign_id,
        "title": clean_title,
        "segment": aud["segment"],
        "status": final_status,
        "total_matched": len(recipients),
        "sent_count": sent_count,
        "failed_count": failed_count,
        "skipped_count": skipped_total,
    }


def list_broadcast_campaigns(db: Any, *, limit: int = 25) -> list[dict[str, Any]]:
    """Return recent broadcast campaigns ordered newest-first."""
    ensure_tables(db)
    safe_limit = max(1, min(100, int(limit or 25)))
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, title, segment, message_template, status,
                   total_matched, sent_count, failed_count, skipped_count,
                   created_by, created_at
            FROM broadcast_campaigns
            ORDER BY id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]
