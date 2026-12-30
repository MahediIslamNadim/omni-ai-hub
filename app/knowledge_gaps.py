"""Automated Knowledge-Gap & Unanswered-Question Detector (v2.12.0).

Continuously scans new inbound customer questions paired with their immediately
following AI replies to discover recurring questions that the Knowledge Base
does not yet cover:
  1. Detects Bengali, Banglish, and English uncertainty/fallback signals in AI
     replies (or exact matches to the configured `fallback_message`).
  2. Tokenizes & fingerprints customer questions (Unicode Bengali + ASCII) to
     cluster similar unanswered inquiries in SQLite (`knowledge_gaps`).
  3. Tracks incremental scan watermarks (`knowledge_gap_meta.last_scanned_msg_id`)
     so messages are never double-counted across timer runs.
  4. Sends a cooldown-protected Bengali Telegram digest when recurring open gaps
     reach `knowledge_gap_min_occurrences` (default 2).
  5. Provides `resolve_knowledge_gap(..., add_to_kb=True)` to convert any open
     gap directly into a verified Knowledge Base entry.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app import database as _db_mod, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("knowledge_gaps_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("knowledge_gap_lookback_days", "7")
_db_mod.DEFAULT_SETTINGS.setdefault("knowledge_gap_min_occurrences", "2")
_db_mod.DEFAULT_SETTINGS.setdefault("knowledge_gap_alert_cooldown_hours", "24")

logger = logging.getLogger("omni_ai_hub.knowledge_gaps")

_TOKEN_RE = re.compile(r"[a-z0-9\u0980-\u09ff]{2,}", re.IGNORECASE)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "are", "you", "your", "have",
        "from", "can", "please", "sir", "vai", "bhai", "apa", "apu", "hello", "hi",
        "ami", "apni", "apnar", "apnader", "ki", "koto", "ache", "ase", "hoy", "hobe",
        "ভাই", "আপু", "স্যার", "হ্যালো", "আসসালামু", "আলাইকুম", "আমি", "আপনার", "আপনাদের",
        "কি", "কী", "আছে", "হবে", "হয়", "একটু", "বলবেন", "জানাবেন", "জানতে", "চাই", "প্লিজ",
    }
)

_UNCERTAIN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(জানা নেই|নিশ্চিত নই|তথ্য নেই|বলতে পারছি না|সঠিক তথ্য|কনফার্ম নই)", re.IGNORECASE),
    re.compile(r"(সরাসরি কল|অ্যাডমিনের সাথে|মানুষের সাথে কথা|প্রতিনিধি.*যোগাযোগ)", re.IGNORECASE),
    re.compile(r"(not sure|don'?t have (that |enough )?info|cannot confirm|no information|contact.*admin|please call)", re.IGNORECASE),
    re.compile(r"(jana nei|nishchit noi|tottho nei|bolte parchi na)", re.IGNORECASE),
)

_TRIVIAL_GREETING_RE = re.compile(
    r"^(hi|hello|hey|ok|okay|thanks|thank you|assalamu alaikum|salam|ধন্যবাদ|ঠিক আছে|ওকে|হ্যালো|সালাম|আসসালামু আলাইকুম)[\s!?.।]*$",
    re.IGNORECASE,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


def _parse_iso(raw: str) -> datetime | None:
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


def _safe_int(val: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(str(val or default).strip())))
    except (TypeError, ValueError):
        return default


def ensure_tables(db: Any) -> None:
    """Idempotently create knowledge_gaps and knowledge_gap_meta tables."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS knowledge_gaps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint TEXT NOT NULL UNIQUE,
                sample_question TEXT NOT NULL,
                sample_ai_reply TEXT NOT NULL DEFAULT '',
                suggested_keywords TEXT NOT NULL DEFAULT '',
                occurrences INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'open',
                last_seen_msg_id INTEGER NOT NULL DEFAULT 0,
                last_seen_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_gaps_status_occ
                ON knowledge_gaps(status, occurrences DESC, last_seen_at DESC);

            CREATE TABLE IF NOT EXISTS knowledge_gap_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def _get_meta(db: Any, key: str, default: str = "") -> str:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM knowledge_gap_meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set_meta(db: Any, key: str, value: str, now_iso: str) -> None:
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO knowledge_gap_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, now_iso),
        )


def extract_keywords(text: str, max_tokens: int = 6) -> list[str]:
    """Extract normalized Bengali/ASCII content keywords from a customer question."""
    raw_tokens = _TOKEN_RE.findall((text or "").lower())
    seen: list[str] = []
    for tok in raw_tokens:
        if tok in _STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.append(tok)
        if len(seen) >= max_tokens:
            break
    return seen


def compute_question_fingerprint(question: str) -> tuple[str, list[str]]:
    """Return a stable cluster fingerprint and extracted keywords for a question."""
    tokens = extract_keywords(question, max_tokens=6)
    canonical = " ".join(sorted(tokens[:4])) if tokens else (question or "").strip().lower()[:60]
    fp = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]
    return fp, tokens


def is_uncertain_ai_reply(ai_reply: str, *, fallback_message: str = "") -> bool:
    """Return True if an AI reply indicates missing knowledge or fallback."""
    reply = (ai_reply or "").strip()
    if not reply:
        return False
    fb = (fallback_message or "").strip()
    if fb and len(fb) >= 12 and fb.lower() in reply.lower():
        return True
    return any(p.search(reply) for p in _UNCERTAIN_PATTERNS)


def list_open_knowledge_gaps(
    db: Any,
    *,
    min_occurrences: int = 1,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """List open knowledge gaps sorted by frequency and recency."""
    ensure_tables(db)
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, fingerprint, sample_question, sample_ai_reply, suggested_keywords,
                   occurrences, status, last_seen_msg_id, last_seen_at, created_at
            FROM knowledge_gaps
            WHERE status = 'open' AND occurrences >= ?
            ORDER BY occurrences DESC, last_seen_at DESC
            LIMIT ?
            """,
            (max(1, int(min_occurrences)), max(1, min(100, int(limit)))),
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_knowledge_gap(
    db: Any,
    gap_id: int,
    *,
    add_to_kb: bool = False,
    title: str = "",
    answer: str = "",
    category: str = "Auto-Learned",
    status: str = "resolved",
) -> dict[str, Any] | None:
    """Mark a knowledge gap resolved/dismissed and optionally publish it to Knowledge Base."""
    ensure_tables(db)
    target_status = status if status in ("resolved", "dismissed") else "resolved"
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM knowledge_gaps WHERE id = ?",
            (int(gap_id),),
        ).fetchone()
        if not row:
            return None
        gap = dict(row)
        conn.execute(
            "UPDATE knowledge_gaps SET status = ? WHERE id = ?",
            (target_status, int(gap_id)),
        )

    kb_entry = None
    if add_to_kb and (answer or "").strip():
        kb_title = (title or gap["sample_question"])[:120].strip()
        kb_entry = db.create_kb(
            title=kb_title,
            category=(category or "Auto-Learned").strip(),
            keywords=gap.get("suggested_keywords") or "",
            content=answer.strip(),
            enabled=True,
        )

    gap["status"] = target_status
    return {"gap": gap, "kb_entry": kb_entry}


def _format_gap_alert(business_name: str, gaps: list[dict[str, Any]]) -> str:
    lines = [
        f"🧠 [KNOWLEDGE GAP REPORT] {business_name or 'OmniAI Hub'}",
        f"AI-এর Knowledge Base-এ না থাকায় নিচের {len(gaps)}টি প্রশ্ন বারবার অসম্পূর্ণ থেকেছে:",
        "",
    ]
    for idx, g in enumerate(gaps[:8], start=1):
        q = (g["sample_question"] or "")[:110]
        kw = g.get("suggested_keywords") or "-"
        lines.append(f"{idx}. ({g['occurrences']} বার) \"{q}\"\n   প্রস্তাবিত কীওয়ার্ড: {kw}")
    lines.append("\nড্যাশবোর্ডের Knowledge Base ট্যাবে এই উত্তরগুলো যোগ করলে AI আরও নির্ভুল রিপ্লাই দিতে পারবে।")
    return "\n".join(lines)


async def scan_and_alert_knowledge_gaps(
    db: Any,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Incrementally scan new customer->AI pairs for knowledge gaps and alert Admin if due."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("knowledge_gaps_enabled", "true") == "false":
        return {
            "enabled": False,
            "scanned_messages": 0,
            "gaps_recorded": 0,
            "open_recurring_gaps": 0,
            "telegram_sent": False,
        }

    now = now_utc or _utc_now()
    now_iso = _utc_iso(now)
    lookback_days = _safe_int(settings.get("knowledge_gap_lookback_days"), 7, 1, 90)
    min_occ = _safe_int(settings.get("knowledge_gap_min_occurrences"), 2, 1, 50)
    cooldown_hours = _safe_int(settings.get("knowledge_gap_alert_cooldown_hours"), 24, 1, 168)
    fallback_msg = settings.get("fallback_message") or ""

    last_scanned_id = _safe_int(_get_meta(db, "last_scanned_msg_id", "0"), 0, 0, 10**12)
    since_iso = (now - timedelta(days=lookback_days)).isoformat(timespec="seconds")

    with db.connect() as conn:
        inbound_rows = conn.execute(
            """
            SELECT id, contact_id, content, created_at
            FROM messages
            WHERE id > ?
              AND direction = 'inbound'
              AND sender_type = 'customer'
              AND created_at >= ?
            ORDER BY id ASC
            LIMIT 300
            """,
            (last_scanned_id, since_iso),
        ).fetchall()

    max_seen_id = last_scanned_id
    gaps_recorded = 0

    for row in inbound_rows:
        msg_id = int(row["id"])
        cid = int(row["contact_id"])
        question = str(row["content"] or "").strip()
        if msg_id > max_seen_id:
            max_seen_id = msg_id

        if len(question) < 6 or _TRIVIAL_GREETING_RE.match(question):
            continue

        with db.connect() as conn:
            next_reply = conn.execute(
                """
                SELECT id, sender_type, content
                FROM messages
                WHERE contact_id = ? AND id > ? AND direction = 'outbound'
                ORDER BY id ASC
                LIMIT 1
                """,
                (cid, msg_id),
            ).fetchone()

        if next_reply is None:
            continue
        if str(next_reply["sender_type"] or "") != "ai":
            continue

        ai_text = str(next_reply["content"] or "").strip()
        if not is_uncertain_ai_reply(ai_text, fallback_message=fallback_msg):
            continue

        fp, tokens = compute_question_fingerprint(question)
        kw_str = ", ".join(tokens)
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_gaps (
                    fingerprint, sample_question, sample_ai_reply, suggested_keywords,
                    occurrences, status, last_seen_msg_id, last_seen_at, created_at
                )
                VALUES (?, ?, ?, ?, 1, 'open', ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    occurrences = knowledge_gaps.occurrences + 1,
                    sample_ai_reply = excluded.sample_ai_reply,
                    last_seen_msg_id = excluded.last_seen_msg_id,
                    last_seen_at = excluded.last_seen_at,
                    status = CASE WHEN knowledge_gaps.status = 'dismissed' THEN 'dismissed' ELSE 'open' END
                """,
                (fp, question[:300], ai_text[:300], kw_str, msg_id, now_iso, now_iso),
            )
        gaps_recorded += 1

    if max_seen_id > last_scanned_id:
        _set_meta(db, "last_scanned_msg_id", str(max_seen_id), now_iso)

    recurring = list_open_knowledge_gaps(db, min_occurrences=min_occ, limit=10)
    telegram_sent = False

    if recurring:
        last_alert_raw = _get_meta(db, "last_alerted_at", "")
        last_alert_dt = _parse_iso(last_alert_raw)
        within_cooldown = (
            last_alert_dt is not None
            and (now - last_alert_dt) < timedelta(hours=cooldown_hours)
        )
        bot_token = (settings.get("telegram_bot_token") or "").strip()
        chat_id = (settings.get("telegram_chat_id") or "").strip()

        if not within_cooldown and bot_token and chat_id:
            alert_text = _format_gap_alert(settings.get("business_name") or "OmniAI Hub", recurring)
            try:
                await telegram_client.send_telegram_alert(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text=alert_text,
                )
                _set_meta(db, "last_alerted_at", now_iso, now_iso)
                telegram_sent = True
            except Exception as exc:
                logger.warning("Knowledge-gap Telegram alert failed: %s", exc)

    return {
        "enabled": True,
        "scanned_messages": len(inbound_rows),
        "gaps_recorded": gaps_recorded,
        "open_recurring_gaps": len(recurring),
        "telegram_sent": telegram_sent,
    }
