"""Proactive VPS Ops Watchdog & SQLite Auto-Maintenance Engine (v2.4.0).

Runs inside the Docker-free 10-minute systemd automation timer to keep an Ubuntu VPS
healthy 24/7 without manual SSH checks:
  1. SQLite online `PRAGMA quick_check` + safe `PRAGMA wal_checkpoint(PASSIVE)` to
     prevent unbounded `.db-wal` growth on busy WhatsApp/Messenger instances.
  2. Disk-space guard (warns if free disk drops below configurable % or MB floor).
  3. Backup freshness guard (warns if nightly SQLite backup is stale or missing on
     an active database).
  4. Outbound delivery failure spike detector (warns if recent failed AI/outbound
     messages cross threshold within the last 60 minutes).
  5. Per-alert cooldown deduplication (`ops_watchdog_state`) + automatic Bengali
     Telegram recovery notifications when an incident clears.
"""

from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app import backup_manager, database as _db_mod, telegram_client

_db_mod.DEFAULT_SETTINGS.setdefault("ops_watchdog_enabled", "true")
_db_mod.DEFAULT_SETTINGS.setdefault("ops_disk_min_free_percent", "15")
_db_mod.DEFAULT_SETTINGS.setdefault("ops_disk_min_free_mb", "500")
_db_mod.DEFAULT_SETTINGS.setdefault("ops_backup_max_age_hours", "36")
_db_mod.DEFAULT_SETTINGS.setdefault("ops_outbound_failure_spike_threshold", "5")
_db_mod.DEFAULT_SETTINGS.setdefault("ops_alert_cooldown_minutes", "360")

logger = logging.getLogger("omni_ai_hub.ops_watchdog")

_ALERT_TITLES_BN: dict[str, str] = {
    "sqlite_integrity": "SQLite ডেটাবেস ইন্টিগ্রিটি সমস্যা",
    "disk_low": "VPS ডিস্ক স্পেস কমে গেছে",
    "backup_stale": "ডেইলি SQLite ব্যাকআপ আপডেট হয়নি",
    "outbound_failure_spike": "আউটবাউন্ড মেসেজ ডেলিভারি ব্যর্থতা বেড়েছে",
}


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
    """Idempotently create ops_watchdog_state table in SQLite."""
    with db.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ops_watchdog_state (
                alert_key TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'ok',
                last_severity TEXT NOT NULL DEFAULT '',
                last_message TEXT NOT NULL DEFAULT '',
                last_alerted_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )


def collect_vps_health_report(
    db: Any,
    *,
    now_utc: datetime | None = None,
    disk_usage_fn: Callable[[str | Path], Any] = shutil.disk_usage,
    backup_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Run non-blocking SQLite maintenance and collect VPS health diagnostics."""
    now = now_utc or _utc_now()
    settings = db.get_all_settings(masked=False)

    min_free_pct = _safe_int(settings.get("ops_disk_min_free_percent"), 15, 1, 80)
    min_free_mb = _safe_int(settings.get("ops_disk_min_free_mb"), 500, 50, 50000)
    max_backup_age_hours = _safe_int(settings.get("ops_backup_max_age_hours"), 36, 1, 720)
    failure_threshold = _safe_int(settings.get("ops_outbound_failure_spike_threshold"), 5, 1, 500)

    db_path = Path(getattr(db, "db_path", ""))
    wal_path = Path(f"{db_path}-wal")
    db_size_mb = round(db_path.stat().st_size / (1024 * 1024), 2) if db_path.is_file() else 0.0
    wal_size_mb = round(wal_path.stat().st_size / (1024 * 1024), 2) if wal_path.is_file() else 0.0

    issues: dict[str, dict[str, str]] = {}

    # 1. SQLite integrity + passive WAL checkpoint + recent failure count
    integrity_ok = True
    integrity_detail = "ok"
    wal_checkpoint: dict[str, int] = {"busy": 0, "log": 0, "checkpointed": 0}
    total_messages = 0
    recent_failed_outbound = 0
    cutoff_60m = _utc_iso(now - timedelta(minutes=60))

    try:
        with db.connect() as conn:
            qc_rows = conn.execute("PRAGMA quick_check").fetchall()
            if not qc_rows or str(qc_rows[0][0]).lower() != "ok":
                integrity_ok = False
                integrity_detail = "; ".join(str(r[0]) for r in qc_rows[:3]) or "quick_check failed"

            cp_row = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if cp_row and len(cp_row) >= 3:
                wal_checkpoint = {
                    "busy": int(cp_row[0] or 0),
                    "log": int(cp_row[1] or 0),
                    "checkpointed": int(cp_row[2] or 0),
                }

            total_messages = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            recent_failed_outbound = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM messages
                    WHERE direction = 'outbound'
                      AND status = 'failed'
                      AND created_at >= ?
                    """,
                    (cutoff_60m,),
                ).fetchone()[0]
            )
    except Exception as exc:
        integrity_ok = False
        integrity_detail = f"sqlite error: {exc}"

    if not integrity_ok:
        issues["sqlite_integrity"] = {
            "severity": "critical",
            "message": f"SQLite quick_check ব্যর্থ: {integrity_detail[:180]}",
        }

    # 2. Disk space health
    disk_target = db_path.parent if db_path.parent.exists() else Path(".")
    disk_info: dict[str, Any] = {"total_mb": 0.0, "free_mb": 0.0, "free_percent": 100.0}
    try:
        usage = disk_usage_fn(disk_target)
        total_bytes = max(1, int(usage.total))
        free_bytes = max(0, int(usage.free))
        total_mb = round(total_bytes / (1024 * 1024), 1)
        free_mb = round(free_bytes / (1024 * 1024), 1)
        free_pct = round((free_bytes / total_bytes) * 100.0, 1)
        disk_info = {"total_mb": total_mb, "free_mb": free_mb, "free_percent": free_pct}
        if free_pct < min_free_pct or free_mb < min_free_mb:
            issues["disk_low"] = {
                "severity": "critical" if free_pct < 5 or free_mb < 150 else "warning",
                "message": (
                    f"ফ্রি ডিস্ক মাত্র {free_mb:.0f} MB ({free_pct:.1f}%) বাকি আছে "
                    f"(সতর্কতা সীমা: {min_free_pct}% বা {min_free_mb} MB)।"
                ),
            }
    except OSError as exc:
        logger.warning("Disk usage check failed: %s", exc)

    # 3. Backup freshness health
    resolved_backup_dir = Path(backup_dir) if backup_dir is not None else backup_manager.get_backup_dir(db_path)
    backups = backup_manager.list_backups(resolved_backup_dir)
    latest_backup_name = backups[0]["filename"] if backups else ""
    latest_backup_age_hours: float | None = None

    if backups:
        created_dt = _parse_iso(backups[0].get("created_at", ""))
        if created_dt is not None:
            latest_backup_age_hours = round(max(0.0, (now - created_dt).total_seconds() / 3600.0), 1)
            if latest_backup_age_hours > max_backup_age_hours:
                issues["backup_stale"] = {
                    "severity": "warning",
                    "message": (
                        f"সর্বশেষ ব্যাকআপ ({latest_backup_name}) {latest_backup_age_hours:.1f} ঘণ্টা পুরনো "
                        f"(সর্বোচ্চ সীমা {max_backup_age_hours} ঘণ্টা)।"
                    ),
                }
    elif total_messages >= 50:
        issues["backup_stale"] = {
            "severity": "warning",
            "message": f"ডেটাবেসে {total_messages}টি মেসেজ থাকলেও কোনো ব্যাকআপ ফাইল পাওয়া যায়নি।",
        }

    # 4. Outbound delivery failure spike
    if recent_failed_outbound >= failure_threshold:
        issues["outbound_failure_spike"] = {
            "severity": "warning",
            "message": (
                f"গত ৬০ মিনিটে {recent_failed_outbound}টি আউটবাউন্ড মেসেজ ডেলিভারি ব্যর্থ হয়েছে "
                f"(সীমা: {failure_threshold})। Meta টোকেন বা WhatsApp সেশন চেক করুন।"
            ),
        }

    return {
        "checked_at": _utc_iso(now),
        "status": "degraded" if issues else "healthy",
        "sqlite": {
            "integrity_ok": integrity_ok,
            "detail": integrity_detail,
            "db_size_mb": db_size_mb,
            "wal_size_mb": wal_size_mb,
            "wal_checkpoint": wal_checkpoint,
        },
        "disk": disk_info,
        "backups": {
            "count": len(backups),
            "latest_filename": latest_backup_name,
            "latest_age_hours": latest_backup_age_hours,
        },
        "outbound_failures_60m": recent_failed_outbound,
        "active_issues": issues,
    }


def _format_alert_message(
    *,
    business_name: str,
    new_or_reminded: list[tuple[str, dict[str, str]]],
    recovered: list[str],
) -> str:
    lines: list[str] = []
    title = business_name or "OmniAI Hub"
    if new_or_reminded:
        lines.append(f"⚠️ [VPS OPS WATCHDOG] {title}")
        for key, info in new_or_reminded:
            icon = "🔴" if info.get("severity") == "critical" else "🟠"
            label = _ALERT_TITLES_BN.get(key, key)
            lines.append(f"{icon} {label}: {info.get('message', '')}")
    if recovered:
        if lines:
            lines.append("")
        lines.append(f"🟢 [VPS OPS RECOVERED] {title}")
        for key in recovered:
            label = _ALERT_TITLES_BN.get(key, key)
            lines.append(f"✅ সমাধান হয়েছে: {label}")
    return "\n".join(lines).strip()


async def run_ops_watchdog(
    db: Any,
    *,
    now_utc: datetime | None = None,
    disk_usage_fn: Callable[[str | Path], Any] = shutil.disk_usage,
    backup_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate VPS health, run WAL checkpoint, deduplicate alerts, and notify Telegram."""
    ensure_tables(db)
    settings = db.get_all_settings(masked=False)
    if settings.get("ops_watchdog_enabled", "true") == "false":
        return {"enabled": False, "status": "disabled", "alerts_triggered": [], "recovered": [], "telegram_sent": False}

    now = now_utc or _utc_now()
    now_iso = _utc_iso(now)
    cooldown_minutes = _safe_int(settings.get("ops_alert_cooldown_minutes"), 360, 5, 10080)

    report = collect_vps_health_report(
        db,
        now_utc=now,
        disk_usage_fn=disk_usage_fn,
        backup_dir=backup_dir,
    )
    active_issues: dict[str, dict[str, str]] = report["active_issues"]

    with db.connect() as conn:
        prior_rows = conn.execute(
            "SELECT alert_key, status, last_alerted_at FROM ops_watchdog_state"
        ).fetchall()
    prior_state = {row["alert_key"]: dict(row) for row in prior_rows}

    to_alert: list[tuple[str, dict[str, str]]] = []
    recovered_keys: list[str] = []
    suppressed = 0

    with db.connect() as conn:
        for key, info in active_issues.items():
            prev = prior_state.get(key)
            should_alert = True
            if prev and prev["status"] == "alerting":
                last_dt = _parse_iso(prev.get("last_alerted_at", ""))
                if last_dt is not None and (now - last_dt) < timedelta(minutes=cooldown_minutes):
                    should_alert = False
                    suppressed += 1

            alerted_at = now_iso if should_alert else (prev.get("last_alerted_at", "") if prev else "")
            conn.execute(
                """
                INSERT INTO ops_watchdog_state (
                    alert_key, status, last_severity, last_message, last_alerted_at, updated_at
                )
                VALUES (?, 'alerting', ?, ?, ?, ?)
                ON CONFLICT(alert_key) DO UPDATE SET
                    status = 'alerting',
                    last_severity = excluded.last_severity,
                    last_message = excluded.last_message,
                    last_alerted_at = excluded.last_alerted_at,
                    updated_at = excluded.updated_at
                """,
                (key, info.get("severity", "warning"), info.get("message", "")[:240], alerted_at, now_iso),
            )
            if should_alert:
                to_alert.append((key, info))

        for key, prev in prior_state.items():
            if prev["status"] == "alerting" and key not in active_issues:
                recovered_keys.append(key)
                conn.execute(
                    """
                    UPDATE ops_watchdog_state
                    SET status = 'ok', last_severity = '', last_message = '', updated_at = ?
                    WHERE alert_key = ?
                    """,
                    (now_iso, key),
                )

    telegram_sent = False
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_chat_id") or "").strip()

    if (to_alert or recovered_keys) and bot_token and chat_id:
        text = _format_alert_message(
            business_name=settings.get("business_name") or "OmniAI Hub",
            new_or_reminded=to_alert,
            recovered=recovered_keys,
        )
        try:
            await telegram_client.send_telegram_alert(
                bot_token=bot_token,
                chat_id=chat_id,
                text=text,
            )
            telegram_sent = True
        except Exception as exc:
            logger.warning("Ops watchdog Telegram alert failed: %s", exc)

    return {
        "enabled": True,
        "status": report["status"],
        "sqlite": report["sqlite"],
        "disk": report["disk"],
        "backups": report["backups"],
        "outbound_failures_60m": report["outbound_failures_60m"],
        "alerts_triggered": [k for k, _ in to_alert],
        "suppressed_by_cooldown": suppressed,
        "recovered": recovered_keys,
        "telegram_sent": telegram_sent,
    }
