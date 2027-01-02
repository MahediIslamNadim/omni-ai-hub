"""Two-Way Telegram Remote Admin Command Center & Quick FAQ Teaching (v2.14.0).

Allows the clinic/business owner to inspect live status, control OmniAI Hub, and
teach new Knowledge Base answers directly from Telegram without logging into the
web dashboard or exposing an extra public webhook endpoint.

Security & Reliability:
  - Uses outbound `getUpdates` polling with persisted `last_update_id` in SQLite
    (`telegram_bot_state`) so every command is processed at most once.
  - Strict `chat_id` allowlist: ONLY messages from the configured
    `telegram_chat_id` are honored; messages from any other chat are silently
    ignored (never replied to) and logged in `webhook_logs`.
  - Zero hardcoded secrets; bot tokens are sanitized from all error messages.

Supported Commands:
  /help, /start             — Command cheat sheet
  /status                   — Live AI, paused chats, open knowledge gaps, today's traffic & leads
  /paused                   — List contacts with AI currently paused (with IDs)
  /leads                    — Show recent captured leads & appointments
  /gaps                     — List open unanswered Knowledge Gaps (with IDs)
  /teach <id> <answer>      — Resolve a Knowledge Gap and publish the verified answer to KB
  /dismiss <id>             — Dismiss an irrelevant Knowledge Gap
  /kb <title> | <answer>    — Add a brand-new verified FAQ directly into Knowledge Base
  /resume <contact_id>      — Resume AI auto-reply for a specific contact
  /pause <contact_id>       — Pause AI auto-reply for a specific contact
  /ai_on | /ai_off          — Global AI master switch
  /digest                   — Trigger today's Bengali Executive Digest immediately
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from app import auth_audit, backup_manager, business_hours, daily_digest, database as _db_mod, delivery_dlq_audit, knowledge_gaps, llm_telemetry, meta_client, ops_watchdog, processor, quota_guard, reply_cache, search_engine, telegram_client, webhook_telemetry, weekly_report

_db_mod.DEFAULT_SETTINGS.setdefault("telegram_commands_enabled", "true")

logger = logging.getLogger("omni_ai_hub.telegram_commands")

_TEACH_CMD_RE = re.compile(r"^/teach(?:@\S+)?\s+(\d+)\s+(.+)$", re.DOTALL | re.IGNORECASE)
_KB_CMD_RE = re.compile(r"^/kb(?:@\S+)?\s+(.+)$", re.DOTALL | re.IGNORECASE)
_REPLY_CMD_RE = re.compile(r"^/reply(?:@\S+)?\s+(\d+)\s+(.+)$", re.DOTALL | re.IGNORECASE)
_LEAD_CMD_RE = re.compile(r"^/lead(?:@\S+)?\s+(\d+)\s+([a-zA-Z]+)(?:\s+(.+))?$", re.DOTALL | re.IGNORECASE)
_TAG_CMD_RE = re.compile(r"^/tag(?:@\S+)?\s+(\d+)\s+(.+)$", re.DOTALL | re.IGNORECASE)
_NOTE_CMD_RE = re.compile(r"^/note(?:@\S+)?\s+(\d+)\s+(.+)$", re.DOTALL | re.IGNORECASE)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_tables(db: Any) -> None:
    """Idempotently create telegram_bot_state table for persisted polling offsets."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS telegram_bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def _get_last_update_id(db: Any) -> int:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT value FROM telegram_bot_state WHERE key = 'last_update_id'"
        ).fetchone()
    if not row:
        return 0
    try:
        return max(0, int(str(row["value"]).strip()))
    except ValueError:
        return 0


def _set_last_update_id(db: Any, update_id: int) -> None:
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO telegram_bot_state (key, value, updated_at)
            VALUES ('last_update_id', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (str(int(update_id)), _utc_iso()),
        )


async def fetch_telegram_updates(
    *,
    bot_token: str,
    offset: int = 0,
    limit: int = 25,
    http_client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Fetch pending Telegram updates via non-blocking short-poll getUpdates."""
    token = (bot_token or "").strip()
    if not token:
        return []
    url = f"{telegram_client.TELEGRAM_API_BASE}/bot{token}/getUpdates"
    params: dict[str, Any] = {
        "limit": max(1, min(100, int(limit))),
        "timeout": 0,
        "allowed_updates": ["message"],
    }
    if offset > 0:
        params["offset"] = int(offset)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await client.get(url, params=params)
        if resp.status_code >= 400:
            raise RuntimeError(
                telegram_client._sanitize_error(
                    f"Telegram getUpdates error ({resp.status_code}): {resp.text[:200]}",
                    token,
                )
            )
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(
                telegram_client._sanitize_error(
                    f"Telegram getUpdates returned ok=false: {data.get('description', 'unknown')}",
                    token,
                )
            )
        result = data.get("result")
        return result if isinstance(result, list) else []
    finally:
        if owns_client:
            await client.aclose()


def _parse_command(text: str) -> tuple[str, list[str]]:
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return "", []
    parts = raw.split()
    cmd = parts[0].lower()
    if "@" in cmd:
        cmd = cmd.split("@", 1)[0]
    return cmd, parts[1:]


def get_command_catalog() -> list[dict[str, str]]:
    """Structured catalog of all supported Telegram Admin commands (EN + BN)."""
    return [
        {"cmd": "/status", "en": "Live AI, guardrails, paused chats & today's traffic", "bn": "লাইভ সিস্টেম, গার্ডরেইল ও আজকের রিপোর্ট"},
        {"cmd": "/paused", "en": "List AI-paused chats with Auto-Resume countdown", "bn": "AI পজ থাকা কাস্টমার ও Auto-Resume কাউন্টডাউন"},
        {"cmd": "/resume <id>", "en": "Resume AI auto-reply for one contact", "bn": "নির্দিষ্ট কাস্টমারের AI চালু করুন"},
        {"cmd": "/resume_all [whatsapp|messenger]", "en": "Bulk-resume all paused AI chats", "bn": "এক কমান্ডে সব পজড AI চালু করুন"},
        {"cmd": "/pause <id>", "en": "Pause AI auto-reply for one contact", "bn": "নির্দিষ্ট কাস্টমারের AI পজ করুন"},
        {"cmd": "/failed", "en": "List failed outbound messages (WhatsApp & Messenger)", "bn": "ব্যর্থ আউটবাউন্ড মেসেজের তালিকা দেখুন"},
        {"cmd": "/retry_failed [whatsapp|messenger]", "en": "Bulk-retry failed outbound messages", "bn": "এক কমান্ডে ব্যর্থ মেসেজগুলো রিসেন্ড করুন"},
        {"cmd": "/auto_resume <min|on|off>", "en": "Configure Human Takeover Auto-Resume timer", "bn": "Auto-Resume মিনিট (যেমন ৩০) বা ON/OFF সেট করুন"},
        {"cmd": "/lang <bn|en|auto>", "en": "Lock AI reply language (Bengali/English/Auto)", "bn": "AI রিপ্লাইয়ের ভাষা (bn/en/auto) সেট করুন"},
        {"cmd": "/price_call <on|off|phone>", "en": "Toggle Price Direct-Call Redirect or update phone", "bn": "দাম জানতে কল রিডাইরেক্ট চালু/বন্ধ বা নম্বর বদলান"},
        {"cmd": "/leads", "en": "Show recent 10 captured leads & bookings", "bn": "সাম্প্রতিক ১০টি লিড ও অ্যাপয়েন্টমেন্ট"},
        {"cmd": "/lead <id> <status> [note]", "en": "Update lead status (new/confirmed/completed/cancelled)", "bn": "লিড স্ট্যাটাস আপডেট (confirmed/completed/cancelled)"},
        {"cmd": "/reply <contact_id> <msg>", "en": "Send direct WhatsApp/Messenger reply (or /shortcut) & pause AI", "bn": "কাস্টমারকে সরাসরি রিপ্লাই (বা /shortcut) পাঠান ও AI পজ করুন"},
        {"cmd": "/canned [query]", "en": "List or search saved Quick Replies (/shortcuts)", "bn": "সেভ করা কুইক রিপ্লাই (/shortcut) তালিকা দেখুন"},
        {"cmd": "/search <query>", "en": "Global search across contacts, leads, KB, replies & messages", "bn": "কন্টাক্ট, লিড, নলেজ বেস, রিপ্লাই ও মেসেজ একসাথে খুঁজুন"},
        {"cmd": "/find <name|phone>", "en": "Search contacts by name, phone, or tag", "bn": "নাম, ফোন বা ট্যাগ দিয়ে কাস্টমার খুঁজুন"},
        {"cmd": "/chat <contact_id>", "en": "View recent conversation transcript for a contact", "bn": "নির্দিষ্ট কাস্টমারের সাম্প্রতিক চ্যাট হিস্ট্রি দেখুন"},
        {"cmd": "/health", "en": "Live VPS disk, SQLite, backup & failure health check", "bn": "VPS ডিস্ক, SQLite, ব্যাকআপ ও সিস্টেম হেলথ চেক"},
        {"cmd": "/hours [on|off|holiday <date>]", "en": "Check office hours, toggle schedule, or mark a holiday", "bn": "অফিস সময়সূচী দেখুন, চালু/বন্ধ বা ছুটি সেট করুন"},
        {"cmd": "/backup [now]", "en": "List SQLite backups or trigger an instant verified backup", "bn": "SQLite ব্যাকআপ তালিকা দেখুন বা এখনই ব্যাকআপ নিন"},
        {"cmd": "/tag <id> <tags|clear>", "en": "Set or clear CRM tags for a contact", "bn": "নির্দিষ্ট কাস্টমারের CRM ট্যাগ সেট বা মুছুন"},
        {"cmd": "/note <id> <text|clear>", "en": "Save or clear internal CRM note for a contact", "bn": "নির্দিষ্ট কাস্টমারের ইন্টারনাল CRM নোট সেভ করুন"},
        {"cmd": "/gaps", "en": "List open unanswered Knowledge Gaps", "bn": "উত্তরহীন ওপেন Knowledge Gaps তালিকা"},
        {"cmd": "/teach <id> <answer>", "en": "Resolve a Knowledge Gap and save to KB", "bn": "গ্যাপের উত্তর সরাসরি Knowledge Base-এ যোগ করুন"},
        {"cmd": "/dismiss <id>", "en": "Dismiss an irrelevant Knowledge Gap", "bn": "অপ্রয়োজনীয় Knowledge Gap বাদ দিন"},
        {"cmd": "/kb <title> | <answer>", "en": "Add a verified FAQ directly to Knowledge Base", "bn": "নতুন FAQ সরাসরি Knowledge Base-এ যোগ করুন"},
        {"cmd": "/ai_on / /ai_off", "en": "Global AI auto-reply master switch", "bn": "গ্লোবাল AI চালু বা বন্ধ করুন"},
        {"cmd": "/ai_stats [hours]", "en": "LLM latency, fallback rate, FAQ cache & daily quota stats", "bn": "AI ল্যাটেন্সি, ফলব্যাক, FAQ ক্যাশ ও দৈনিক কোটা রিপোর্ট"},
        {"cmd": "/security [hours]", "en": "RBAC users, revoked sessions & webhook auth/5xx audit", "bn": "RBAC ইউজার, সিকিউরিটি ও ওয়েবহুক এরর অডিট"},
        {"cmd": "/cache_clear", "en": "Clear in-memory Semantic FAQ Reply Cache", "bn": "মেমরি FAQ রিপ্লাই ক্যাশ ক্লিয়ার করুন"},
        {"cmd": "/weekly", "en": "Get 7-day Bengali Executive Weekly Report immediately", "bn": "গত ৭ দিনের সাপ্তাহিক এক্সিকিউটিভ রিপোর্ট দেখুন"},
        {"cmd": "/digest", "en": "Send today's Executive Digest immediately", "bn": "আজকের ডেইলি ডাইজেস্ট এখনই পাঠান"},
    ]


def _format_help(business_name: str) -> str:
    return (
        f"🤖 [{business_name or 'OmniAI Hub'} — Telegram Admin Commands]\n"
        "/status — লাইভ সিস্টেম, গার্ডরেইল ও আজকের রিপোর্ট\n"
        "/paused — AI পজ থাকা কাস্টমার (Auto-Resume কাউন্টডাউন সহ)\n"
        "/resume <id> — নির্দিষ্ট কাস্টমারের AI পুনরায় চালু করুন\n"
        "/resume_all [whatsapp|messenger] — সব পজড কাস্টমারের AI একসাথে চালু করুন\n"
        "/pause <id> — নির্দিষ্ট কাস্টমারের AI পজ করুন\n"
        "/failed — ব্যর্থ আউটবাউন্ড মেসেজের তালিকা দেখুন\n"
        "/retry_failed [whatsapp|messenger] — ব্যর্থ মেসেজগুলো একসাথে রিসেন্ড করুন\n"
        "/auto_resume <মিনিট|on|off> — Auto-Resume টাইমার সেট করুন (যেমন: /auto_resume 30)\n"
        "/lang <bn|en|auto> — AI রিপ্লাইয়ের ভাষা লক করুন (bn/en/auto)\n"
        "/price_call <on|off|ফোন> — দাম জানতে সরাসরি কল রিডাইরেক্ট নিয়ন্ত্রণ করুন\n"
        "/leads — সাম্প্রতিক ১০টি লিড ও অ্যাপয়েন্টমেন্ট\n"
        "/lead <id> <confirmed|completed|cancelled> [নোট] — লিড স্ট্যাটাস আপডেট করুন\n"
        "/reply <contact_id> <মেসেজ|/shortcut> — সরাসরি রিপ্লাই (বা /shortcut) পাঠান ও AI পজ করুন\n"
        "/canned [খোঁজ] — সেভ করা কুইক রিপ্লাই (/shortcut) তালিকা দেখুন\n"
        "/search <খোঁজ> — কন্টাক্ট, লিড, নলেজ বেস, রিপ্লাই ও মেসেজ একসাথে খুঁজুন\n"
        "/find <নাম|ফোন> — নাম, ফোন বা ট্যাগ দিয়ে কাস্টমার খুঁজুন\n"
        "/chat <contact_id> — নির্দিষ্ট কাস্টমারের সাম্প্রতিক চ্যাট হিস্ট্রি দেখুন\n"
        "/health — VPS ডিস্ক, SQLite, ব্যাকআপ ও সিস্টেম হেলথ চেক\n"
        "/hours [on|off|holiday today|YYYY-MM-DD] — অফিস সময়সূচী ও ছুটি নিয়ন্ত্রণ করুন\n"
        "/backup [now] — ব্যাকআপ তালিকা দেখুন বা এখনই SQLite ব্যাকআপ নিন\n"
        "/tag <contact_id> <ট্যাগ|clear> — কাস্টমারের CRM ট্যাগ সেট বা মুছুন\n"
        "/note <contact_id> <নোট|clear> — কাস্টমারের ইন্টারনাল CRM নোট সেভ করুন\n"
        "/gaps — উত্তরহীন ওপেন Knowledge Gaps তালিকা\n"
        "/teach <id> <উত্তর> — গ্যাপের উত্তর সরাসরি Knowledge Base-এ যোগ করুন\n"
        "/dismiss <id> — অপ্রয়োজনীয় Knowledge Gap বাদ দিন\n"
        "/kb <শিরোনাম> | <উত্তর> — নতুন FAQ সরাসরি Knowledge Base-এ যোগ করুন\n"
        "/ai_on — গ্লোবাল AI চালু করুন\n"
        "/ai_off — গ্লোবাল AI বন্ধ করুন\n"
        "/ai_stats [ঘণ্টা] — AI ল্যাটেন্সি, ফলব্যাক, FAQ ক্যাশ ও দৈনিক কোটা রিপোর্ট\n"
        "/security [ঘণ্টা] — RBAC ইউজার, সিকিউরিটি ও ওয়েবহুক এরর অডিট\n"
        "/cache_clear — মেমরি FAQ রিপ্লাই ক্যাশ ক্লিয়ার করুন\n"
        "/weekly — গত ৭ দিনের সাপ্তাহিক এক্সিকিউটিভ রিপোর্ট দেখুন\n"
        "/digest — আজকের ডেইলি ডাইজেস্ট এখনই পাঠান"
    )


def _format_status(db: Any, settings: dict[str, Any]) -> str:
    today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ai_on = settings.get("ai_master_enabled", "true") != "false"
    knowledge_gaps.ensure_tables(db)
    with db.connect() as conn:
        paused_cnt = int(
            conn.execute("SELECT COUNT(*) FROM contacts WHERE ai_paused = 1").fetchone()[0]
        )
        open_gaps_cnt = int(
            conn.execute("SELECT COUNT(*) FROM knowledge_gaps WHERE status = 'open'").fetchone()[0]
        )
        inbound_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM messages WHERE direction = 'inbound' AND created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
        ai_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND sender_type = 'ai' AND created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
        human_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND sender_type = 'human' AND created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
        failed_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND status = 'failed' AND created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
        failed_total = int(
            conn.execute(
                "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND status = 'failed'"
            ).fetchone()[0]
        )
        leads_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM leads WHERE created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
    ar_on = str(settings.get("auto_resume_enabled", "true")).strip().lower() != "false"
    try:
        ar_mins = max(1, int(str(settings.get("auto_resume_minutes", "30")).strip() or "30"))
    except ValueError:
        ar_mins = 30
    ar_label = f"✅ {ar_mins}m" if ar_on else "⛔ OFF"
    lang_code = str(settings.get("reply_language", "bn")).strip().lower() or "bn"
    lang_map = {"bn": "বাংলা (bn)", "en": "English (en)", "auto": "Auto"}
    lang_label = lang_map.get(lang_code, lang_code)
    pr_on = str(settings.get("price_call_redirect_enabled", "true")).strip().lower() != "false"
    pr_phone = (settings.get("price_call_redirect_phone") or "").strip()
    pr_label = f"✅ {pr_phone or 'ON'}" if pr_on else "⛔ OFF"
    welcome_on = str(settings.get("welcome_message_enabled", "false")).strip().lower() == "true"
    return (
        f"📊 [LIVE STATUS] {settings.get('business_name') or 'OmniAI Hub'}\n"
        f"Global AI: {'✅ ON' if ai_on else '⛔ OFF'} | Auto-Resume: {ar_label}\n"
        f"Language: {lang_label} | Price Call: {pr_label} | Welcome SMS: {'✅ ON' if welcome_on else '⛔ OFF'}\n"
        f"AI Paused Chats: {paused_cnt} | ওপেন Knowledge Gaps: {open_gaps_cnt}\n"
        f"আজকের ইনবাউন্ড: {inbound_today} | AI রিপ্লাই: {ai_today} | অ্যাডমিন: {human_today}\n"
        f"আজকের নতুন লিড/বুকিং: {leads_today}\n"
        f"ব্যর্থ আউটবাউন্ড (আজ / মোট): {failed_today} / {failed_total}"
        + ("\nরিসেন্ড করতে: /retry_failed" if failed_total > 0 else "")
    )


def _format_paused(db: Any, settings: dict[str, Any] | None = None) -> str:
    cfg = settings if settings is not None else db.get_all_settings(masked=False)
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, platform, external_id, display_name, ai_paused, last_message_at
            FROM contacts
            WHERE ai_paused = 1
            ORDER BY id DESC
            LIMIT 15
            """
        ).fetchall()
    if not rows:
        return "✅ এই মুহূর্তে কোনো কাস্টমারের AI পজ করা নেই।"
    lines = [f"⏸️ AI পজ থাকা কাস্টমার ({len(rows)} জন):"]
    for r in rows:
        row_dict = dict(r)
        name = row_dict.get("display_name") or row_dict.get("external_id") or f"Contact #{row_dict['id']}"
        ar = processor.compute_auto_resume_status(row_dict, cfg)
        if ar.get("enabled") and ar.get("ready_to_resume"):
            ar_tag = "Auto Ready"
        elif ar.get("enabled") and ar.get("remaining_minutes") is not None:
            ar_tag = f"Auto {ar['remaining_minutes']}m"
        else:
            ar_tag = "Manual"
        lines.append(f"• #{row_dict['id']} — {name} ({str(row_dict['platform']).upper()}) [{ar_tag}]")
    lines.append("\nচালু করতে: /resume <id> | সব চালু করতে: /resume_all")
    return "\n".join(lines)


def _format_leads(db: Any) -> str:
    leads = db.list_leads(limit=10)
    if not leads:
        return "📋 এখনো কোনো লিড বা অ্যাপয়েন্টমেন্ট রেকর্ড হয়নি।"
    lines = [f"📋 সাম্প্রতিক {len(leads)}টি লিড ও অ্যাপয়েন্টমেন্ট:"]
    for lead in leads:
        name = lead.get("customer_name") or "-"
        phone = lead.get("phone") or "-"
        prod = (lead.get("product") or "-")[:40]
        status = lead.get("status") or "new"
        lines.append(f"• #{lead['id']} [{status}] {name} ({phone}) — {prod}")
    lines.append("\nস্ট্যাটাস আপডেট: /lead <id> confirmed|completed|cancelled [নোট]")
    return "\n".join(lines)


def _format_gaps(db: Any) -> str:
    gaps = knowledge_gaps.list_open_knowledge_gaps(db, min_occurrences=1, limit=10)
    if not gaps:
        return "✅ এই মুহূর্তে কোনো ওপেন Knowledge Gap নেই।"
    lines = [f"🧠 ওপেন Knowledge Gaps ({len(gaps)}টি):"]
    for g in gaps:
        q = (g.get("sample_question") or "-")[:90]
        lines.append(f"• #{g['id']} ({g['occurrences']} বার) \"{q}\"")
    lines.append("\nউত্তর শেখাতে লিখুন: /teach <id> <উত্তর>")
    lines.append("বাদ দিতে লিখুন: /dismiss <id>")
    return "\n".join(lines)



def _format_failed(db: Any, limit: int = 10) -> str:
    failed = db.list_failed_messages(limit=200)
    if not failed:
        return "✅ এই মুহূর্তে কোনো ব্যর্থ আউটবাউন্ড মেসেজ নেই।"
    wa_cnt = sum(1 for m in failed if (m.get("platform") or "").lower() == "whatsapp")
    fb_cnt = sum(1 for m in failed if (m.get("platform") or "").lower() == "messenger")
    lines = [
        f"⚠️ ব্যর্থ আউটবাউন্ড মেসেজ (মোট {len(failed)}টি — WhatsApp: {wa_cnt} | Messenger: {fb_cnt}):"
    ]
    for m in failed[: max(1, int(limit))]:
        plat = str(m.get("platform") or "unknown").upper()
        name = m.get("display_name") or m.get("external_id") or f"Contact #{m.get('contact_id')}"
        preview = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:45]
        err = delivery_dlq_audit.sanitize_error_snippet(str(m.get("error_detail") or ""), max_len=60)
        lines.append(f"• #{m['id']} [{plat}] {name}: \"{preview}\" ({err})")
    if len(failed) > limit:
        lines.append(f"... আরও {len(failed) - limit}টি ব্যর্থ মেসেজ আছে।")
    lines.append("\nসব রিসেন্ড করতে: /retry_failed | শুধু WhatsApp: /retry_failed whatsapp")
    return "\n".join(lines)



def _format_find(db: Any, query: str) -> str:
    q = (query or "").strip()
    if len(q) < 2:
        return "⚠️ কমপক্ষে ২ অক্ষর লিখে খুঁজুন। উদাহরণ: /find Rahim অথবা /find 01711"
    contacts = db.list_contacts(search=q, limit=10)
    if not contacts:
        return f"🔍 '{q}' দিয়ে কোনো কাস্টমার পাওয়া যায়নি।"
    lines = [f"🔍 '{q}' — পাওয়া গেছে {len(contacts)} জন কাস্টমার:"]
    for c in contacts:
        plat = str(c.get("platform") or "whatsapp").upper()
        name = c.get("display_name") or c.get("external_id") or f"Contact #{c['id']}"
        ext = c.get("external_id") or "-"
        ai_tag = "⏸️ Paused" if c.get("ai_paused") else "🤖 AI ON"
        cnt = int(c.get("message_count") or 0)
        last_msg = re.sub(r"\s+", " ", str(c.get("last_message") or "")).strip()[:40]
        preview = f' — "{last_msg}"' if last_msg else ""
        lines.append(f"• #{c['id']} [{plat}] {name} ({ext}) [{ai_tag}, {cnt} msg]{preview}")
    lines.append("\nচ্যাট দেখতে: /chat <id> | রিপ্লাই: /reply <id> <মেসেজ>")
    return "\n".join(lines)


def _format_chat(db: Any, contact_id: int, limit: int = 6) -> str:
    contact = db.get_contact(contact_id)
    if not contact:
        return f"❌ Contact #{contact_id} খুঁজে পাওয়া যায়নি।"
    plat = str(contact.get("platform") or "whatsapp").upper()
    name = contact.get("display_name") or contact.get("external_id") or f"#{contact_id}"
    ext = contact.get("external_id") or "-"
    ai_tag = "⏸️ Paused" if contact.get("ai_paused") else "🤖 AI ON"
    tags = (contact.get("tags") or "").strip()
    notes = (contact.get("notes") or "").strip()
    header = [f"💬 Contact #{contact_id} — {name} ({plat} | {ext}) [{ai_tag}]"]
    if tags:
        header.append(f"🏷️ Tags: {tags[:80]}")
    if notes:
        clean_notes = re.sub(r"\s+", " ", notes)[:100]
        header.append(f"📝 Notes: {clean_notes}")

    bounded = max(1, min(12, int(limit)))
    msgs = db.get_contact_messages(contact_id, limit=bounded)
    if not msgs:
        header.append("(এখনো কোনো মেসেজ নেই)")
    else:
        header.append(f"— সর্বশেষ {len(msgs)}টি মেসেজ —")
        for m in msgs:
            direction = str(m.get("direction") or "")
            sender = str(m.get("sender_type") or "")
            if direction == "inbound":
                icon = "👤 কাস্টমার"
            elif sender == "human":
                icon = "👨‍⚕️ অ্যাডমিন"
            else:
                icon = "🤖 AI"
            body = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:120]
            fail_tag = " [❌ failed]" if str(m.get("status") or "") == "failed" else ""
            header.append(f"{icon}: {body}{fail_tag}")
    header.append(f"\nরিপ্লাই: /reply {contact_id} <মেসেজ> | AI টগল: /pause {contact_id} বা /resume {contact_id}")
    return "\n".join(header)


def _format_health(db: Any) -> str:
    rep = ops_watchdog.collect_vps_health_report(db)
    overall = "✅ HEALTHY" if rep.get("status") == "healthy" else "⚠️ DEGRADED"
    sq = rep.get("sqlite") or {}
    dk = rep.get("disk") or {}
    bk = rep.get("backups") or {}
    fails = int(rep.get("outbound_failures_60m") or 0)
    issues = rep.get("active_issues") or {}

    integrity = "✅ OK" if sq.get("integrity_ok") else "❌ FAIL"
    db_mb = sq.get("db_size_mb", 0)
    wal_mb = sq.get("wal_size_mb", 0)
    used_pct = dk.get("used_pct")
    free_gb = dk.get("free_gb")
    disk_line = (
        f"ডিস্ক: {used_pct}% ব্যবহৃত ({free_gb} GB খালি)"
        if used_pct is not None and free_gb is not None
        else "ডিস্ক: তথ্য পাওয়া যায়নি"
    )
    bk_cnt = int(bk.get("count") or 0)
    bk_age = bk.get("latest_age_hours")
    bk_line = (
        f"ব্যাকআপ: {bk_cnt}টি (সর্বশেষ {bk_age} ঘণ্টা আগে)"
        if bk_cnt > 0 and bk_age is not None
        else f"ব্যাকআপ: {bk_cnt}টি"
    )
    lines = [
        f"🩺 [VPS HEALTH] {overall}",
        f"SQLite: {integrity} | DB: {db_mb} MB | WAL: {wal_mb} MB",
        disk_line,
        bk_line,
        f"গত ৬০ মি. ব্যর্থ আউটবাউন্ড: {fails}টি",
    ]
    if issues:
        lines.append("⚠️ সক্রিয় সতর্কতা:")
        for key, info in list(issues.items())[:3]:
            msg = info.get("message") if isinstance(info, dict) else str(info)
            lines.append(f"• [{key}] {msg}")
    return "\n".join(lines)


def _format_search(db: Any, query: str) -> str:
    data = search_engine.unified_search(db, query, limit=4, include_messages=True)
    clean_q = data["query"]
    if data["total"] == 0:
        return f"🔎 '{clean_q}' দিয়ে কন্টাক্ট, লিড, নলেজ বেস বা মেসেজে কিছু পাওয়া যায়নি।"

    res = data["results"]
    lines = [f"🔎 গ্লোবাল সার্চ ফলাফল: '{clean_q}' (মোট {data['total']}টি)"]

    if res["contacts"]:
        lines.append("\n👤 কন্টাক্ট:")
        for c in res["contacts"]:
            plat = "WA" if c["platform"] == "whatsapp" else "FB"
            ai_tag = "⏸️ AI পজ" if c["ai_paused"] else "🤖 AI চালু"
            lines.append(f"• #{c['id']} {c['display_name']} [{plat} · {ai_tag}] ({c['external_id']})")

    if res["leads"]:
        lines.append("\n📋 লিড / অর্ডার:")
        for l in res["leads"]:
            cname = l["customer_name"] or l["phone"] or "-"
            prod = f" — {l['product']}" if l["product"] else ""
            lines.append(f"• Lead #{l['id']} {cname} ({l['phone'] or '-'}) [{l['status']}]{prod}")

    if res["kb"]:
        lines.append("\n📚 নলেজ বেস:")
        for k in res["kb"]:
            lines.append(f"• KB #{k['id']} {k['title']} [{k['category']}]")

    if res["canned_replies"]:
        lines.append("\n⚡ কুইক রিপ্লাই:")
        for cr in res["canned_replies"]:
            lines.append(f"• /{cr['shortcut']} — {cr['title']}: {cr['preview'][:70]}")

    if res["messages"]:
        lines.append("\n💬 মেসেজ হিস্ট্রি:")
        for m in res["messages"]:
            plat = "WA" if m["platform"] == "whatsapp" else "FB"
            lines.append(f"• #{m['contact_id']} {m['contact_name']} [{plat}]: {m['snippet'][:80]}")

    lines.append("\nচ্যাট দেখতে: /chat <id> | রিপ্লাই: /reply <id> <মেসেজ বা /shortcut>")
    return "\n".join(lines)


def _format_canned(db: Any, query: str = "") -> str:
    clean_q = (query or "").strip()
    items = db.list_canned_replies(search=clean_q or None)[:12]
    if not items:
        if clean_q:
            return f"⚡ '{clean_q}' দিয়ে কোনো সেভ করা কুইক রিপ্লাই পাওয়া যায়নি।"
        return "⚡ এখনো কোনো কুইক রিপ্লাই সেভ করা নেই। ড্যাশবোর্ড Inbox থেকে যোগ করতে পারবেন।"

    header = f"⚡ কুইক রিপ্লাই তালিকা ('{clean_q}' — {len(items)}টি):" if clean_q else f"⚡ সেভ করা কুইক রিপ্লাই ({len(items)}টি):"
    lines = [header]
    for cr in items:
        preview = re.sub(r"\s+", " ", str(cr.get("content") or "")).strip()[:75]
        used = int(cr.get("usage_count") or 0)
        lines.append(f"• /{cr['shortcut']} — {cr['title']} (ব্যবহৃত: {used}x)\n  {preview}")
    lines.append("\nপাঠাতে লিখুন: /reply <contact_id> /<shortcut>")
    return "\n".join(lines)


def _resolve_clinic_date_token(token: str, tz_name: str) -> str | None:
    raw = (token or "").strip().lower()
    if raw in ("today", "আজ"):
        tz, _ = business_hours._resolve_timezone(tz_name)
        return datetime.now(tz).strftime("%Y-%m-%d")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            datetime.strptime(raw, "%Y-%m-%d")
            return raw
        except ValueError:
            return None
    return None


def _format_hours(cfg: dict[str, Any]) -> str:
    dec = business_hours.evaluate_business_hours(cfg)
    sched_badge = "✅ ON" if dec.schedule_enabled else "⛔ OFF (২৪/৭ চালু)"
    open_badge = "🟢 খোলা" if dec.is_open else "🔴 বন্ধ"
    start_t = (cfg.get("business_hours_start") or "09:00").strip()
    end_t = (cfg.get("business_hours_end") or "21:00").strip()
    days = (cfg.get("business_hours_days") or "sat,sun,mon,tue,wed,thu").strip()
    holidays = sorted(d.isoformat() for d in business_hours.parse_closed_dates(cfg.get("business_hours_closed_dates", "")))
    lines = [
        f"🕒 [অফিস সময়সূচী] শিডিউল: {sched_badge}",
        f"বর্তমান অবস্থা: {open_badge} ({dec.local_time} · {dec.timezone})",
        f"সময়: {start_t}–{end_t} | দিন: {days}",
        f"মোড: {dec.mode}",
    ]
    if not dec.is_open and dec.next_open_at:
        lines.append(f"পরবর্তী খোলার সময়: {dec.next_open_at}")
    if holidays:
        lines.append(f"📅 ছুটির দিন ({len(holidays)}টি): {', '.join(holidays[:6])}")
    lines.append("\nকমান্ড: /hours on | off | holiday today | holiday YYYY-MM-DD | clear_holiday YYYY-MM-DD")
    return "\n".join(lines)


def _format_backups(db: Any) -> str:
    bdir = backup_manager.get_backup_dir(db.db_path)
    items = backup_manager.list_backups(bdir)
    if not items:
        return "💾 এখনো কোনো SQLite ব্যাকআপ তৈরি হয়নি।\nএখনই ব্যাকআপ নিতে লিখুন: /backup now"
    lines = [f"💾 SQLite ব্যাকআপ ({len(items)}টি সংরক্ষিত):"]
    for b in items[:5]:
        kb = round(float(b.get("size_bytes") or 0) / 1024.0, 1)
        ts = str(b.get("created_at") or "")[:19].replace("T", " ")
        lines.append(f"• {b['filename']} ({kb} KB · {ts})")
    lines.append("\nনতুন ব্যাকআপ নিতে লিখুন: /backup now")
    return "\n".join(lines)


def _status_badge(status: str) -> str:
    low = str(status or "ok").strip().lower()
    if low in ("ok", "healthy", "pass"):
        return "✅ OK"
    if low in ("warn", "warning", "degraded"):
        return "⚠️ WARN"
    return "❌ ALERT"


def _format_ai_stats(db: Any, cfg: dict[str, Any], window_hours: int = 24) -> str:
    hrs = max(1, min(168, int(window_hours)))
    slo = llm_telemetry.compute_llm_slo_report(db, window_hours=hrs)
    cache_snap = reply_cache.faq_reply_cache.snapshot()
    quota_snap = quota_guard.daily_quota_guard.snapshot(cfg)
    lat = slo.get("latency_ms") or {}
    req_lim = quota_snap.get("request_limit") or 0
    tok_lim = quota_snap.get("token_limit") or 0
    req_str = f"{quota_snap.get('requests_used', 0)}/{req_lim}" if req_lim else f"{quota_snap.get('requests_used', 0)} (∞)"
    tok_str = f"{quota_snap.get('tokens_used', 0)}/{tok_lim}" if tok_lim else f"{quota_snap.get('tokens_used', 0)} (∞)"

    lines = [
        f"⚡ [AI TELEMETRY — গত {hrs} ঘণ্টা] {_status_badge(slo.get('status', 'ok'))}",
        f"মোট LLM কল: {slo.get('total_calls', 0)} | ফলব্যাক: {slo.get('fallback_rate_pct', 0)}% | এরর: {slo.get('error_rate_pct', 0)}%",
        f"ল্যাটেন্সি (p50 / p95): {lat.get('p50', 0)}ms / {lat.get('p95', 0)}ms | টোকেন: {slo.get('total_tokens', 0)}",
        f"FAQ ক্যাশ: {cache_snap.get('active_entries', 0)} এন্ট্রি | হিট: {cache_snap.get('hits', 0)} ({cache_snap.get('hit_rate_pct', 0)}%) | সাশ্রয়: {cache_snap.get('tokens_saved', 0)} টোকেন",
        f"আজকের কোটা: রিকোয়েস্ট {req_str} | টোকেন {tok_str} | ব্লকড: {quota_snap.get('blocked_requests', 0)}",
    ]
    if slo.get("fix_hint"):
        lines.append(f"💡 পরামর্শ: {slo['fix_hint']}")
    lines.append("\nক্যাশ মুছতে: /cache_clear")
    return "\n".join(lines)


def _format_security(db: Any, window_hours: int = 24) -> str:
    hrs = max(1, min(168, int(window_hours)))
    rbac = auth_audit.audit_rbac_and_sessions(db)
    wh = webhook_telemetry.audit_webhook_traffic(db, window_hours=hrs)
    m = rbac.get("metrics") or {}
    issues = rbac.get("issues") or []

    lines = [
        f"🛡️ [SECURITY & WEBHOOK AUDIT — গত {hrs} ঘণ্টা]",
        f"RBAC স্ট্যাটাস: {_status_badge(rbac.get('status', 'ok'))} | Admin: {m.get('active_admins', 0)} | Agent: {m.get('active_agents', 0)} | Inactive: {m.get('inactive_users', 0)}",
        f"দুর্বল হ্যাশ: {m.get('weak_hash_count', 0)} | বাতিল সেশন: {m.get('revoked_tokens_total', 0)}",
        f"ওয়েবহুক: {_status_badge(wh.get('status', 'ok'))} | মোট: {wh.get('total_events', 0)} | 401/403: {wh.get('auth_failures_401_403', 0)} | 429: {wh.get('rate_limited_429', 0)} | 5xx: {wh.get('server_errors_5xx', 0)}",
    ]
    if issues:
        lines.append("⚠️ নিরাপত্তা সতর্কতা:")
        for item in issues[:3]:
            msg = item.get("message") if isinstance(item, dict) else str(item)
            lines.append(f"• {msg}")
    if wh.get("fix_hint"):
        lines.append(f"💡 ওয়েবহুক পরামর্শ: {wh['fix_hint']}")
    return "\n".join(lines)


async def handle_admin_command(
    db: Any,
    text: str,
    *,
    settings: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Execute a validated Admin command and return (action_name, reply_text)."""
    cfg = settings if settings is not None else db.get_all_settings(masked=False)
    business_name = cfg.get("business_name") or "OmniAI Hub"
    cmd, args = _parse_command(text)
    if not cmd:
        return "ignored_non_command", ""

    if cmd in ("/help", "/start"):
        return "help", _format_help(business_name)

    if cmd == "/status":
        return "status", _format_status(db, cfg)

    if cmd == "/health":
        return "health", _format_health(db)

    if cmd == "/hours":
        if not args:
            return "hours_status", _format_hours(cfg)
        sub = args[0].strip().lower()
        if sub in ("on", "true", "enable"):
            db.update_settings({"business_hours_enabled": "true"})
            db.add_webhook_log("system", "telegram_cmd_hours", 200, "Admin enabled business_hours via Telegram")
            return "hours_on", "✅ অফিস সময়সূচী (Business Hours) চালু করা হয়েছে।"
        if sub in ("off", "false", "disable"):
            db.update_settings({"business_hours_enabled": "false"})
            db.add_webhook_log("system", "telegram_cmd_hours", 200, "Admin disabled business_hours via Telegram")
            return "hours_off", "⛔ অফিস সময়সূচী বন্ধ (OFF) করা হয়েছে। এখন AI ২৪/৭ চলবে।"
        if sub in ("holiday", "close", "clear_holiday", "remove_holiday"):
            if len(args) < 2:
                return (
                    "hours_invalid",
                    "⚠️ সঠিক ফরম্যাট: /hours holiday today অথবা /hours holiday 2027-03-20 অথবা /hours clear_holiday 2027-03-20",
                )
            tz_name = str(cfg.get("business_hours_timezone") or "Asia/Dhaka")
            target_date = _resolve_clinic_date_token(args[1], tz_name)
            if not target_date:
                return "hours_invalid", "⚠️ সঠিক তারিখ দিন: today অথবা YYYY-MM-DD (যেমন: 2027-03-20)"
            existing = {d.isoformat() for d in business_hours.parse_closed_dates(cfg.get("business_hours_closed_dates", ""))}
            if sub in ("holiday", "close"):
                existing.add(target_date)
                sorted_csv = ",".join(sorted(existing))
                db.update_settings({
                    "business_hours_enabled": "true",
                    "business_hours_closed_dates": sorted_csv,
                })
                db.add_webhook_log("system", "telegram_cmd_hours", 200, f"Admin added holiday {target_date} via Telegram")
                return (
                    "hours_holiday_added",
                    f"📅 {target_date} তারিখটি ছুটির দিন হিসেবে যুক্ত ও অফিস সময়সূচী চালু করা হয়েছে।\n"
                    f"মুছতে লিখুন: /hours clear_holiday {target_date}",
                )
            removed = target_date in existing
            existing.discard(target_date)
            db.update_settings({"business_hours_closed_dates": ",".join(sorted(existing))})
            db.add_webhook_log("system", "telegram_cmd_hours", 200, f"Admin cleared holiday {target_date} via Telegram")
            if not removed:
                return "hours_holiday_cleared", f"ℹ️ {target_date} তারিখটি ছুটির তালিকায় ছিল না।"
            return "hours_holiday_cleared", f"✅ {target_date} তারিখটি ছুটির তালিকা থেকে মুছে ফেলা হয়েছে।"
        return (
            "hours_invalid",
            "⚠️ সঠিক ফরম্যাট: /hours | /hours on | /hours off | /hours holiday today | /hours clear_holiday YYYY-MM-DD",
        )

    if cmd == "/backup":
        if not args:
            return "backup_list", _format_backups(db)
        sub = args[0].strip().lower()
        if sub in ("now", "create", "run"):
            try:
                res = backup_manager.create_sqlite_backup(
                    db.db_path,
                    label="telegram",
                    compress=True,
                )
                kb = round(float(res.get("size_bytes") or 0) / 1024.0, 1)
                sha_short = str(res.get("sha256") or "")[:12]
                db.add_webhook_log(
                    "system",
                    "telegram_cmd_backup",
                    200,
                    f"Admin created SQLite backup {res['filename']} ({kb} KB) via Telegram",
                )
                return (
                    "backup_created",
                    f"💾 ভেরিফায়েড SQLite ব্যাকআপ সম্পন্ন!\n"
                    f"• ফাইল: {res['filename']}\n"
                    f"• সাইজ: {kb} KB | SHA256: {sha_short}…",
                )
            except Exception as exc:
                safe_err = delivery_dlq_audit.sanitize_error_snippet(str(exc), max_len=100)
                db.add_webhook_log("system", "telegram_cmd_backup", 500, f"Telegram backup failed: {safe_err}")
                return "backup_failed", f"❌ ব্যাকআপ তৈরি ব্যর্থ হয়েছে: {safe_err}"
        return "backup_invalid", "⚠️ সঠিক ফরম্যাট: /backup অথবা /backup now"

    if cmd == "/tag":
        match = _TAG_CMD_RE.match((text or "").strip())
        if not match or not match.group(2).strip():
            return "tag_invalid", "⚠️ সঠিক ফরম্যাট: /tag <contact_id> <VIP,Booking|clear>"
        cid = int(match.group(1))
        raw_tags = match.group(2).strip()
        tags_val = "" if raw_tags.lower() in ("clear", "none", "-") else raw_tags
        updated = db.update_contact_tags(cid, tags_val)
        if not updated:
            return "tag_not_found", f"❌ Contact #{cid} খুঁজে পাওয়া যায়নি।"
        name = updated.get("display_name") or updated.get("external_id") or f"#{cid}"
        final_tags = updated.get("tags") or ""
        db.add_webhook_log("telegram", "telegram_cmd_tag", 200, f"Admin updated tags for contact #{cid} via Telegram")
        if not final_tags:
            return "tag_updated", f"🏷️ Contact #{cid} ({name})-এর সব ট্যাগ মুছে ফেলা হয়েছে।"
        return "tag_updated", f"🏷️ Contact #{cid} ({name})-এর ট্যাগ আপডেট হয়েছে: {final_tags}"

    if cmd == "/note":
        match = _NOTE_CMD_RE.match((text or "").strip())
        if not match or not match.group(2).strip():
            return "note_invalid", "⚠️ সঠিক ফরম্যাট: /note <contact_id> <নোট টেক্সট|clear>"
        cid = int(match.group(1))
        raw_note = match.group(2).strip()
        note_val = "" if raw_note.lower() in ("clear", "none", "-") else raw_note
        updated = db.update_contact_notes(cid, note_val)
        if not updated:
            return "note_not_found", f"❌ Contact #{cid} খুঁজে পাওয়া যায়নি।"
        name = updated.get("display_name") or updated.get("external_id") or f"#{cid}"
        final_note = updated.get("notes") or ""
        db.add_webhook_log("telegram", "telegram_cmd_note", 200, f"Admin updated notes for contact #{cid} via Telegram")
        if not final_note:
            return "note_updated", f"📝 Contact #{cid} ({name})-এর CRM নোট মুছে ফেলা হয়েছে।"
        preview = re.sub(r"\s+", " ", final_note)[:120]
        return "note_updated", f"📝 Contact #{cid} ({name})-এর CRM নোট সেভ হয়েছে:\n{preview}"

    if cmd == "/search":
        q = " ".join(args).strip()
        if len(q) < 2:
            return "search_invalid", "⚠️ সঠিক ফরম্যাট: /search <খোঁজ> (কমপক্ষে ২ অক্ষর, যেমন: /search কাটখাল)"
        return "search", _format_search(db, q)

    if cmd == "/canned":
        q = " ".join(args).strip()
        return "canned", _format_canned(db, q)

    if cmd == "/find":
        query = " ".join(args).strip()
        if len(query) < 2:
            return "find_invalid", "⚠️ কমপক্ষে ২ অক্ষর লিখে খুঁজুন। উদাহরণ: /find Rahim অথবা /find 01711"
        return "find", _format_find(db, query)

    if cmd == "/chat":
        if not args or not args[0].isdigit():
            return "chat_invalid", "⚠️ সঠিক ফরম্যাট: /chat <contact_id> [সংখ্যা] (আইডি দেখতে /find বা /paused লিখুন)"
        cid = int(args[0])
        lim = int(args[1]) if len(args) > 1 and args[1].isdigit() else 6
        return "chat", _format_chat(db, cid, limit=lim)

    if cmd == "/paused":
        return "paused", _format_paused(db, cfg)

    if cmd == "/failed":
        return "failed", _format_failed(db)

    if cmd == "/retry_failed":
        plat = args[0].strip().lower() if args else ""
        if plat and plat not in ("whatsapp", "messenger"):
            return (
                "retry_failed_invalid",
                "⚠️ সঠিক ফরম্যাট: /retry_failed অথবা /retry_failed whatsapp অথবা /retry_failed messenger",
            )
        res = await delivery_dlq_audit.retry_failed_messages_batch(
            db,
            platform=plat or None,
            limit=20,
            actor="telegram_admin",
            settings=cfg,
            event_type="telegram_cmd_retry_failed",
        )
        scope_label = plat.upper() if plat else "সব প্ল্যাটফর্ম"
        if res["attempted"] == 0:
            return "retry_failed", f"✅ {scope_label}-এ কোনো ব্যর্থ আউটবাউন্ড মেসেজ নেই।"
        return (
            "retry_failed",
            f"🔄 ব্যর্থ মেসেজ রিসেন্ড সম্পন্ন ({scope_label}):\n"
            f"• চেষ্টা: {res['attempted']} | সফল: {res['succeeded']} | ব্যর্থ: {res['failed']}\n"
            f"• এখনো বাকি (মোট): {res['remaining']}টি",
        )

    if cmd == "/leads":
        return "leads", _format_leads(db)

    if cmd == "/lead":
        match = _LEAD_CMD_RE.match((text or "").strip())
        if not match:
            return (
                "lead_invalid",
                "⚠️ সঠিক ফরম্যাট: /lead <id> <new|confirmed|completed|cancelled> [নোট]\n"
                "উদাহরণ: /lead 12 confirmed শুক্রবার বিকাল ৪টা",
            )
        lead_id = int(match.group(1))
        new_status = match.group(2).strip().lower()
        note_text = (match.group(3) or "").strip()[:500]
        if new_status not in _db_mod.VALID_LEAD_STATUSES:
            allowed = ", ".join(sorted(_db_mod.VALID_LEAD_STATUSES))
            return (
                "lead_invalid_status",
                f"⚠️ অবৈধ স্ট্যাটাস '{new_status}'। গ্রহণযোগ্য স্ট্যাটাস: {allowed}",
            )
        updated = db.update_lead(
            lead_id,
            status=new_status,
            notes=note_text if note_text else None,
        )
        if not updated:
            return "lead_not_found", f"❌ Lead #{lead_id} খুঁজে পাওয়া যায়নি।"
        db.add_webhook_log(
            "telegram",
            "telegram_cmd_lead_update",
            200,
            f"Admin updated lead #{lead_id} status={new_status} via Telegram",
        )
        cname = updated.get("customer_name") or "-"
        phone = updated.get("phone") or "-"
        note_line = f"\nনোট: {updated['notes']}" if updated.get("notes") else ""
        return (
            "lead_updated",
            f"✅ Lead #{lead_id} আপডেট হয়েছে!\n"
            f"• কাস্টমার: {cname} ({phone})\n"
            f"• নতুন স্ট্যাটাস: {updated['status']}{note_line}",
        )

    if cmd == "/reply":
        match = _REPLY_CMD_RE.match((text or "").strip())
        if not match or not match.group(2).strip():
            return (
                "reply_invalid",
                "⚠️ সঠিক ফরম্যাট: /reply <contact_id> <মেসেজ> (আইডি দেখতে /paused লিখুন)",
            )
        cid = int(match.group(1))
        raw_msg = match.group(2).strip()[:2000]
        used_canned: dict[str, Any] | None = None
        if raw_msg.startswith("/") and len(raw_msg.split()) == 1:
            sc_key = raw_msg.lstrip("/").strip().lower()
            candidates = db.list_canned_replies(search=sc_key)
            for item in candidates:
                if str(item.get("shortcut") or "").strip().lower() == sc_key:
                    used_canned = item
                    break
            if not used_canned:
                return (
                    "reply_shortcut_not_found",
                    f"❌ কুইক রিপ্লাই '/{sc_key}' খুঁজে পাওয়া যায়নি। সব শর্টকাট দেখতে /canned লিখুন।",
                )
            msg_text = str(used_canned.get("content") or "").strip()[:2000]
        else:
            msg_text = raw_msg

        contact = db.get_contact(cid)
        if not contact:
            return "reply_not_found", f"❌ Contact #{cid} খুঁজে পাওয়া যায়নি।"
        plat = str(contact.get("platform") or "whatsapp").lower()
        name = contact.get("display_name") or contact.get("external_id") or f"#{cid}"
        try:
            if plat == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=cfg.get("whatsapp_phone_number_id", ""),
                    access_token=cfg.get("whatsapp_access_token", ""),
                    provider=cfg.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=cfg.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=cfg.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=contact["external_id"],
                    text=msg_text,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=cfg.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=msg_text,
                )
            ext_id = sent_ids[0] if sent_ids else None
            db.record_message(
                contact_id=cid,
                platform=plat,
                direction="outbound",
                sender_type="human",
                content=msg_text,
                status="sent",
                external_msg_id=ext_id,
            )
            db.set_contact_ai_paused(cid, True)
            sc_note = ""
            if used_canned is not None:
                db.increment_canned_reply_usage(int(used_canned["id"]))
                sc_note = f"\n⚡ কুইক রিপ্লাই /{used_canned['shortcut']} ব্যবহৃত হয়েছে"
            db.add_webhook_log(
                plat,
                "telegram_cmd_reply",
                200,
                f"Admin sent direct {plat} reply to contact #{cid} via Telegram",
            )
            return (
                "reply_sent",
                f"✅ {plat.upper()} রিপ্লাই পাঠানো হয়েছে: Contact #{cid} ({name}){sc_note}\n"
                f"⏸️ এই চ্যাটের AI পজ করা হয়েছে (চালু করতে: /resume {cid})",
            )
        except Exception as exc:
            safe_err = delivery_dlq_audit.sanitize_error_snippet(str(exc), max_len=100)
            db.record_message(
                contact_id=cid,
                platform=plat,
                direction="outbound",
                sender_type="human",
                content=msg_text,
                status="failed",
                error_detail=str(exc),
            )
            db.add_webhook_log(
                plat,
                "telegram_cmd_reply",
                502,
                f"Admin direct {plat} reply to contact #{cid} failed via Telegram: {safe_err}",
            )
            return (
                "reply_failed",
                f"❌ Contact #{cid} ({name})-কে {plat.upper()} রিপ্লাই পাঠানো যায়নি।\n"
                f"কারণ: {safe_err}\n"
                f"পরে রিসেন্ড করতে: /retry_failed",
            )

    if cmd == "/gaps":
        return "gaps", _format_gaps(db)

    if cmd == "/teach":
        match = _TEACH_CMD_RE.match((text or "").strip())
        if not match or len(match.group(2).strip()) < 3:
            return (
                "teach_invalid",
                "⚠️ সঠিক ফরম্যাট: /teach <gap_id> <ভেরিফায়েড উত্তর> (আইডি দেখতে /gaps লিখুন)",
            )
        gap_id = int(match.group(1))
        answer = match.group(2).strip()
        result = knowledge_gaps.resolve_knowledge_gap(
            db,
            gap_id,
            add_to_kb=True,
            answer=answer,
            category="Telegram-Taught",
            status="resolved",
        )
        if result is None:
            return "teach_not_found", f"❌ Knowledge Gap #{gap_id} খুঁজে পাওয়া যায়নি।"
        kb_entry = result.get("kb_entry") or {}
        kb_title = kb_entry.get("title") or result["gap"]["sample_question"][:80]
        db.add_webhook_log(
            "telegram",
            "telegram_cmd_teach",
            200,
            f"Admin promoted knowledge gap #{gap_id} into KB #{kb_entry.get('id')} via Telegram",
        )
        return (
            "teach",
            f"✅ Gap #{gap_id} সমাধান করে Knowledge Base-এ যোগ করা হয়েছে!\nশিরোনাম: {kb_title}",
        )

    if cmd == "/dismiss":
        if not args or not args[0].isdigit():
            return "dismiss_invalid", "⚠️ সঠিক ফরম্যাট: /dismiss <gap_id> (আইডি দেখতে /gaps লিখুন)"
        gap_id = int(args[0])
        result = knowledge_gaps.resolve_knowledge_gap(
            db,
            gap_id,
            add_to_kb=False,
            status="dismissed",
        )
        if result is None:
            return "dismiss_not_found", f"❌ Knowledge Gap #{gap_id} খুঁজে পাওয়া যায়নি।"
        db.add_webhook_log(
            "telegram",
            "telegram_cmd_dismiss",
            200,
            f"Admin dismissed knowledge gap #{gap_id} via Telegram",
        )
        return "dismiss", f"🗑️ Knowledge Gap #{gap_id} বাদ (dismissed) করা হয়েছে।"

    if cmd == "/kb":
        match = _KB_CMD_RE.match((text or "").strip())
        body = match.group(1).strip() if match else ""
        if "|" not in body:
            return (
                "kb_invalid",
                "⚠️ সঠিক ফরম্যাট: /kb <শিরোনাম> | <উত্তর>\nউদাহরণ: /kb শুক্রবার সময়সূচী | বিকাল ৩টা থেকে রাত ৮টা খোলা",
            )
        raw_title, raw_answer = body.split("|", 1)
        title = raw_title.strip()[:120]
        answer = raw_answer.strip()
        if len(title) < 2 or len(answer) < 3:
            return (
                "kb_invalid",
                "⚠️ শিরোনাম ও উত্তর উভয়ই লিখুন: /kb <শিরোনাম> | <উত্তর>",
            )
        keywords = ", ".join(knowledge_gaps.extract_keywords(f"{title} {answer}", max_tokens=6))
        entry = db.create_kb(
            title=title,
            category="Telegram-QuickKB",
            keywords=keywords,
            content=answer,
            enabled=True,
        )
        db.add_webhook_log(
            "telegram",
            "telegram_cmd_kb",
            200,
            f"Admin added KB entry #{entry['id']} ('{title[:60]}') via Telegram",
        )
        return (
            "kb_added",
            f"📚 নতুন Knowledge Base এন্ট্রি #{entry['id']} যোগ হয়েছে!\nশিরোনাম: {entry['title']}",
        )

    if cmd in ("/resume", "/pause"):
        if not args or not args[0].isdigit():
            return f"{cmd[1:]}_invalid", f"⚠️ সঠিক ফরম্যাট: {cmd} <contact_id> (আইডি দেখতে /paused লিখুন)"
        cid = int(args[0])
        contact = db.get_contact(cid)
        if not contact:
            return f"{cmd[1:]}_not_found", f"❌ Contact #{cid} খুঁজে পাওয়া যায়নি।"
        pause_flag = cmd == "/pause"
        db.set_contact_ai_paused(cid, pause_flag)
        db.add_webhook_log(
            str(contact.get("platform") or "whatsapp"),
            "telegram_cmd_pause" if pause_flag else "telegram_cmd_resume",
            200,
            f"Admin toggled ai_paused={int(pause_flag)} for contact #{cid} via Telegram",
        )
        name = contact.get("display_name") or contact.get("external_id") or f"#{cid}"
        if pause_flag:
            return "pause", f"⏸️ Contact #{cid} ({name})-এর জন্য AI পজ করা হয়েছে।"
        return "resume", f"▶️ Contact #{cid} ({name})-এর জন্য AI পুনরায় চালু করা হয়েছে।"

    if cmd == "/resume_all":
        plat = args[0].strip().lower() if args else ""
        if plat and plat not in ("whatsapp", "messenger"):
            return (
                "resume_all_invalid",
                "⚠️ সঠিক ফরম্যাট: /resume_all অথবা /resume_all whatsapp অথবা /resume_all messenger",
            )
        resumed = db.resume_all_paused_contacts(platform=plat or None)
        scope_label = plat.upper() if plat else "সব প্ল্যাটফর্ম"
        db.add_webhook_log(
            plat or "system",
            "telegram_cmd_resume_all",
            200,
            f"Admin bulk-resumed {resumed} paused contact(s) ({plat or 'all'}) via Telegram",
        )
        if resumed == 0:
            return "resume_all", f"✅ {scope_label}-এ কোনো পজড কাস্টমার পাওয়া যায়নি।"
        return "resume_all", f"▶️ {scope_label}-এ মোট {resumed} জন পজড কাস্টমারের AI পুনরায় চালু করা হয়েছে।"

    if cmd == "/auto_resume":
        if not args:
            ar_on = str(cfg.get("auto_resume_enabled", "true")).strip().lower() != "false"
            ar_mins = str(cfg.get("auto_resume_minutes", "30")).strip() or "30"
            return (
                "auto_resume_status",
                f"⏱️ বর্তমান Auto-Resume: {'✅ ON (' + ar_mins + ' মিনিট)' if ar_on else '⛔ OFF'}\n"
                "পরিবর্তন করতে লিখুন: /auto_resume 30 অথবা /auto_resume off",
            )
        val = args[0].strip().lower()
        if val in ("off", "false", "0", "disable"):
            db.update_settings({"auto_resume_enabled": "false"})
            db.add_webhook_log("system", "telegram_cmd_auto_resume", 200, "Admin disabled auto_resume via Telegram")
            return "auto_resume_off", "⛔ Auto-Resume AI বন্ধ (OFF) করা হয়েছে। এখন থেকে ম্যানুয়ালি /resume করতে হবে।"
        if val in ("on", "true", "enable"):
            ar_mins = str(cfg.get("auto_resume_minutes", "30")).strip() or "30"
            db.update_settings({"auto_resume_enabled": "true"})
            db.add_webhook_log("system", "telegram_cmd_auto_resume", 200, f"Admin enabled auto_resume ({ar_mins}m) via Telegram")
            return "auto_resume_on", f"✅ Auto-Resume AI চালু করা হয়েছে ({ar_mins} মিনিট পর অটো-অন)।"
        if val.isdigit():
            mins = int(val)
            if mins < 5 or mins > 1440:
                return "auto_resume_invalid", "⚠️ মিনিট অবশ্যই ৫ থেকে ১৪৪০-এর মধ্যে হতে হবে (যেমন: /auto_resume 30)।"
            db.update_settings({"auto_resume_enabled": "true", "auto_resume_minutes": str(mins)})
            db.add_webhook_log("system", "telegram_cmd_auto_resume", 200, f"Admin set auto_resume={mins}m via Telegram")
            return "auto_resume_set", f"✅ Auto-Resume AI চালু ও সময় {mins} মিনিট সেট করা হয়েছে।"
        return "auto_resume_invalid", "⚠️ সঠিক ফরম্যাট: /auto_resume <৫-১৪৪০> অথবা /auto_resume on | off"

    if cmd == "/lang":
        valid_langs = {"bn": "বাংলা (bn)", "en": "English (en)", "auto": "Auto (কাস্টমারের ভাষা অনুযায়ী)"}
        if not args:
            cur = str(cfg.get("reply_language", "bn")).strip().lower() or "bn"
            return (
                "lang_status",
                f"🌐 বর্তমান AI ভাষা: {valid_langs.get(cur, cur)}\n"
                "পরিবর্তন করতে লিখুন: /lang bn | /lang en | /lang auto",
            )
        choice = args[0].strip().lower()
        if choice not in valid_langs:
            return "lang_invalid", "⚠️ সঠিক ফরম্যাট: /lang bn | /lang en | /lang auto"
        db.update_settings({"reply_language": choice})
        db.add_webhook_log("system", "telegram_cmd_lang", 200, f"Admin set reply_language={choice} via Telegram")
        return "lang_set", f"🌐 AI রিপ্লাইয়ের ভাষা পরিবর্তন করে {valid_langs[choice]} সেট করা হয়েছে।"

    if cmd == "/price_call":
        if not args:
            pr_on = str(cfg.get("price_call_redirect_enabled", "true")).strip().lower() != "false"
            pr_phone = (cfg.get("price_call_redirect_phone") or "").strip() or "সেট করা নেই"
            return (
                "price_call_status",
                f"📞 বর্তমান Price Direct-Call Redirect: {'✅ ON' if pr_on else '⛔ OFF'} ({pr_phone})\n"
                "পরিবর্তন করতে: /price_call on | off | 01743-945926",
            )
        val = args[0].strip()
        low = val.lower()
        if low in ("off", "false", "0", "disable"):
            db.update_settings({"price_call_redirect_enabled": "false"})
            db.add_webhook_log("system", "telegram_cmd_price_call", 200, "Admin disabled price_call_redirect via Telegram")
            return "price_call_off", "⛔ Price Direct-Call Redirect বন্ধ (OFF) করা হয়েছে।"
        if low in ("on", "true", "enable"):
            pr_phone = (cfg.get("price_call_redirect_phone") or "").strip() or "নির্ধারিত নম্বর"
            db.update_settings({"price_call_redirect_enabled": "true"})
            db.add_webhook_log("system", "telegram_cmd_price_call", 200, "Admin enabled price_call_redirect via Telegram")
            return "price_call_on", f"✅ Price Direct-Call Redirect চালু করা হয়েছে ({pr_phone})।"
        digits = re.sub(r"\D", "", val)
        if len(digits) >= 6 and len(val) <= 32:
            db.update_settings({"price_call_redirect_enabled": "true", "price_call_redirect_phone": val})
            db.add_webhook_log("system", "telegram_cmd_price_call", 200, f"Admin set price_call_redirect_phone={val} via Telegram")
            return "price_call_phone", f"📞 Price Direct-Call Redirect চালু ও কল নম্বর {val} সেট করা হয়েছে।"
        return "price_call_invalid", "⚠️ সঠিক ফরম্যাট: /price_call on | off | <ফোন নম্বর> (যেমন: /price_call 01743-945926)"

    if cmd in ("/ai_on", "/ai_off"):
        new_val = "true" if cmd == "/ai_on" else "false"
        db.update_settings({"ai_master_enabled": new_val})
        db.add_webhook_log(
            "system",
            "telegram_cmd_ai_toggle",
            200,
            f"Admin set ai_master_enabled={new_val} via Telegram",
        )
        if new_val == "true":
            return "ai_on", "✅ গ্লোবাল AI অটো-রিপ্লাই চালু করা হয়েছে।"
        return "ai_off", "⛔ গ্লোবাল AI অটো-রিপ্লাই বন্ধ (OFF) করা হয়েছে।"

    if cmd == "/ai_stats":
        hrs = int(args[0]) if args and args[0].isdigit() else 24
        return "ai_stats", _format_ai_stats(db, cfg, window_hours=hrs)

    if cmd == "/security":
        hrs = int(args[0]) if args and args[0].isdigit() else 24
        return "security", _format_security(db, window_hours=hrs)

    if cmd == "/cache_clear":
        cleared = reply_cache.faq_reply_cache.invalidate_all()
        db.add_webhook_log(
            "system",
            "telegram_cmd_cache_clear",
            200,
            f"Admin cleared {cleared} cached FAQ replies via Telegram",
        )
        return "cache_clear", f"🧹 Semantic FAQ রিপ্লাই ক্যাশ ক্লিয়ার করা হয়েছে ({cleared}টি এন্ট্রি মুছে ফেলা হয়েছে)।"

    if cmd == "/weekly":
        metrics = weekly_report.collect_weekly_metrics(db)
        return "weekly", weekly_report.format_weekly_report_bn(metrics, business_name)

    if cmd == "/digest":
        res = await daily_digest.send_daily_digest_if_due(db, force=True)
        if res.get("sent"):
            return "digest", "✅ আজকের ডেইলি ডাইজেস্ট পাঠানো হয়েছে।"
        return "digest", f"ℹ️ ডাইজেস্ট স্ট্যাটাস: {res.get('reason') or 'skipped'}"

    return "unknown", "❓ অজানা কমান্ড। সব কমান্ড দেখতে /help লিখুন।"


async def process_telegram_commands(
    db: Any,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Poll Telegram for authorized Admin commands, execute them, and reply."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("telegram_commands_enabled", "true") == "false":
        return {"enabled": False, "polled": 0, "executed": 0, "unauthorized": 0}

    bot_token = (settings.get("telegram_bot_token") or "").strip()
    allowed_chat_id = (settings.get("telegram_chat_id") or "").strip()
    if not bot_token or not allowed_chat_id:
        return {
            "enabled": True,
            "configured": False,
            "polled": 0,
            "executed": 0,
            "unauthorized": 0,
        }

    last_id = _get_last_update_id(db)
    offset = last_id + 1 if last_id > 0 else 0
    try:
        updates = await fetch_telegram_updates(
            bot_token=bot_token,
            offset=offset,
            http_client=http_client,
        )
    except Exception as exc:
        logger.warning("Telegram command poll failed: %s", exc)
        return {
            "enabled": True,
            "configured": True,
            "polled": 0,
            "executed": 0,
            "unauthorized": 0,
            "error": str(exc)[:200],
        }

    max_update_id = last_id
    executed = 0
    unauthorized = 0
    actions: list[str] = []

    for upd in updates:
        uid = int(upd.get("update_id") or 0)
        if uid > max_update_id:
            max_update_id = uid
        msg = upd.get("message") or {}
        if not isinstance(msg, dict):
            continue
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") if isinstance(chat, dict) else "").strip()
        text = str(msg.get("text") or "").strip()
        if not text.startswith("/"):
            continue

        if chat_id != allowed_chat_id:
            unauthorized += 1
            db.add_webhook_log(
                "telegram",
                "telegram_cmd_unauthorized",
                403,
                f"Ignored unauthorized Telegram command from chat_id={chat_id or 'unknown'}",
            )
            continue

        action, reply_text = await handle_admin_command(db, text, settings=settings)
        actions.append(action)
        executed += 1
        if reply_text:
            try:
                await telegram_client.send_telegram_alert(
                    bot_token=bot_token,
                    chat_id=allowed_chat_id,
                    text=reply_text,
                    http_client=http_client,
                )
            except Exception as exc:
                logger.warning("Failed sending Telegram command reply: %s", exc)

    if max_update_id > last_id:
        _set_last_update_id(db, max_update_id)

    return {
        "enabled": True,
        "configured": True,
        "polled": len(updates),
        "executed": executed,
        "unauthorized": unauthorized,
        "actions": actions,
        "last_update_id": max_update_id,
    }
