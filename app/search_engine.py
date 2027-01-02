"""Global unified CRM & Knowledge Base search engine (v2.26.42).

Provides fast, parameterized SQLite search across Contacts, Leads/Orders,
Knowledge Base entries, Saved Canned Replies, and Message History for the
Web UI Command Palette (Ctrl+K / Cmd+K) and ``GET /api/search`` endpoint.
"""

from __future__ import annotations

import re
from typing import Any

from app.database import Database

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 120
DEFAULT_LIMIT = 5
MAX_LIMIT = 15


def _escape_like(term: str) -> str:
    """Escape SQLite LIKE wildcards (%, _, \\) for safe literal matching."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_snippet(text: str, query: str, max_len: int = 110) -> str:
    """Return a single-line preview centered around the first match of ``query``."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean

    lower_text = clean.lower()
    lower_q = query.lower()
    idx = lower_text.find(lower_q)
    if idx < 0:
        return clean[: max_len - 1].rstrip() + "…"

    half = max(16, (max_len - len(query)) // 2)
    start = max(0, idx - half)
    end = min(len(clean), start + max_len)
    if end - start < max_len and start > 0:
        start = max(0, end - max_len)

    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    body = clean[start:end].strip()
    return f"{prefix}{body}{suffix}"


def _empty_payload(query: str) -> dict[str, Any]:
    return {
        "query": query,
        "min_length": MIN_QUERY_LENGTH,
        "total": 0,
        "counts": {
            "contacts": 0,
            "leads": 0,
            "kb": 0,
            "canned_replies": 0,
            "messages": 0,
        },
        "results": {
            "contacts": [],
            "leads": [],
            "kb": [],
            "canned_replies": [],
            "messages": [],
        },
    }


def unified_search(
    db: Database,
    query: str,
    *,
    limit: int = DEFAULT_LIMIT,
    include_messages: bool = True,
) -> dict[str, Any]:
    """Search Contacts, Leads, KB, Canned Replies, and Messages in one pass."""
    normalized = re.sub(r"\s+", " ", str(query or "")).strip()[:MAX_QUERY_LENGTH]
    if len(normalized) < MIN_QUERY_LENGTH:
        return _empty_payload(normalized)

    bounded = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    like_pattern = f"%{_escape_like(normalized)}%"
    shortcut_term = normalized.lstrip("/")
    shortcut_pattern = f"%{_escape_like(shortcut_term)}%" if shortcut_term else like_pattern

    contacts: list[dict[str, Any]] = []
    leads: list[dict[str, Any]] = []
    kb_items: list[dict[str, Any]] = []
    canned: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []

    with db.connect() as conn:
        # 1. Contacts (name, external_id/phone, tags, notes)
        contact_rows = conn.execute(
            """
            SELECT c.id, c.platform, c.external_id, c.display_name, c.ai_paused,
                   c.tags, c.notes, c.last_message_at,
                   (SELECT m.content FROM messages m WHERE m.contact_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM contacts c
            WHERE c.display_name LIKE ? ESCAPE '\\'
               OR c.external_id LIKE ? ESCAPE '\\'
               OR c.tags LIKE ? ESCAPE '\\'
               OR c.notes LIKE ? ESCAPE '\\'
            ORDER BY c.last_message_at DESC, c.id DESC
            LIMIT ?
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, bounded),
        ).fetchall()
        for r in contact_rows:
            contacts.append(
                {
                    "id": int(r["id"]),
                    "platform": str(r["platform"] or ""),
                    "external_id": str(r["external_id"] or ""),
                    "display_name": str(r["display_name"] or r["external_id"] or ""),
                    "ai_paused": bool(r["ai_paused"]),
                    "tags": str(r["tags"] or ""),
                    "last_message_at": str(r["last_message_at"] or ""),
                    "last_message_preview": _extract_snippet(r["last_message"] or "", normalized, max_len=90),
                }
            )

        # 2. Leads / Orders
        lead_rows = conn.execute(
            """
            SELECT id, contact_id, platform, customer_name, phone, address,
                   product, status, lead_type, notes, created_at
            FROM leads
            WHERE customer_name LIKE ? ESCAPE '\\'
               OR phone LIKE ? ESCAPE '\\'
               OR product LIKE ? ESCAPE '\\'
               OR address LIKE ? ESCAPE '\\'
               OR notes LIKE ? ESCAPE '\\'
            ORDER BY id DESC
            LIMIT ?
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, like_pattern, bounded),
        ).fetchall()
        for r in lead_rows:
            leads.append(
                {
                    "id": int(r["id"]),
                    "contact_id": int(r["contact_id"]) if r["contact_id"] is not None else None,
                    "platform": str(r["platform"] or ""),
                    "customer_name": str(r["customer_name"] or ""),
                    "phone": str(r["phone"] or ""),
                    "address": str(r["address"] or ""),
                    "product": str(r["product"] or ""),
                    "status": str(r["status"] or "new"),
                    "lead_type": str(r["lead_type"] or "lead"),
                    "created_at": str(r["created_at"] or ""),
                }
            )

        # 3. Knowledge Base
        kb_rows = conn.execute(
            """
            SELECT id, title, category, keywords, content, enabled
            FROM knowledge_base
            WHERE title LIKE ? ESCAPE '\\'
               OR category LIKE ? ESCAPE '\\'
               OR keywords LIKE ? ESCAPE '\\'
               OR content LIKE ? ESCAPE '\\'
            ORDER BY enabled DESC, updated_at DESC, id DESC
            LIMIT ?
            """,
            (like_pattern, like_pattern, like_pattern, like_pattern, bounded),
        ).fetchall()
        for r in kb_rows:
            kb_items.append(
                {
                    "id": int(r["id"]),
                    "title": str(r["title"] or ""),
                    "category": str(r["category"] or "General"),
                    "keywords": str(r["keywords"] or ""),
                    "enabled": bool(r["enabled"]),
                    "snippet": _extract_snippet(r["content"] or "", normalized, max_len=110),
                }
            )

        # 4. Saved Quick Replies (Canned Responses)
        canned_rows = conn.execute(
            """
            SELECT id, shortcut, title, content, category, usage_count
            FROM canned_replies
            WHERE shortcut LIKE ? ESCAPE '\\'
               OR title LIKE ? ESCAPE '\\'
               OR content LIKE ? ESCAPE '\\'
               OR category LIKE ? ESCAPE '\\'
            ORDER BY usage_count DESC, id DESC
            LIMIT ?
            """,
            (shortcut_pattern, like_pattern, like_pattern, like_pattern, bounded),
        ).fetchall()
        for r in canned_rows:
            canned.append(
                {
                    "id": int(r["id"]),
                    "shortcut": str(r["shortcut"] or ""),
                    "title": str(r["title"] or ""),
                    "category": str(r["category"] or "General"),
                    "content": str(r["content"] or ""),
                    "preview": _extract_snippet(r["content"] or "", normalized, max_len=90),
                    "usage_count": int(r["usage_count"] or 0),
                }
            )

        # 5. Message History (optional)
        if include_messages:
            msg_rows = conn.execute(
                """
                SELECT m.id, m.contact_id, m.platform, m.sender_type, m.status,
                       m.content, m.created_at,
                       c.display_name, c.external_id
                FROM messages m
                JOIN contacts c ON c.id = m.contact_id
                WHERE m.content LIKE ? ESCAPE '\\'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (like_pattern, bounded),
            ).fetchall()
            for r in msg_rows:
                messages.append(
                    {
                        "id": int(r["id"]),
                        "contact_id": int(r["contact_id"]),
                        "contact_name": str(r["display_name"] or r["external_id"] or ""),
                        "external_id": str(r["external_id"] or ""),
                        "platform": str(r["platform"] or ""),
                        "sender_type": str(r["sender_type"] or ""),
                        "status": str(r["status"] or ""),
                        "snippet": _extract_snippet(r["content"] or "", normalized, max_len=110),
                        "created_at": str(r["created_at"] or ""),
                    }
                )

    counts = {
        "contacts": len(contacts),
        "leads": len(leads),
        "kb": len(kb_items),
        "canned_replies": len(canned),
        "messages": len(messages),
    }
    return {
        "query": normalized,
        "min_length": MIN_QUERY_LENGTH,
        "total": sum(counts.values()),
        "counts": counts,
        "results": {
            "contacts": contacts,
            "leads": leads,
            "kb": kb_items,
            "canned_replies": canned,
            "messages": messages,
        },
    }
