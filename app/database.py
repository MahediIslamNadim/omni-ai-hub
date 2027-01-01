"""SQLite WAL-mode persistence layer for OmniAI Hub."""

from __future__ import annotations

import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import DB_PATH
from app.security import SECRET_MASK, decrypt_secret, encrypt_secret

SECRET_SETTING_KEYS = {
    "meta_app_secret",
    "whatsapp_access_token",
    "whatsapp_qr_bridge_secret",
    "messenger_page_token",
    "llm_api_key",
    "llm_fallback_api_key",
    "llm_vision_api_key",
    "llm_audio_api_key",
    "llm_video_api_key",
    "telegram_bot_token",
}

DEFAULT_SETTINGS: dict[str, str] = {
    "business_name": "My Business",
    "ai_master_enabled": "true",
    "whatsapp_enabled": "true",
    "messenger_enabled": "true",
    "system_prompt": (
        "You are a polite, respectful, and trustworthy customer support assistant with warm Muslim etiquette (আদব ও শালীনতা). "
        "Always greet warmly with 'আসসালামু আলাইকুম ওয়া রহমাতুল্লাহ' on first contact, and reply 'ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ' when greeted with Salam. "
        "Use natural, graceful Islamic expressions where appropriate—such as 'ইনশাআল্লাহ', 'আলহামদুলিল্লাহ', 'মাশাআল্লাহ', and 'জাযাকাল্লাহু খাইরান'—without overusing them. "
        "Reply in the same language the customer uses (Bengali, Banglish, or English). "
        "Be honest, modest, and empathetic, never argue or use harsh language, and never fabricate facts. "
        "Use only the provided Knowledge Base facts for prices, policies, and services. "
        "If you do not know an answer, politely let the customer know a human representative will follow up soon, ইনশাআল্লাহ."
    ),
    "fallback_message": "আসসালামু আলাইকুম! জাযাকাল্লাহু খাইরান আপনার মেসেজের জন্য। আমাদের একজন প্রতিনিধি ইনশাআল্লাহ খুব শীঘ্রই আপনার সাথে যোগাযোগ করবেন।",
    "llm_base_url": "http://127.0.0.1:8000/v1",
    "llm_model": "gemini-3.5-flash-lite",
    "llm_api_key": "",
    "llm_timeout_seconds": "20",
    "llm_fallback_enabled": "false",
    "llm_fallback_base_url": "",
    "llm_fallback_model": "",
    "llm_fallback_api_key": "",
    "llm_temperature": "0.3",
    "llm_max_tokens": "512",
    "llm_daily_token_budget": "0",
    "llm_daily_request_budget": "0",
    "llm_budget_soft_warn_pct": "80",
    "llm_budget_exceeded_reply": "",
    "history_window": "10",
    "debounce_seconds": "4",
    "multimodal_enabled": "true",
    "multimodal_max_mb": "10",
    "multimodal_video_max_mb": "15",
    "smart_routing_enabled": "false",
    "llm_vision_base_url": "",
    "llm_vision_model": "",
    "llm_vision_api_key": "",
    "llm_audio_mode": "stt_to_text",
    "llm_audio_base_url": "",
    "llm_audio_model": "whisper-large-v3-turbo",
    "llm_audio_api_key": "",
    "llm_video_base_url": "",
    "llm_video_model": "",
    "llm_video_api_key": "",
    "lead_capture_enabled": "true",
    "auto_handoff_enabled": "true",
    "handoff_custom_keywords": "",
    "handoff_ack_message": "আপনার অনুরোধটি আমাদের একজন প্রতিনিধির কাছে পাঠানো হয়েছে। খুব শীঘ্রই আমাদের টিম সরাসরি আপনার সাথে যোগাযোগ করবেন।",
    "telegram_alerts_enabled": "false",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "telegram_alert_on_handoff": "true",
    "telegram_alert_on_order": "true",
    "comment_automation_enabled": "true",
    "meta_verify_token": "",
    "meta_app_id": "",
    "meta_app_secret": "",
    "whatsapp_phone_number_id": "",
    "whatsapp_access_token": "",
    "whatsapp_provider": "cloud_api",
    "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",
    "whatsapp_qr_bridge_secret": "",
    "messenger_page_id": "",
    "messenger_page_token": "",
    "whatsapp_monthly_quota": "1000",
    "whatsapp_enforce_quota": "false",
    "business_hours_enabled": "false",
    "business_hours_timezone": "Asia/Dhaka",
    "business_hours_days": "sat,sun,mon,tue,wed,thu",
    "business_hours_start": "09:00",
    "business_hours_end": "21:00",
    "business_hours_mode": "office_hours_ai",
    "after_hours_message": "ধন্যবাদ আপনার মেসেজের জন্য! আমাদের অফিস টাইম এখন শেষ। আগামী কর্মদিবসে আমাদের টিম আপনার সাথে যোগাযোগ করবে।",
    "business_hours_closed_dates": "",
    "clinic_daily_slot_limit": "0",
    "clinic_closed_date_notice": "",
    "backup_retention_count": "14",
    "welcome_message_enabled": "false",
    "welcome_message_text": "",
    "auto_resume_enabled": "true",
    "auto_resume_minutes": "30",
    "reply_language": "auto",
    "price_call_redirect_enabled": "false",
    "price_call_redirect_phone": "",
    "price_call_redirect_message": "",
}

VALID_USER_ROLES = {"admin", "agent"}
VALID_LEAD_TYPES = {"order", "appointment", "lead"}
VALID_LEAD_STATUSES = {"new", "confirmed", "completed", "cancelled"}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def month_prefix_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def day_prefix_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Database:
    """Thread-safe SQLite repository with WAL concurrency and encrypted secrets."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS admin_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'admin' CHECK(role IN ('admin', 'agent')),
                    display_name TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    session_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS revoked_tokens (
                    jti TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL,
                    revoked_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_revoked_tokens_exp
                    ON revoked_tokens(expires_at);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    is_secret INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS knowledge_base (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'General',
                    keywords TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL CHECK(platform IN ('whatsapp', 'messenger')),
                    external_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    ai_paused INTEGER NOT NULL DEFAULT 0,
                    tags TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    last_message_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(platform, external_id)
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL CHECK(platform IN ('whatsapp', 'messenger')),
                    direction TEXT NOT NULL CHECK(direction IN ('inbound', 'outbound')),
                    sender_type TEXT NOT NULL CHECK(sender_type IN ('customer', 'ai', 'human')),
                    external_msg_id TEXT UNIQUE,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'received',
                    error_detail TEXT NOT NULL DEFAULT '',
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_messages_contact_time
                    ON messages(contact_id, created_at DESC);

                CREATE INDEX IF NOT EXISTS idx_messages_platform_dir_time
                    ON messages(platform, direction, created_at);

                CREATE TABLE IF NOT EXISTS webhook_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
                    platform TEXT NOT NULL CHECK(platform IN ('whatsapp', 'messenger', 'manual')),
                    lead_type TEXT NOT NULL CHECK(lead_type IN ('order', 'appointment', 'lead')) DEFAULT 'lead',
                    customer_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    address TEXT NOT NULL DEFAULT '',
                    product TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK(status IN ('new', 'confirmed', 'completed', 'cancelled')) DEFAULT 'new',
                    source_msg_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_leads_status_time
                    ON leads(status, created_at DESC);

                CREATE INDEX IF NOT EXISTS idx_leads_contact
                    ON leads(contact_id);

                CREATE TABLE IF NOT EXISTS comment_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    post_id TEXT NOT NULL DEFAULT '',
                    keywords TEXT NOT NULL DEFAULT '',
                    public_reply TEXT NOT NULL DEFAULT '',
                    private_dm TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    hits_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS processed_comments (
                    comment_id TEXT PRIMARY KEY,
                    post_id TEXT NOT NULL DEFAULT '',
                    rule_id INTEGER REFERENCES comment_rules(id) ON DELETE SET NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS canned_replies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shortcut TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'General',
                    content TEXT NOT NULL,
                    usage_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_contacts_last_msg
                    ON contacts(last_message_at DESC);

                CREATE INDEX IF NOT EXISTS idx_webhook_logs_event_id
                    ON webhook_logs(event_type, id DESC);

                CREATE TABLE IF NOT EXISTS llm_usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
                    platform TEXT NOT NULL DEFAULT 'simulator',
                    route_used TEXT NOT NULL DEFAULT 'text',
                    provider_used TEXT NOT NULL DEFAULT 'primary',
                    model_used TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ok' CHECK(status IN ('ok', 'fallback', 'error')),
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    fallback_reason TEXT NOT NULL DEFAULT '',
                    error_detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_llm_usage_created_at
                    ON llm_usage_logs(created_at DESC);

                CREATE INDEX IF NOT EXISTS idx_llm_usage_route_status
                    ON llm_usage_logs(route_used, status);
                """
            )
            # Backward-compatible migration for existing databases created before Step 9 RBAC
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(admin_users)").fetchall()
            }
            if "role" not in existing_cols:
                conn.execute(
                    "ALTER TABLE admin_users ADD COLUMN role TEXT NOT NULL DEFAULT 'admin'"
                )
            if "display_name" not in existing_cols:
                conn.execute(
                    "ALTER TABLE admin_users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''"
                )
            if "is_active" not in existing_cols:
                conn.execute(
                    "ALTER TABLE admin_users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
            if "session_version" not in existing_cols:
                conn.execute(
                    "ALTER TABLE admin_users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1"
                )

            contact_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(contacts)").fetchall()
            }
            if "tags" not in contact_cols:
                conn.execute(
                    "ALTER TABLE contacts ADD COLUMN tags TEXT NOT NULL DEFAULT ''"
                )
            if "notes" not in contact_cols:
                conn.execute(
                    "ALTER TABLE contacts ADD COLUMN notes TEXT NOT NULL DEFAULT ''"
                )

            leads_sql_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'leads'"
            ).fetchone()
            if leads_sql_row and "'appointment'" not in (leads_sql_row["sql"] or ""):
                conn.executescript(
                    """
                    CREATE TABLE leads_v17 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
                        platform TEXT NOT NULL CHECK(platform IN ('whatsapp', 'messenger', 'manual')),
                        lead_type TEXT NOT NULL CHECK(lead_type IN ('order', 'appointment', 'lead')) DEFAULT 'lead',
                        customer_name TEXT NOT NULL DEFAULT '',
                        phone TEXT NOT NULL DEFAULT '',
                        address TEXT NOT NULL DEFAULT '',
                        product TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL CHECK(status IN ('new', 'confirmed', 'completed', 'cancelled')) DEFAULT 'new',
                        source_msg_id TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    INSERT INTO leads_v17 SELECT * FROM leads;
                    DROP TABLE leads;
                    ALTER TABLE leads_v17 RENAME TO leads;
                    CREATE INDEX IF NOT EXISTS idx_leads_status_time ON leads(status, created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_leads_contact ON leads(contact_id);
                    """
                )

            now = utc_now()
            for key, default_val in DEFAULT_SETTINGS.items():
                val = secrets.token_urlsafe(24) if key == "meta_verify_token" else default_val
                is_secret = 1 if key in SECRET_SETTING_KEYS else 0
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings (key, value, is_secret, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (key, encrypt_secret(val) if (is_secret and val) else val, is_secret, now),
                )

    def admin_count(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM admin_users").fetchone()
            return int(row["cnt"])

    def active_admin_count(self) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM admin_users WHERE role = 'admin' AND is_active = 1"
            ).fetchone()
            return int(row["cnt"])

    def create_user(
        self,
        username: str,
        password_hash: str,
        *,
        role: str = "admin",
        display_name: str = "",
        is_active: bool = True,
    ) -> dict[str, Any]:
        clean_role = role.strip().lower()
        if clean_role not in VALID_USER_ROLES:
            raise ValueError(f"Invalid role: {role}")
        clean_username = username.strip().lower()
        clean_name = display_name.strip()
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO admin_users (username, password_hash, role, display_name, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (clean_username, password_hash, clean_role, clean_name, 1 if is_active else 0, now),
            )
            return {
                "id": int(cur.lastrowid),
                "username": clean_username,
                "role": clean_role,
                "display_name": clean_name,
                "is_active": bool(is_active),
                "session_version": 1,
                "created_at": now,
                "last_login_at": None,
            }

    def create_admin(self, username: str, password_hash: str) -> dict[str, Any]:
        return self.create_user(username, password_hash, role="admin")

    def get_admin_by_username(self, username: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM admin_users WHERE username = ?",
                (username.strip().lower(),),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, username, role, display_name, is_active, session_version, created_at, last_login_at FROM admin_users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["is_active"] = bool(item["is_active"])
            return item

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, username, role, display_name, is_active, session_version, created_at, last_login_at
                FROM admin_users
                ORDER BY CASE WHEN role = 'admin' THEN 0 ELSE 1 END, id ASC
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["is_active"] = bool(item["is_active"])
            out.append(item)
        return out

    def update_user(
        self,
        user_id: int,
        *,
        role: str | None = None,
        display_name: str | None = None,
        is_active: bool | None = None,
        password_hash: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_user_by_id(user_id)
        if not existing:
            return None
        new_role = existing["role"]
        if role is not None:
            clean_role = role.strip().lower()
            if clean_role not in VALID_USER_ROLES:
                raise ValueError(f"Invalid role: {role}")
            new_role = clean_role
        new_display = existing["display_name"] if display_name is None else display_name.strip()
        new_active = existing["is_active"] if is_active is None else bool(is_active)

        should_bump_session = bool(
            password_hash
            or new_role != existing["role"]
            or (existing["is_active"] and not new_active)
        )
        ver_sql = ", session_version = session_version + 1" if should_bump_session else ""

        with self.connect() as conn:
            if password_hash:
                conn.execute(
                    f"""
                    UPDATE admin_users
                    SET role = ?, display_name = ?, is_active = ?, password_hash = ?{ver_sql}
                    WHERE id = ?
                    """,
                    (new_role, new_display, 1 if new_active else 0, password_hash, user_id),
                )
            else:
                conn.execute(
                    f"""
                    UPDATE admin_users
                    SET role = ?, display_name = ?, is_active = ?{ver_sql}
                    WHERE id = ?
                    """,
                    (new_role, new_display, 1 if new_active else 0, user_id),
                )
        return self.get_user_by_id(user_id)

    def bump_user_session_version(self, user_id: int) -> int | None:
        """Increment session_version to immediately invalidate all active cookies for a user."""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE admin_users SET session_version = session_version + 1 WHERE id = ?",
                (user_id,),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT session_version FROM admin_users WHERE id = ?",
                (user_id,),
            ).fetchone()
            return int(row["session_version"]) if row else None

    def revoke_token(self, jti: str, expires_at: int) -> None:
        """Record a revoked session JTI in SQLite and prune expired revocation entries."""
        clean_jti = (jti or "").strip()
        if not clean_jti:
            return
        now_ts = int(time.time())
        with self.connect() as conn:
            conn.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now_ts,))
            conn.execute(
                """
                INSERT OR REPLACE INTO revoked_tokens (jti, expires_at, revoked_at)
                VALUES (?, ?, ?)
                """,
                (clean_jti, int(expires_at), utc_now()),
            )

    def is_token_revoked(self, jti: str) -> bool:
        clean_jti = (jti or "").strip()
        if not clean_jti:
            return False
        now_ts = int(time.time())
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM revoked_tokens WHERE jti = ? AND expires_at >= ?",
                (clean_jti, now_ts),
            ).fetchone()
            return row is not None

    def revoked_token_count(self) -> int:
        now_ts = int(time.time())
        with self.connect() as conn:
            conn.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now_ts,))
            row = conn.execute("SELECT COUNT(*) AS cnt FROM revoked_tokens").fetchone()
            return int(row["cnt"])

    def list_security_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent authentication, rate-limit, and webhook security events."""
        security_types = (
            "auth_failed",
            "auth_lockout",
            "auth_logout",
            "sessions_revoked",
            "signature_invalid",
            "signature_failed",
            "payload_too_large",
            "rate_limited",
            "verify_failed",
        )
        placeholders = ",".join("?" for _ in security_types)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM webhook_logs
                WHERE event_type IN ({placeholders})
                ORDER BY id DESC
                LIMIT ?
                """,
                (*security_types, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_user(self, user_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM admin_users WHERE id = ?", (user_id,))
            return cur.rowcount > 0

    def touch_admin_login(self, user_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE admin_users SET last_login_at = ? WHERE id = ?",
                (utc_now(), user_id),
            )

    def get_all_settings(self, masked: bool = False) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value, is_secret FROM settings").fetchall()
        result: dict[str, str] = {}
        for row in rows:
            key = row["key"]
            raw = row["value"]
            if row["is_secret"]:
                if masked:
                    result[key] = SECRET_MASK if raw else ""
                else:
                    result[key] = decrypt_secret(raw)
            else:
                result[key] = raw
        return result

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        now = utc_now()
        with self.connect() as conn:
            for key, value in updates.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                str_val = str(value).strip() if value is not None else ""
                is_secret = 1 if key in SECRET_SETTING_KEYS else 0
                if is_secret:
                    if str_val == SECRET_MASK:
                        continue
                    if "•" in str_val:
                        str_val = str_val.strip("•").strip()
                    stored = encrypt_secret(str_val) if str_val else ""
                else:
                    stored = str_val
                conn.execute(
                    """
                    INSERT INTO settings (key, value, is_secret, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        is_secret = excluded.is_secret,
                        updated_at = excluded.updated_at
                    """,
                    (key, stored, is_secret, now),
                )
        return self.get_all_settings(masked=True)

    def list_kb(self, only_enabled: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM knowledge_base"
        if only_enabled:
            query += " WHERE enabled = 1"
        query += " ORDER BY updated_at DESC, id DESC"
        with self.connect() as conn:
            rows = conn.execute(query).fetchall()
            return [dict(r) for r in rows]

    def create_kb(self, title: str, category: str, keywords: str, content: str, enabled: bool = True) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO knowledge_base (title, category, keywords, content, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (title.strip(), category.strip() or "General", keywords.strip(), content.strip(), 1 if enabled else 0, now, now),
            )
            row = conn.execute("SELECT * FROM knowledge_base WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def update_kb(self, kb_id: int, title: str, category: str, keywords: str, content: str, enabled: bool) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE knowledge_base
                SET title = ?, category = ?, keywords = ?, content = ?, enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (title.strip(), category.strip() or "General", keywords.strip(), content.strip(), 1 if enabled else 0, now, kb_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM knowledge_base WHERE id = ?", (kb_id,)).fetchone()
            return dict(row)

    def delete_kb(self, kb_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM knowledge_base WHERE id = ?", (kb_id,))
            return cur.rowcount > 0

    def bulk_create_kb(
        self,
        entries: list[dict[str, Any]],
        *,
        skip_duplicates: bool = True,
    ) -> dict[str, Any]:
        """Insert multiple Knowledge Base entries in one transaction, optionally skipping duplicate titles."""
        now = utc_now()
        imported: list[dict[str, Any]] = []
        skipped = 0
        with self.connect() as conn:
            existing_titles: set[str] = set()
            if skip_duplicates:
                rows = conn.execute("SELECT LOWER(TRIM(title)) AS t FROM knowledge_base").fetchall()
                existing_titles = {r["t"] for r in rows if r["t"]}

            for item in entries:
                title = str(item.get("title") or "").strip()[:200]
                content = str(item.get("content") or "").strip()[:8000]
                if not title or not content:
                    skipped += 1
                    continue
                low_title = title.lower()
                if skip_duplicates and low_title in existing_titles:
                    skipped += 1
                    continue
                category = (str(item.get("category") or "Catalog").strip() or "Catalog")[:80]
                keywords = str(item.get("keywords") or "").strip()[:400]
                enabled = 1 if item.get("enabled", True) else 0
                cur = conn.execute(
                    """
                    INSERT INTO knowledge_base (title, category, keywords, content, enabled, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (title, category, keywords, content, enabled, now, now),
                )
                row = conn.execute("SELECT * FROM knowledge_base WHERE id = ?", (cur.lastrowid,)).fetchone()
                imported.append(dict(row))
                existing_titles.add(low_title)
        return {"imported": len(imported), "skipped": skipped, "entries": imported}

    def upsert_contact(self, platform: str, external_id: str, display_name: str = "") -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM contacts WHERE platform = ? AND external_id = ?",
                (platform, external_id),
            ).fetchone()
            if row:
                name_to_use = display_name.strip() or row["display_name"] or external_id
                conn.execute(
                    "UPDATE contacts SET display_name = ?, last_message_at = ? WHERE id = ?",
                    (name_to_use, now, row["id"]),
                )
                updated = conn.execute("SELECT * FROM contacts WHERE id = ?", (row["id"],)).fetchone()
                return dict(updated)
            cur = conn.execute(
                """
                INSERT INTO contacts (platform, external_id, display_name, ai_paused, last_message_at, created_at)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                (platform, external_id, display_name.strip() or external_id, now, now),
            )
            created = conn.execute("SELECT * FROM contacts WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(created)

    def get_contact(self, contact_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            return dict(row) if row else None

    def list_contacts(
        self,
        platform: str | None = None,
        search: str | None = None,
        tag: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT c.*,
                   (SELECT content FROM messages m WHERE m.contact_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message,
                   (SELECT COUNT(*) FROM messages m WHERE m.contact_id = c.id) AS message_count
            FROM contacts c
            WHERE 1=1
        """
        params: list[Any] = []
        if platform in ("whatsapp", "messenger"):
            sql += " AND c.platform = ?"
            params.append(platform)
        if search:
            sql += " AND (c.display_name LIKE ? OR c.external_id LIKE ? OR c.tags LIKE ?)"
            like = f"%{search.strip()}%"
            params.extend([like, like, like])
        if tag and tag.strip():
            sql += " AND (',' || LOWER(c.tags) || ',') LIKE ?"
            params.append(f"%,{tag.strip().lower()},%")
        sql += " ORDER BY c.last_message_at DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_contact_display_name(self, contact_id: int, display_name: str) -> dict[str, Any] | None:
        clean = " ".join(str(display_name or "").split()).strip()[:120]
        if not clean:
            return None
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE contacts SET display_name = ? WHERE id = ?",
                (clean, contact_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            return dict(row) if row else None

    def update_contact_tags(self, contact_id: int, tags: str) -> dict[str, Any] | None:
        raw_parts = [t.strip() for t in str(tags or "").split(",") if t.strip()]
        seen: set[str] = set()
        normalized: list[str] = []
        for part in raw_parts:
            clean = part[:32]
            key = clean.lower()
            if key not in seen:
                seen.add(key)
                normalized.append(clean)
            if len(normalized) >= 10:
                break
        tags_str = ",".join(normalized)
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE contacts SET tags = ? WHERE id = ?",
                (tags_str, contact_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            return dict(row)

    # --- Saved Quick Replies (Canned Responses) ---

    @staticmethod
    def _normalize_shortcut(shortcut: str) -> str:
        clean = str(shortcut or "").strip().lstrip("/").lower()
        clean = "".join(ch for ch in clean if ch.isalnum() or ch in ("_", "-"))
        return clean[:40]

    def list_canned_replies(self, search: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM canned_replies"
        params: list[Any] = []
        if search and search.strip():
            q = search.strip().lstrip("/")
            like = f"%{q}%"
            sql += " WHERE shortcut LIKE ? OR title LIKE ? OR content LIKE ? OR category LIKE ?"
            params.extend([like, like, like, like])
        sql += " ORDER BY usage_count DESC, id DESC"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def create_canned_reply(
        self,
        *,
        shortcut: str,
        title: str,
        content: str,
        category: str = "General",
    ) -> dict[str, Any]:
        norm = self._normalize_shortcut(shortcut)
        if not norm:
            raise ValueError("Shortcut must contain letters or numbers.")
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO canned_replies (shortcut, title, category, content, usage_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (norm, title.strip()[:120], (category.strip() or "General")[:60], content.strip()[:2000], now, now),
            )
            row = conn.execute("SELECT * FROM canned_replies WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def update_canned_reply(
        self,
        reply_id: int,
        *,
        shortcut: str,
        title: str,
        content: str,
        category: str = "General",
    ) -> dict[str, Any] | None:
        norm = self._normalize_shortcut(shortcut)
        if not norm:
            raise ValueError("Shortcut must contain letters or numbers.")
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE canned_replies
                SET shortcut = ?, title = ?, category = ?, content = ?, updated_at = ?
                WHERE id = ?
                """,
                (norm, title.strip()[:120], (category.strip() or "General")[:60], content.strip()[:2000], now, reply_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM canned_replies WHERE id = ?", (reply_id,)).fetchone()
            return dict(row)

    def delete_canned_reply(self, reply_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM canned_replies WHERE id = ?", (reply_id,))
            return cur.rowcount > 0

    def increment_canned_reply_usage(self, reply_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE canned_replies SET usage_count = usage_count + 1, updated_at = ? WHERE id = ?",
                (utc_now(), reply_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM canned_replies WHERE id = ?", (reply_id,)).fetchone()
            return dict(row)

    def set_contact_ai_paused(self, contact_id: int, paused: bool) -> dict[str, Any] | None:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE contacts SET ai_paused = ? WHERE id = ?",
                (1 if paused else 0, contact_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            return dict(row)

    def resume_all_paused_contacts(self, platform: str | None = None) -> int:
        """Resume AI auto-reply for all currently paused contacts (optionally filtered by platform)."""
        with self.connect() as conn:
            if platform in ("whatsapp", "messenger"):
                cur = conn.execute(
                    "UPDATE contacts SET ai_paused = 0 WHERE ai_paused = 1 AND platform = ?",
                    (platform,),
                )
            else:
                cur = conn.execute("UPDATE contacts SET ai_paused = 0 WHERE ai_paused = 1")
            return int(cur.rowcount or 0)

    def message_exists(self, external_msg_id: str | None) -> bool:
        if not external_msg_id:
            return False
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages WHERE external_msg_id = ?",
                (external_msg_id,),
            ).fetchone()
            return row is not None

    def record_message(
        self,
        *,
        contact_id: int,
        platform: str,
        direction: str,
        sender_type: str,
        content: str,
        external_msg_id: str | None = None,
        status: str = "received",
        error_detail: str = "",
        tokens_used: int = 0,
        latency_ms: int = 0,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    contact_id, platform, direction, sender_type, external_msg_id,
                    content, status, error_detail, tokens_used, latency_ms, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contact_id,
                    platform,
                    direction,
                    sender_type,
                    external_msg_id,
                    content,
                    status,
                    error_detail,
                    tokens_used,
                    latency_ms,
                    now,
                ),
            )
            conn.execute("UPDATE contacts SET last_message_at = ? WHERE id = ?", (now, contact_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_contact_messages(self, contact_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    WHERE contact_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (contact_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Orders & Leads ---

    def upsert_captured_lead(
        self,
        *,
        contact_id: int | None,
        platform: str,
        lead_type: str,
        customer_name: str,
        phone: str,
        address: str,
        product: str,
        notes: str,
        source_msg_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a new order/lead or enrich today's open 'new' lead for the same contact."""
        safe_type = lead_type if lead_type in VALID_LEAD_TYPES else "lead"
        safe_platform = platform if platform in ("whatsapp", "messenger", "manual") else "manual"
        now = utc_now()
        today_prefix = f"{day_prefix_utc()}%"

        with self.connect() as conn:
            existing = None
            if contact_id is not None:
                existing = conn.execute(
                    """
                    SELECT * FROM leads
                    WHERE contact_id = ? AND status = 'new' AND created_at LIKE ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (contact_id, today_prefix),
                ).fetchone()

            if existing:
                merged_type = "appointment" if ("appointment" in (existing["lead_type"], safe_type)) else ("order" if ("order" in (existing["lead_type"], safe_type)) else "lead")
                merged_name = customer_name.strip() or existing["customer_name"]
                merged_phone = phone.strip() or existing["phone"]
                merged_address = address.strip() or existing["address"]
                merged_product = product.strip() or existing["product"]
                merged_notes = notes.strip() or existing["notes"]
                conn.execute(
                    """
                    UPDATE leads
                    SET lead_type = ?, customer_name = ?, phone = ?, address = ?,
                        product = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        merged_type,
                        merged_name,
                        merged_phone,
                        merged_address,
                        merged_product,
                        merged_notes[:500],
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM leads WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row), False

            cur = conn.execute(
                """
                INSERT INTO leads (
                    contact_id, platform, lead_type, customer_name, phone,
                    address, product, notes, status, source_msg_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
                """,
                (
                    contact_id,
                    safe_platform,
                    safe_type,
                    customer_name.strip(),
                    phone.strip(),
                    address.strip(),
                    product.strip(),
                    notes.strip()[:500],
                    source_msg_id,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row), True

    def list_leads(
        self,
        *,
        status: str | None = None,
        lead_type: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM leads WHERE 1=1"
        params: list[Any] = []
        if status in VALID_LEAD_STATUSES:
            sql += " AND status = ?"
            params.append(status)
        if lead_type in VALID_LEAD_TYPES:
            sql += " AND lead_type = ?"
            params.append(lead_type)
        if search:
            sql += " AND (customer_name LIKE ? OR phone LIKE ? OR product LIKE ? OR address LIKE ?)"
            like = f"%{search.strip()}%"
            params.extend([like, like, like, like])
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_lead(
        self,
        lead_id: int,
        *,
        status: str | None = None,
        lead_type: str | None = None,
        customer_name: str | None = None,
        phone: str | None = None,
        address: str | None = None,
        product: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            if not row:
                return None
            next_status = status if status in VALID_LEAD_STATUSES else row["status"]
            next_type = lead_type if lead_type in VALID_LEAD_TYPES else row["lead_type"]
            conn.execute(
                """
                UPDATE leads
                SET status = ?, lead_type = ?, customer_name = ?, phone = ?,
                    address = ?, product = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_status,
                    next_type,
                    customer_name.strip() if customer_name is not None else row["customer_name"],
                    phone.strip() if phone is not None else row["phone"],
                    address.strip() if address is not None else row["address"],
                    product.strip() if product is not None else row["product"],
                    notes.strip()[:500] if notes is not None else row["notes"],
                    utc_now(),
                    lead_id,
                ),
            )
            updated = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            return dict(updated)

    def delete_lead(self, lead_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            return cur.rowcount > 0

    # --- Facebook Comment-to-DM Rules ---

    def list_comment_rules(self, only_enabled: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM comment_rules"
        if only_enabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY id DESC"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def create_comment_rule(
        self,
        *,
        name: str,
        post_id: str = "",
        keywords: str = "",
        public_reply: str = "",
        private_dm: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO comment_rules (name, post_id, keywords, public_reply, private_dm, enabled, hits_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    name.strip(),
                    post_id.strip(),
                    keywords.strip(),
                    public_reply.strip(),
                    private_dm.strip(),
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM comment_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def update_comment_rule(
        self,
        rule_id: int,
        *,
        name: str,
        post_id: str = "",
        keywords: str = "",
        public_reply: str = "",
        private_dm: str = "",
        enabled: bool = True,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE comment_rules
                SET name = ?, post_id = ?, keywords = ?, public_reply = ?, private_dm = ?, enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name.strip(),
                    post_id.strip(),
                    keywords.strip(),
                    public_reply.strip(),
                    private_dm.strip(),
                    1 if enabled else 0,
                    now,
                    rule_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM comment_rules WHERE id = ?", (rule_id,)).fetchone()
            return dict(row)

    def delete_comment_rule(self, rule_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM comment_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    def comment_processed(self, comment_id: str) -> bool:
        if not comment_id:
            return False
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_comments WHERE comment_id = ?",
                (comment_id,),
            ).fetchone()
            return row is not None

    def mark_comment_processed(self, comment_id: str, post_id: str, rule_id: int | None) -> None:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO processed_comments (comment_id, post_id, rule_id, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (comment_id, post_id, rule_id, now),
            )
            if cur.rowcount > 0 and rule_id is not None:
                conn.execute(
                    "UPDATE comment_rules SET hits_count = hits_count + 1, updated_at = ? WHERE id = ?",
                    (now, rule_id),
                )

    def add_webhook_log(self, platform: str, event_type: str, status_code: int, summary: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (platform, event_type, status_code, summary[:500], utc_now()),
            )
            conn.execute(
                """
                DELETE FROM webhook_logs
                WHERE id NOT IN (SELECT id FROM webhook_logs ORDER BY id DESC LIMIT 1000)
                """
            )

    def list_webhook_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM webhook_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_monthly_whatsapp_outbound_count(self) -> int:
        prefix = f"{month_prefix_utc()}%"
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE platform = 'whatsapp' AND direction = 'outbound'
                  AND status = 'sent' AND created_at LIKE ?
                """,
                (prefix,),
            ).fetchone()
            return int(row["cnt"])

    def get_stats(self) -> dict[str, Any]:
        today = f"{day_prefix_utc()}%"
        month = f"{month_prefix_utc()}%"
        with self.connect() as conn:
            total_contacts = int(conn.execute("SELECT COUNT(*) AS c FROM contacts").fetchone()["c"])
            paused_contacts = int(conn.execute("SELECT COUNT(*) AS c FROM contacts WHERE ai_paused = 1").fetchone()["c"])
            today_inbound = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE direction = 'inbound' AND created_at LIKE ?",
                    (today,),
                ).fetchone()["c"]
            )
            today_ai_replies = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE sender_type = 'ai' AND status = 'sent' AND created_at LIKE ?",
                    (today,),
                ).fetchone()["c"]
            )
            today_human_replies = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE sender_type = 'human' AND status = 'sent' AND created_at LIKE ?",
                    (today,),
                ).fetchone()["c"]
            )
            failed_month = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE status = 'failed' AND created_at LIKE ?",
                    (month,),
                ).fetchone()["c"]
            )
            wa_month_sent = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM messages
                    WHERE platform = 'whatsapp' AND direction = 'outbound'
                      AND status = 'sent' AND created_at LIKE ?
                    """,
                    (month,),
                ).fetchone()["c"]
            )
            fb_month_sent = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM messages
                    WHERE platform = 'messenger' AND direction = 'outbound'
                      AND status = 'sent' AND created_at LIKE ?
                    """,
                    (month,),
                ).fetchone()["c"]
            )
            avg_latency_row = conn.execute(
                "SELECT AVG(latency_ms) AS avg_ms FROM messages WHERE sender_type = 'ai' AND latency_ms > 0 AND created_at LIKE ?",
                (month,),
            ).fetchone()
            avg_latency_ms = int(avg_latency_row["avg_ms"] or 0)
            kb_active = int(conn.execute("SELECT COUNT(*) AS c FROM knowledge_base WHERE enabled = 1").fetchone()["c"])
            leads_total = int(conn.execute("SELECT COUNT(*) AS c FROM leads").fetchone()["c"])
            leads_new = int(conn.execute("SELECT COUNT(*) AS c FROM leads WHERE status = 'new'").fetchone()["c"])

        settings = self.get_all_settings(masked=True)
        wa_quota = int(settings.get("whatsapp_monthly_quota") or "1000")
        return {
            "total_contacts": total_contacts,
            "paused_contacts": paused_contacts,
            "today_inbound": today_inbound,
            "today_ai_replies": today_ai_replies,
            "today_human_replies": today_human_replies,
            "failed_month": failed_month,
            "wa_month_sent": wa_month_sent,
            "wa_monthly_quota": wa_quota,
            "fb_month_sent": fb_month_sent,
            "avg_latency_ms": avg_latency_ms,
            "kb_active": kb_active,
            "leads_total": leads_total,
            "leads_new": leads_new,
            "ai_master_enabled": settings.get("ai_master_enabled") == "true",
            "whatsapp_enabled": settings.get("whatsapp_enabled") == "true",
            "messenger_enabled": settings.get("messenger_enabled") == "true",
        }

    # --- LLM Telemetry & Multi-Day Analytics (v1.13.0) ---
    def log_llm_usage(
        self,
        *,
        contact_id: int | None = None,
        platform: str = "simulator",
        route_used: str = "text",
        provider_used: str = "primary",
        model_used: str = "",
        status: str = "ok",
        tokens_used: int = 0,
        latency_ms: int = 0,
        fallback_reason: str = "",
        error_detail: str = "",
        created_at: str | None = None,
    ) -> int:
        safe_status = status if status in ("ok", "fallback", "error") else "ok"
        ts = created_at or utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO llm_usage_logs (
                    contact_id, platform, route_used, provider_used, model_used,
                    status, tokens_used, latency_ms, fallback_reason, error_detail, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contact_id,
                    (platform or "simulator").strip()[:32],
                    (route_used or "text").strip()[:32],
                    (provider_used or "primary").strip()[:32],
                    (model_used or "").strip()[:120],
                    safe_status,
                    max(0, int(tokens_used or 0)),
                    max(0, int(latency_ms or 0)),
                    (fallback_reason or "").strip()[:500],
                    (error_detail or "").strip()[:500],
                    ts,
                ),
            )
            return int(cur.lastrowid)

    def list_llm_usage_logs(self, days: int = 30, limit: int = 5000) -> list[dict[str, Any]]:
        safe_days = max(1, min(90, int(days or 30)))
        safe_limit = max(1, min(10000, int(limit or 5000)))
        since_day = (datetime.now(timezone.utc) - timedelta(days=safe_days - 1)).strftime("%Y-%m-%d")
        since_iso = f"{since_day}T00:00:00Z"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, contact_id, platform, route_used, provider_used, model_used,
                       status, tokens_used, latency_ms, fallback_reason, error_detail, created_at
                FROM llm_usage_logs
                WHERE created_at >= ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (since_iso, safe_limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_analytics_summary(self, days: int = 7) -> dict[str, Any]:
        safe_days = max(1, min(90, int(days or 7)))
        today_utc = datetime.now(timezone.utc).date()
        start_date = today_utc - timedelta(days=safe_days - 1)
        since_iso = f"{start_date.isoformat()}T00:00:00Z"

        date_keys = [(start_date + timedelta(days=i)).isoformat() for i in range(safe_days)]
        daily_map: dict[str, dict[str, Any]] = {
            d: {
                "date": d,
                "inbound": 0,
                "ai_replies": 0,
                "human_replies": 0,
                "leads": 0,
                "tokens": 0,
            }
            for d in date_keys
        }

        with self.connect() as conn:
            msg_rows = conn.execute(
                """
                SELECT substr(created_at, 1, 10) AS day,
                       SUM(CASE WHEN direction = 'inbound' THEN 1 ELSE 0 END) AS inbound,
                       SUM(CASE WHEN sender_type = 'ai' AND status = 'sent' THEN 1 ELSE 0 END) AS ai_replies,
                       SUM(CASE WHEN sender_type = 'human' AND status = 'sent' THEN 1 ELSE 0 END) AS human_replies,
                       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_replies
                FROM messages
                WHERE created_at >= ?
                GROUP BY day
                """,
                (since_iso,),
            ).fetchall()

            lead_rows = conn.execute(
                """
                SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS c
                FROM leads
                WHERE created_at >= ?
                GROUP BY day
                """,
                (since_iso,),
            ).fetchall()

            llm_daily_rows = conn.execute(
                """
                SELECT substr(created_at, 1, 10) AS day, SUM(tokens_used) AS tokens
                FROM llm_usage_logs
                WHERE created_at >= ?
                GROUP BY day
                """,
                (since_iso,),
            ).fetchall()

            llm_totals_row = conn.execute(
                """
                SELECT COUNT(*) AS total_calls,
                       SUM(CASE WHEN status = 'fallback' THEN 1 ELSE 0 END) AS fallback_calls,
                       SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_calls,
                       SUM(tokens_used) AS total_tokens,
                       AVG(CASE WHEN latency_ms > 0 THEN latency_ms END) AS avg_latency_ms
                FROM llm_usage_logs
                WHERE created_at >= ?
                """,
                (since_iso,),
            ).fetchone()

            route_rows = conn.execute(
                """
                SELECT route_used,
                       COUNT(*) AS calls,
                       SUM(CASE WHEN status = 'fallback' THEN 1 ELSE 0 END) AS fallback_calls,
                       SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_calls,
                       SUM(tokens_used) AS total_tokens,
                       AVG(CASE WHEN latency_ms > 0 THEN latency_ms END) AS avg_latency_ms
                FROM llm_usage_logs
                WHERE created_at >= ?
                GROUP BY route_used
                ORDER BY calls DESC, route_used ASC
                """,
                (since_iso,),
            ).fetchall()

            model_rows = conn.execute(
                """
                SELECT CASE WHEN model_used = '' THEN '(unconfigured / default)' ELSE model_used END AS model_used,
                       route_used,
                       COUNT(*) AS calls,
                       SUM(CASE WHEN status = 'fallback' THEN 1 ELSE 0 END) AS fallback_calls,
                       SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_calls,
                       SUM(tokens_used) AS total_tokens,
                       AVG(CASE WHEN latency_ms > 0 THEN latency_ms END) AS avg_latency_ms
                FROM llm_usage_logs
                WHERE created_at >= ?
                GROUP BY model_used, route_used
                ORDER BY calls DESC, total_tokens DESC
                """,
                (since_iso,),
            ).fetchall()

            handoff_events = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM webhook_logs
                    WHERE event_type = 'human_handoff' AND created_at >= ?
                    """,
                    (since_iso,),
                ).fetchone()["c"]
            )

            recent_llm_rows = conn.execute(
                """
                SELECT id, contact_id, platform, route_used, provider_used, model_used,
                       status, tokens_used, latency_ms, fallback_reason, error_detail, created_at
                FROM llm_usage_logs
                WHERE created_at >= ?
                ORDER BY id DESC
                LIMIT 25
                """,
                (since_iso,),
            ).fetchall()

        inbound_total = 0
        ai_replies_total = 0
        human_replies_total = 0
        failed_replies_total = 0
        for row in msg_rows:
            day = row["day"]
            inb = int(row["inbound"] or 0)
            ai_r = int(row["ai_replies"] or 0)
            hum_r = int(row["human_replies"] or 0)
            fail_r = int(row["failed_replies"] or 0)
            inbound_total += inb
            ai_replies_total += ai_r
            human_replies_total += hum_r
            failed_replies_total += fail_r
            if day in daily_map:
                daily_map[day]["inbound"] = inb
                daily_map[day]["ai_replies"] = ai_r
                daily_map[day]["human_replies"] = hum_r

        leads_total = 0
        for row in lead_rows:
            day = row["day"]
            cnt = int(row["c"] or 0)
            leads_total += cnt
            if day in daily_map:
                daily_map[day]["leads"] = cnt

        for row in llm_daily_rows:
            day = row["day"]
            if day in daily_map:
                daily_map[day]["tokens"] = int(row["tokens"] or 0)

        llm_calls = int(llm_totals_row["total_calls"] or 0)
        fallback_calls = int(llm_totals_row["fallback_calls"] or 0)
        error_calls = int(llm_totals_row["error_calls"] or 0)
        total_tokens = int(llm_totals_row["total_tokens"] or 0)
        avg_latency_ms = int(llm_totals_row["avg_latency_ms"] or 0)
        fallback_rate_pct = round((fallback_calls / llm_calls) * 100.0, 1) if llm_calls > 0 else 0.0

        return {
            "days": safe_days,
            "totals": {
                "inbound_messages": inbound_total,
                "ai_replies": ai_replies_total,
                "human_replies": human_replies_total,
                "failed_replies": failed_replies_total,
                "total_tokens": total_tokens,
                "avg_latency_ms": avg_latency_ms,
                "llm_calls": llm_calls,
                "fallback_calls": fallback_calls,
                "error_calls": error_calls,
                "fallback_rate_pct": fallback_rate_pct,
                "new_leads": leads_total,
                "handoff_events": handoff_events,
            },
            "daily": [daily_map[d] for d in date_keys],
            "by_route": [
                {
                    "route_used": r["route_used"],
                    "calls": int(r["calls"] or 0),
                    "fallback_calls": int(r["fallback_calls"] or 0),
                    "error_calls": int(r["error_calls"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "avg_latency_ms": int(r["avg_latency_ms"] or 0),
                }
                for r in route_rows
            ],
            "by_model": [
                {
                    "model_used": r["model_used"],
                    "route_used": r["route_used"],
                    "calls": int(r["calls"] or 0),
                    "fallback_calls": int(r["fallback_calls"] or 0),
                    "error_calls": int(r["error_calls"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "avg_latency_ms": int(r["avg_latency_ms"] or 0),
                }
                for r in model_rows
            ],
            "recent_llm_logs": [dict(r) for r in recent_llm_rows],
        }

    # --- Internal Contact Notes, Failed Message Retry & Storage Maintenance (v1.14.0) ---

    def update_contact_notes(self, contact_id: int, notes: str) -> dict[str, Any] | None:
        clean_notes = str(notes or "").strip()[:2000]
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE contacts SET notes = ? WHERE id = ?",
                (clean_notes, contact_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
            return dict(row) if row else None

    def get_message(self, message_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            return dict(row) if row else None

    def list_failed_messages(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 50), 200))
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.*, c.display_name, c.external_id, c.ai_paused
                FROM messages m
                JOIN contacts c ON c.id = m.contact_id
                WHERE m.direction = 'outbound' AND m.status = 'failed'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_message_retry_result(
        self,
        message_id: int,
        *,
        success: bool,
        external_msg_id: str | None = None,
        error_detail: str = "",
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            if success:
                conn.execute(
                    """
                    UPDATE messages
                    SET status = 'sent',
                        error_detail = '',
                        external_msg_id = COALESCE(?, external_msg_id)
                    WHERE id = ?
                    """,
                    (external_msg_id, message_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE messages
                    SET status = 'failed',
                        error_detail = ?
                    WHERE id = ?
                    """,
                    (str(error_detail or "")[:500], message_id),
                )
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            return dict(row) if row else None

    def get_storage_maintenance_status(self) -> dict[str, Any]:
        db_file = Path(self.db_path)
        wal_file = Path(f"{self.db_path}-wal")
        shm_file = Path(f"{self.db_path}-shm")
        db_size = db_file.stat().st_size if db_file.exists() else 0
        wal_size = wal_file.stat().st_size if wal_file.exists() else 0
        shm_size = shm_file.stat().st_size if shm_file.exists() else 0

        with self.connect() as conn:
            def _cnt(sql: str) -> int:
                row = conn.execute(sql).fetchone()
                return int(row[0]) if row else 0

            table_counts = {
                "contacts": _cnt("SELECT COUNT(*) FROM contacts"),
                "messages": _cnt("SELECT COUNT(*) FROM messages"),
                "failed_messages": _cnt(
                    "SELECT COUNT(*) FROM messages WHERE direction = 'outbound' AND status = 'failed'"
                ),
                "leads": _cnt("SELECT COUNT(*) FROM leads"),
                "kb_entries": _cnt("SELECT COUNT(*) FROM knowledge_base"),
                "webhook_logs": _cnt("SELECT COUNT(*) FROM webhook_logs"),
                "llm_usage_logs": _cnt("SELECT COUNT(*) FROM llm_usage_logs"),
                "revoked_tokens": _cnt("SELECT COUNT(*) FROM revoked_tokens"),
                "canned_replies": _cnt("SELECT COUNT(*) FROM canned_replies"),
            }
            oldest_wh = conn.execute("SELECT MIN(created_at) FROM webhook_logs").fetchone()[0]
            oldest_llm = conn.execute("SELECT MIN(created_at) FROM llm_usage_logs").fetchone()[0]

        return {
            "db_size_bytes": db_size,
            "wal_size_bytes": wal_size,
            "shm_size_bytes": shm_size,
            "total_size_bytes": db_size + wal_size + shm_size,
            "table_counts": table_counts,
            "oldest_webhook_log_at": oldest_wh,
            "oldest_llm_log_at": oldest_llm,
        }

    def run_retention_cleanup(
        self,
        *,
        webhook_logs_days: int = 30,
        llm_logs_days: int = 90,
        prune_revoked_tokens: bool = True,
        wal_checkpoint: bool = True,
    ) -> dict[str, Any]:
        wh_days = max(1, min(int(webhook_logs_days), 3650))
        llm_days = max(1, min(int(llm_logs_days), 3650))
        now_dt = datetime.now(timezone.utc)
        wh_cutoff = (now_dt - timedelta(days=wh_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        llm_cutoff = (now_dt - timedelta(days=llm_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now_ts = int(time.time())

        deleted_wh = 0
        deleted_llm = 0
        deleted_revoked = 0

        with self.connect() as conn:
            cur_wh = conn.execute(
                "DELETE FROM webhook_logs WHERE created_at < ?",
                (wh_cutoff,),
            )
            deleted_wh = int(cur_wh.rowcount or 0)

            cur_llm = conn.execute(
                "DELETE FROM llm_usage_logs WHERE created_at < ?",
                (llm_cutoff,),
            )
            deleted_llm = int(cur_llm.rowcount or 0)

            if prune_revoked_tokens:
                cur_rev = conn.execute(
                    "DELETE FROM revoked_tokens WHERE expires_at < ?",
                    (now_ts,),
                )
                deleted_revoked = int(cur_rev.rowcount or 0)

        checkpointed = False
        if wal_checkpoint:
            with self.connect() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                checkpointed = True

        return {
            "deleted_webhook_logs": deleted_wh,
            "deleted_llm_logs": deleted_llm,
            "deleted_revoked_tokens": deleted_revoked,
            "wal_checkpointed": checkpointed,
            "webhook_logs_days": wh_days,
            "llm_logs_days": llm_days,
            "storage": self.get_storage_maintenance_status(),
        }
