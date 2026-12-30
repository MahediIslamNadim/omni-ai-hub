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

from app import daily_digest, database as _db_mod, knowledge_gaps, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("telegram_commands_enabled", "true")

logger = logging.getLogger("omni_ai_hub.telegram_commands")

_TEACH_CMD_RE = re.compile(r"^/teach(?:@\S+)?\s+(\d+)\s+(.+)$", re.DOTALL | re.IGNORECASE)
_KB_CMD_RE = re.compile(r"^/kb(?:@\S+)?\s+(.+)$", re.DOTALL | re.IGNORECASE)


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


def _format_help(business_name: str) -> str:
    return (
        f"🤖 [{business_name or 'OmniAI Hub'} — Telegram Admin Commands]\n"
        "/status — লাইভ সিস্টেম ও আজকের রিপোর্ট\n"
        "/paused — AI পজ থাকা কাস্টমারদের তালিকা (ID সহ)\n"
        "/leads — সাম্প্রতিক ১০টি লিড ও অ্যাপয়েন্টমেন্ট\n"
        "/gaps — উত্তরহীন ওপেন Knowledge Gaps তালিকা\n"
        "/teach <id> <উত্তর> — গ্যাপের উত্তর সরাসরি Knowledge Base-এ যোগ করুন\n"
        "/dismiss <id> — অপ্রয়োজনীয় Knowledge Gap বাদ দিন\n"
        "/kb <শিরোনাম> | <উত্তর> — নতুন FAQ সরাসরি Knowledge Base-এ যোগ করুন\n"
        "/resume <id> — নির্দিষ্ট কাস্টমারের AI পুনরায় চালু করুন\n"
        "/pause <id> — নির্দিষ্ট কাস্টমারের AI পজ করুন\n"
        "/ai_on — গ্লোবাল AI চালু করুন\n"
        "/ai_off — গ্লোবাল AI বন্ধ করুন\n"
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
        leads_today = int(
            conn.execute(
                "SELECT COUNT(*) FROM leads WHERE created_at LIKE ?",
                (f"{today_prefix}%",),
            ).fetchone()[0]
        )
    return (
        f"📊 [LIVE STATUS] {settings.get('business_name') or 'OmniAI Hub'}\n"
        f"Global AI: {'✅ ON' if ai_on else '⛔ OFF'}\n"
        f"AI Paused Chats: {paused_cnt} | ওপেন Knowledge Gaps: {open_gaps_cnt}\n"
        f"আজকের ইনবাউন্ড: {inbound_today} | AI রিপ্লাই: {ai_today} | অ্যাডমিন: {human_today}\n"
        f"আজকের নতুন লিড/বুকিং: {leads_today}\n"
        f"ব্যর্থ আউটবাউন্ড (আজ): {failed_today}"
    )


def _format_paused(db: Any) -> str:
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, platform, external_id, display_name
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
        name = r["display_name"] or r["external_id"] or f"Contact #{r['id']}"
        lines.append(f"• #{r['id']} — {name} ({str(r['platform']).upper()})")
    lines.append("\nচালু করতে লিখুন: /resume <id>")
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

    if cmd == "/paused":
        return "paused", _format_paused(db)

    if cmd == "/leads":
        return "leads", _format_leads(db)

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
