"""Self-improving 3-tier adaptive memory & Admin-reply learning engine for OmniAI Hub.

Automatically traces every Admin/Human reply (from Web UI Inbox or WhatsApp phone
via QR Bridge) and every customer interaction to:
  1. Lock Admin-quoted prices, offers, and appointment commitments per customer
     so the AI never contradicts what the Admin promised.
  2. Persist lifetime per-contact facts and key takeaways in SQLite beyond the
     verbatim chat window.
  3. Build a continuously improving global Admin Q&A & Communication Style bank
     so the AI learns Nadim's real phrasing, pricing, and answers day by day.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("omni_ai_hub.adaptive_memory")

_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# Price / fee patterns (Bengali + English + currency symbols)
_PRICE_PATTERNS = (
    re.compile(r"(?:৳|BDT|Tk\.?|টাকা)\s*(\d[\d,]{1,6})", re.IGNORECASE),
    re.compile(r"(\d[\d,]{1,6})\s*(?:টাকা|tk\.?|taka|bdt|৳)", re.IGNORECASE),
    re.compile(r"(?:ফি|খরচ|দাম|চার্জ|প্যাকেজ|ডিসকাউন্ট|fee|cost|price|charge|discount)\s*[:=\-ঃ]?\s*(?:৳|tk\.?)?\s*(\d[\d,]{1,6})", re.IGNORECASE),
)

_SCHEDULE_COMMIT_RE = re.compile(
    r"(?:আগামীকাল|আজকে|পরশু|শুক্রবার|শনিবার|রবিবার|সোমবার|মঙ্গলবার|বুধবার|বৃহস্পতিবার|"
    r"সকাল|দুপুর|বিকাল|সন্ধ্যা|রাত|"
    r"today|tomorrow|friday|saturday|sunday|monday|tuesday|wednesday|thursday|"
    r"\d{1,2}\s*(?:টা|am|pm))",
    re.IGNORECASE,
)

_COMMITMENT_HINTS = (
    "কনফার্ম", "বুক", "সিরিয়াল", "সিরিয়াল", "ডিসকাউন্ট", "ছাড়", "ছাড়", "রাখব", "রাখবো",
    "দিবেন", "দিলে হবে", "আসবেন", "চলে আসবেন", "ঠিক আছে", "করে দেব", "করে দিব",
    "confirm", "booked", "discount", "offer", "slot", "appointment", "price", "fee",
)

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "pricing": ("দাম", "কত", "ফি", "খরচ", "টাকা", "ডিসকাউন্ট", "ছাড়", "price", "cost", "fee", "koto", "dam", "taka", "tk"),
    "location": ("ঠিকানা", "কোথায়", "কোথায়", "লোকেশন", "কাটখাল", "মিঠামইন", "কিশোরগঞ্জ", "address", "location", "kothay", "map"),
    "booking": ("সিরিয়াল", "সিরিয়াল", "বুক", "বুকিং", "সময়", "সময়", "কবে", "শুক্রবার", "appointment", "book", "serial", "slot", "kobe"),
    "procedure": ("ডিভাইস", "সেলাই", "ব্যাথা", "ব্যথা", "সময় লাগে", "কতক্ষণ", "নিরাপদ", "পদ্ধতি", "device", "pain", "time", "safe", "cosmetic"),
    "post_op": ("রক্ত", "ফুলে", "ওষুধ", "ঔষধ", "ড্রেসিং", "গোসল", "রিং", "পড়ে যাবে", "ring", "medicine", "bath", "swelling"),
}

_STOPWORDS = {
    "আমি", "আপনি", "আমার", "আপনার", "এটা", "ওটা", "কি", "কী", "না", "হ্যাঁ", "জি", "ভাই", "ভাইয়া",
    "স্যার", "একটু", "প্লিজ", "ধন্যবাদ", "আছে", "হবে", "করতে", "জানতে", "চাই", "বলেন", "দিন",
    "the", "is", "are", "was", "were", "a", "an", "to", "for", "of", "in", "on", "at", "and", "or",
    "hi", "hello", "hey", "ok", "okay", "yes", "no", "please", "thanks", "thank", "you", "your",
    "vai", "bhai", "ami", "apni", "amar", "ki", "na", "ji",
}

_TRIVIAL_REPLIES = {
    "ok", "okay", "hm", "hmm", "yes", "no", "thanks", "thank you", "welcome",
    "হুম", "আচ্ছা", "ঠিক আছে", "জি", "ধন্যবাদ", "ওকে", "জ্বি",
}

_STYLE_PHRASES = (
    ("আসসালামু আলাইকুম", "greets with Assalamu Alaikum"),
    ("ওয়ালাইকুম আসসালাম", "replies with Walaikum Assalam"),
    ("ওয়ালাইকুম আসসালাম", "replies with Walaikum Assalam"),
    ("জি ভাই", "uses polite 'জি ভাই'"),
    ("জ্বি ভাই", "uses polite 'জ্বি ভাই'"),
    ("ভাইয়া", "addresses customers warmly as 'ভাইয়া'"),
    ("ইনশাআল্লাহ", "uses 'ইনশাআল্লাহ'"),
    ("আলহামদুলিল্লাহ", "uses 'আলহামদুলিল্লাহ'"),
    ("জাযাকাল্লাহ", "uses 'জাযাকাল্লাহ'"),
    ("ধন্যবাদ", "closes politely with 'ধন্যবাদ'"),
)


@dataclass
class AdminStyleProfile:
    sample_count: int = 0
    avg_chars: int = 0
    verbosity: str = "concise"
    preferred_script: str = "bengali"
    signature_habits: list[str] = field(default_factory=list)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_tables(db: Any) -> None:
    """Idempotently create persistent adaptive memory tables in SQLite."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS contact_long_term_memory (
                contact_id INTEGER PRIMARY KEY,
                facts_json TEXT NOT NULL DEFAULT '{}',
                admin_commitments_json TEXT NOT NULL DEFAULT '[]',
                key_points_json TEXT NOT NULL DEFAULT '[]',
                total_customer_msgs INTEGER NOT NULL DEFAULT 0,
                total_admin_msgs INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_learned_patterns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_text TEXT NOT NULL,
                admin_reply TEXT NOT NULL,
                keywords TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'general',
                quoted_prices TEXT NOT NULL DEFAULT '',
                contact_id INTEGER,
                source_msg_id INTEGER UNIQUE,
                times_referenced INTEGER NOT NULL DEFAULT 0,
                quality_score REAL NOT NULL DEFAULT 1.0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_admin_learned_category
                ON admin_learned_patterns(category, id DESC);

            CREATE TABLE IF NOT EXISTS adaptive_memory_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


def extract_prices(text: str) -> list[str]:
    """Extract normalized price/fee figures mentioned in Bengali or English text."""
    if not text:
        return []
    norm = text.translate(_BENGALI_DIGITS)
    found: list[str] = []
    for pat in _PRICE_PATTERNS:
        for match in pat.finditer(norm):
            raw_num = match.group(1).replace(",", "")
            try:
                val = int(raw_num)
            except ValueError:
                continue
            # Filter out phone numbers or tiny irrelevant numbers
            if 50 <= val <= 500000:
                label = f"{val} টাকা"
                if label not in found:
                    found.append(label)
    return found


def classify_category(text: str) -> str:
    """Classify a message or Q&A pair into a business intent category."""
    low = (text or "").lower()
    best_cat = "general"
    best_hits = 0
    for cat, kws in _CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in low)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    return best_cat


def extract_keywords(text: str, max_keywords: int = 12) -> list[str]:
    """Extract meaningful Bengali + English search tokens from a message."""
    if not text:
        return []
    tokens = re.findall(r"[\u0980-\u09FF]{2,}|[A-Za-z0-9]{2,}", text.lower())
    seen: set[str] = set()
    result: list[str] = []
    for tok in tokens:
        if tok in _STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.add(tok)
            result.append(tok)
        if len(result) >= max_keywords:
            break
    return result


def _is_high_signal_commitment(text: str, prices: list[str]) -> bool:
    if prices:
        return True
    low = (text or "").lower()
    if _SCHEDULE_COMMIT_RE.search(text) and any(h in low for h in _COMMITMENT_HINTS):
        return True
    if any(h in low for h in ("কনফার্ম", "বুক", "ডিসকাউন্ট", "ছাড়", "ছাড়", "সিরিয়াল", "সিরিয়াল", "discount", "confirmed")):
        return True
    return False


def _load_contact_memory_row(conn: Any, contact_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM contact_long_term_memory WHERE contact_id = ?",
        (contact_id,),
    ).fetchone()
    if not row:
        return {
            "facts": {},
            "admin_commitments": [],
            "key_points": [],
            "total_customer_msgs": 0,
            "total_admin_msgs": 0,
        }
    try:
        facts = json.loads(row["facts_json"] or "{}")
    except Exception:
        facts = {}
    try:
        commits = json.loads(row["admin_commitments_json"] or "[]")
    except Exception:
        commits = []
    try:
        points = json.loads(row["key_points_json"] or "[]")
    except Exception:
        points = []
    return {
        "facts": facts if isinstance(facts, dict) else {},
        "admin_commitments": commits if isinstance(commits, list) else [],
        "key_points": points if isinstance(points, list) else [],
        "total_customer_msgs": int(row["total_customer_msgs"] or 0),
        "total_admin_msgs": int(row["total_admin_msgs"] or 0),
    }


def _save_contact_memory_row(conn: Any, contact_id: int, data: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO contact_long_term_memory (
            contact_id, facts_json, admin_commitments_json, key_points_json,
            total_customer_msgs, total_admin_msgs, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(contact_id) DO UPDATE SET
            facts_json = excluded.facts_json,
            admin_commitments_json = excluded.admin_commitments_json,
            key_points_json = excluded.key_points_json,
            total_customer_msgs = excluded.total_customer_msgs,
            total_admin_msgs = excluded.total_admin_msgs,
            updated_at = excluded.updated_at
        """,
        (
            contact_id,
            json.dumps(data["facts"], ensure_ascii=False),
            json.dumps(data["admin_commitments"][-12:], ensure_ascii=False),
            json.dumps(data["key_points"][-15:], ensure_ascii=False),
            int(data["total_customer_msgs"]),
            int(data["total_admin_msgs"]),
            _utc_now(),
        ),
    )


def _append_unique_str(items: list[str], entry: str, max_items: int) -> list[str]:
    clean = re.sub(r"\s+", " ", (entry or "").strip())
    if not clean:
        return items
    key = clean[:60].lower()
    if any(existing[:60].lower() == key for existing in items):
        return items
    items.append(clean)
    return items[-max_items:]


def sync_adaptive_memory(db: Any, batch_limit: int = 250) -> int:
    """Incrementally trace all new customer & Admin/Human messages into persistent memory.

    Returns the number of new messages processed.
    """
    ensure_tables(db)
    with db.connect() as conn:
        state_row = conn.execute(
            "SELECT value FROM adaptive_memory_state WHERE key = 'last_traced_msg_id'"
        ).fetchone()
        last_id = int(state_row["value"]) if state_row else 0

        rows = conn.execute(
            """
            SELECT id, contact_id, direction, sender_type, content, created_at
            FROM messages
            WHERE id > ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (last_id, batch_limit),
        ).fetchall()

        if not rows:
            return 0

        max_seen_id = last_id
        for row in rows:
            msg_id = int(row["id"])
            max_seen_id = max(max_seen_id, msg_id)
            contact_id = int(row["contact_id"])
            direction = str(row["direction"] or "")
            sender_type = str(row["sender_type"] or "")
            content = re.sub(r"\s+", " ", str(row["content"] or "").strip())
            if not content:
                continue

            mem = _load_contact_memory_row(conn, contact_id)

            if direction == "inbound":
                mem["total_customer_msgs"] += 1
                prices = extract_prices(content)
                if len(content) >= 10 and content.lower() not in _TRIVIAL_REPLIES:
                    # Persist high-signal customer statements (age, address, booking, price, complaints)
                    cat = classify_category(content)
                    if cat != "general" or prices or len(mem["key_points"]) < 5:
                        snippet = content[:140] + ("..." if len(content) > 140 else "")
                        mem["key_points"] = _append_unique_str(mem["key_points"], f"Customer: {snippet}", 15)
                _save_contact_memory_row(conn, contact_id, mem)

            elif direction == "outbound" and sender_type == "human":
                mem["total_admin_msgs"] += 1
                prices = extract_prices(content)
                if _is_high_signal_commitment(content, prices):
                    price_note = f" [Quoted: {', '.join(prices)}]" if prices else ""
                    snippet = content[:160] + ("..." if len(content) > 160 else "")
                    mem["admin_commitments"] = _append_unique_str(
                        mem["admin_commitments"],
                        f"Admin promised/stated{price_note}: {snippet}",
                        12,
                    )
                    if prices:
                        mem["facts"]["admin_quoted_price"] = ", ".join(prices)
                _save_contact_memory_row(conn, contact_id, mem)

                # Learn (Customer Question -> Admin Real Answer) pair for global self-improvement
                if len(content) >= 8 and content.lower() not in _TRIVIAL_REPLIES:
                    prev_rows = conn.execute(
                        """
                        SELECT content FROM messages
                        WHERE contact_id = ? AND id < ? AND direction = 'inbound'
                        ORDER BY id DESC
                        LIMIT 2
                        """,
                        (contact_id, msg_id),
                    ).fetchall()
                    if prev_rows:
                        q_parts = [str(r["content"] or "").strip() for r in reversed(prev_rows) if str(r["content"] or "").strip()]
                        question_text = " | ".join(q_parts)[:300]
                        if len(question_text) >= 4:
                            combined = f"{question_text} {content}"
                            kws = ",".join(extract_keywords(combined, max_keywords=14))
                            category = classify_category(combined)
                            quality = 1.0 + (0.4 if prices else 0.0) + (0.2 if category != "general" else 0.0)
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO admin_learned_patterns (
                                    question_text, admin_reply, keywords, category,
                                    quoted_prices, contact_id, source_msg_id, quality_score, created_at
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    question_text,
                                    content[:500],
                                    kws,
                                    category,
                                    ", ".join(prices),
                                    contact_id,
                                    msg_id,
                                    quality,
                                    _utc_now(),
                                ),
                            )

        conn.execute(
            """
            INSERT INTO adaptive_memory_state (key, value) VALUES ('last_traced_msg_id', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(max_seen_id),),
        )
        return len(rows)


def build_admin_style_profile(db: Any, limit: int = 30) -> AdminStyleProfile:
    """Analyze recent real Admin/Human replies to learn their authentic communication style."""
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT content FROM messages
            WHERE direction = 'outbound' AND sender_type = 'human'
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    replies = [str(r["content"] or "").strip() for r in rows if len(str(r["content"] or "").strip()) >= 4]
    if not replies:
        return AdminStyleProfile()

    avg_len = int(sum(len(r) for r in replies) / len(replies))
    verbosity = "short & direct" if avg_len < 90 else ("balanced" if avg_len < 220 else "detailed & thorough")

    bn_count = sum(1 for r in replies if re.search(r"[\u0980-\u09FF]", r))
    preferred_script = "bengali" if bn_count >= max(1, len(replies) // 2) else "banglish/english"

    habits: list[str] = []
    joined = "\n".join(replies)
    for phrase, desc in _STYLE_PHRASES:
        if phrase in joined and desc not in habits:
            habits.append(desc)
        if len(habits) >= 4:
            break

    return AdminStyleProfile(
        sample_count=len(replies),
        avg_chars=avg_len,
        verbosity=verbosity,
        preferred_script=preferred_script,
        signature_habits=habits,
    )


def retrieve_relevant_admin_examples(
    db: Any,
    query_text: str,
    *,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Retrieve the most relevant past Admin Q&A pairs for the current customer question."""
    ensure_tables(db)
    query_tokens = set(extract_keywords(query_text, max_keywords=12))
    query_cat = classify_category(query_text)

    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, question_text, admin_reply, keywords, category, quoted_prices, quality_score
            FROM admin_learned_patterns
            ORDER BY id DESC
            LIMIT 250
            """
        ).fetchall()

        if not rows:
            return []

        scored: list[tuple[float, dict[str, Any]]] = []
        for idx, row in enumerate(rows):
            rec = dict(row)
            kw_set = {k.strip() for k in str(rec.get("keywords") or "").split(",") if k.strip()}
            overlap = len(query_tokens & kw_set) if query_tokens else 0
            cat_bonus = 1.5 if (query_cat != "general" and rec.get("category") == query_cat) else 0.0
            price_bonus = 0.8 if (query_cat == "pricing" and rec.get("quoted_prices")) else 0.0
            recency_bonus = max(0.0, 0.5 - (idx * 0.005))
            score = (overlap * 2.0) + cat_bonus + price_bonus + recency_bonus + float(rec.get("quality_score") or 1.0) * 0.3

            # Require at least some topical match unless we have pricing/category match
            if overlap > 0 or cat_bonus > 0:
                scored.append((score, rec))

        scored.sort(key=lambda item: item[0], reverse=True)
        top = [rec for _, rec in scored[:limit]]

        # Increment times_referenced so the system tracks helpful learned patterns
        if top:
            conn.executemany(
                "UPDATE admin_learned_patterns SET times_referenced = times_referenced + 1 WHERE id = ?",
                [(int(r["id"]),) for r in top],
            )
        return top


def get_contact_long_term_memory(db: Any, contact_id: int) -> dict[str, Any]:
    """Read persisted lifetime memory for a single contact."""
    ensure_tables(db)
    with db.connect() as conn:
        return _load_contact_memory_row(conn, contact_id)


def build_adaptive_memory_section(
    db: Any,
    *,
    contact_id: int,
    current_user_message: str,
) -> str:
    """Sync new interactions and build the self-improving Admin & Long-Term Memory prompt block."""
    try:
        sync_adaptive_memory(db)
    except Exception as exc:
        logger.warning("Adaptive memory sync skipped: %s", exc)
        return ""

    mem = get_contact_long_term_memory(db, contact_id)
    style = build_admin_style_profile(db)
    examples = retrieve_relevant_admin_examples(db, current_user_message, limit=3)

    sections: list[str] = []

    commitments = mem.get("admin_commitments") or []
    if commitments:
        sections.append("- Admin's Direct Quotes & Commitments to THIS Customer (MUST HONOR — NEVER CONTRADICT):")
        for c in commitments[-5:]:
            sections.append(f"  * {c}")

    key_points = mem.get("key_points") or []
    if key_points:
        sections.append("- Persistent Lifetime Customer Takeaways (across all past sessions):")
        for pt in key_points[-6:]:
            sections.append(f"  * {pt}")

    if style.sample_count >= 2:
        habits_txt = "; ".join(style.signature_habits) if style.signature_habits else "polite and helpful tone"
        sections.append(
            f"- Learned Admin Communication Style (from {style.sample_count} real Admin replies): "
            f"{style.verbosity} (~{style.avg_chars} chars), prefers {style.preferred_script}; {habits_txt}. "
            "Mirror this natural human tone."
        )

    if examples:
        sections.append("- Self-Learned Real Admin Q&A Memory (how Admin actually answered similar customer questions):")
        for ex in examples:
            q_short = str(ex["question_text"])[:110]
            a_short = str(ex["admin_reply"])[:180]
            price_tag = f" [Admin Price: {ex['quoted_prices']}]" if ex.get("quoted_prices") else ""
            sections.append(f"  * Customer asked: \"{q_short}\" -> Admin replied{price_tag}: \"{a_short}\"")

    if not sections:
        return ""

    header = "=== SELF-IMPROVING ADAPTIVE MEMORY & ADMIN STYLE LEARNING ==="
    return "\n".join([header, *sections])
