"""Human-Handoff / AI-Paused Backlog Auditor & Safe Stale-Chat Auto-Resume Engine (v2.26.18).

Detects two costly operational blind spots in WhatsApp/Messenger AI deployments:
1. Unanswered Human-Handoff Queue: `ai_paused = 1` contacts whose latest inbound
   message has gone unanswered by staff past SLA thresholds (`waiting_warn_hours` / `waiting_fail_hours`).
2. Forgotten / Stale Paused Chats: `ai_paused = 1` contacts with no activity for
   `stale_resume_hours` (default 72h) where staff resolved the chat outside the dashboard
   and forgot to re-enable AI — silently leaving returning customers without replies.

Protects contacts tagged with `vip`, `blocked`, `spam`, `do_not_ai`, or `permanent_pause`
so auto-resume never overrides deliberate permanent manual control.
Masks all customer external IDs / phone numbers to prevent PII leakage in audit logs.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

_PROTECTED_TAGS: Set[str] = {
    "vip",
    "blocked",
    "spam",
    "do_not_ai",
    "permanent_pause",
    "manual_only",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def mask_external_id(raw: Optional[str]) -> str:
    """Mask phone numbers / PSIDs so customer PII never leaks into logs or telemetry."""
    text = str(raw or "").strip()
    if not text:
        return "***"
    if len(text) <= 6:
        return text[:1] + "***" + text[-1:]
    return text[:3] + "****" + text[-4:]


def _extract_tags(raw_tags: Optional[str]) -> Set[str]:
    if not raw_tags:
        return set()
    return {t.strip().lower() for t in str(raw_tags).split(",") if t.strip()}


def _is_protected(raw_tags: Optional[str]) -> bool:
    return bool(_extract_tags(raw_tags) & _PROTECTED_TAGS)


def audit_handoff_backlog(
    db: Any,
    *,
    waiting_warn_hours: float = 2.0,
    waiting_fail_hours: float = 12.0,
    stale_resume_hours: float = 72.0,
    warn_paused_total: int = 10,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Audit all AI-paused contacts for unanswered handoffs and stale forgotten pauses."""
    now = now_utc or _utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    with db.connect() as conn:
        paused_rows = conn.execute(
            """
            SELECT
                c.id,
                c.platform,
                c.external_id,
                c.tags,
                c.last_message_at,
                (
                    SELECT MAX(m.created_at)
                    FROM messages m
                    WHERE m.contact_id = c.id AND m.direction = 'inbound'
                ) AS last_inbound_at,
                (
                    SELECT MAX(m.created_at)
                    FROM messages m
                    WHERE m.contact_id = c.id
                      AND m.direction = 'outbound'
                      AND m.sender_type IN ('human', 'admin', 'agent')
                ) AS last_human_reply_at
            FROM contacts c
            WHERE c.ai_paused = 1
            ORDER BY c.last_message_at ASC
            """
        ).fetchall()

    total_paused = len(paused_rows)
    waiting_warn: List[Dict[str, Any]] = []
    waiting_critical: List[Dict[str, Any]] = []
    stale_resumable: List[Dict[str, Any]] = []
    protected_count = 0

    for row in paused_rows:
        cid = int(row["id"])
        platform = str(row["platform"] or "unknown")
        masked_id = mask_external_id(row["external_id"])
        protected = _is_protected(row["tags"])
        if protected:
            protected_count += 1

        last_in_dt = _parse_utc(row["last_inbound_at"])
        last_human_dt = _parse_utc(row["last_human_reply_at"])
        last_msg_dt = _parse_utc(row["last_message_at"]) or last_in_dt

        is_waiting = bool(
            last_in_dt is not None
            and (last_human_dt is None or last_in_dt > last_human_dt)
        )

        if is_waiting and last_in_dt is not None:
            wait_hours = round(max(0.0, (now - last_in_dt).total_seconds() / 3600.0), 1)
            entry = {
                "contact_id": cid,
                "platform": platform,
                "masked_id": masked_id,
                "wait_hours": wait_hours,
                "protected": protected,
            }
            if wait_hours >= waiting_fail_hours:
                waiting_critical.append(entry)
            elif wait_hours >= waiting_warn_hours:
                waiting_warn.append(entry)
        elif not protected and last_msg_dt is not None:
            idle_hours = round(max(0.0, (now - last_msg_dt).total_seconds() / 3600.0), 1)
            if idle_hours >= stale_resume_hours:
                stale_resumable.append(
                    {
                        "contact_id": cid,
                        "platform": platform,
                        "masked_id": masked_id,
                        "idle_hours": idle_hours,
                    }
                )

    issues: List[str] = []
    recommendations: List[str] = []
    status = "ok"

    if waiting_critical:
        status = "fail"
        issues.append(
            f"{len(waiting_critical)} AI-paused customer(s) waiting >={waiting_fail_hours:g}h for human reply."
        )
        recommendations.append(
            "Respond immediately in Inbox or Telegram handoff queue, then unpause AI once resolved."
        )
    elif waiting_warn:
        status = "warn"
        issues.append(
            f"{len(waiting_warn)} AI-paused customer(s) waiting >={waiting_warn_hours:g}h for human reply."
        )
        recommendations.append(
            "Review active human-handoff chats in the Inbox to keep response SLA fast."
        )

    if len(stale_resumable) >= 5:
        if status == "ok":
            status = "warn"
        issues.append(
            f"{len(stale_resumable)} stale paused chat(s) idle >={stale_resume_hours:g}h eligible for safe AI auto-resume."
        )
        recommendations.append(
            "Run `python3 scripts/vps_handoff_audit.py --resume-stale` to safely unpause forgotten chats."
        )

    if total_paused >= warn_paused_total and not issues:
        status = "warn"
        issues.append(
            f"{total_paused} total chats currently AI-paused (threshold: {warn_paused_total})."
        )
        recommendations.append(
            "Audit paused chats via `scripts/vps_handoff_audit.py` to prevent silent missed replies."
        )

    summary = (
        f"Handoff backlog healthy ({total_paused} AI-paused, {len(waiting_critical)} critical waiting, "
        f"{len(waiting_warn)} warn waiting, {len(stale_resumable)} stale resumable, {protected_count} protected)."
        if not issues
        else "; ".join(issues)
    )

    return {
        "status": status,
        "summary": summary,
        "metrics": {
            "total_paused": total_paused,
            "waiting_critical_count": len(waiting_critical),
            "waiting_warn_count": len(waiting_warn),
            "stale_resumable_count": len(stale_resumable),
            "protected_paused_count": protected_count,
        },
        "waiting_critical": waiting_critical[:10],
        "waiting_warn": waiting_warn[:10],
        "stale_resumable": stale_resumable[:20],
        "issues": issues,
        "recommendations": recommendations,
    }


def resume_stale_paused_chats(
    db: Any,
    *,
    stale_hours: float = 72.0,
    contact_id: Optional[int] = None,
    dry_run: bool = False,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Safely unpause (`ai_paused = 0`) stale non-protected chats or an explicit contact_id."""
    resumed_ids: List[int] = []
    skipped_protected: List[int] = []

    if contact_id is not None:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT id, ai_paused, tags FROM contacts WHERE id = ?",
                (int(contact_id),),
            ).fetchone()
            if row and int(row["ai_paused"] or 0) == 1:
                if _is_protected(row["tags"]):
                    skipped_protected.append(int(row["id"]))
                else:
                    resumed_ids.append(int(row["id"]))
                    if not dry_run:
                        conn.execute(
                            "UPDATE contacts SET ai_paused = 0 WHERE id = ?",
                            (int(row["id"]),),
                        )
    else:
        audit = audit_handoff_backlog(
            db,
            stale_resume_hours=stale_hours,
            now_utc=now_utc,
        )
        resumed_ids = [int(item["contact_id"]) for item in audit["stale_resumable"]]
        if resumed_ids and not dry_run:
            placeholders = ",".join("?" for _ in resumed_ids)
            with db.connect() as conn:
                conn.execute(
                    f"UPDATE contacts SET ai_paused = 0 WHERE id IN ({placeholders})",
                    (*resumed_ids,),
                )

    return {
        "dry_run": bool(dry_run),
        "resumed_count": len(resumed_ids),
        "resumed_contact_ids": resumed_ids,
        "skipped_protected_ids": skipped_protected,
    }
