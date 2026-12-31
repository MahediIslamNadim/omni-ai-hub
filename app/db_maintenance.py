"""SQLite WAL Bloat Audit & Safe Automated VPS Maintenance Engine (v2.26.10).

Prevents unbounded SQLite WAL growth and log-table bloat on long-running Ubuntu
VPS deployments by auditing WAL size & retention posture and providing a safe
maintenance runner (retention prune + WAL TRUNCATE checkpoint + PRAGMA optimize
+ optional VACUUM + quick_check verification).
"""

from __future__ import annotations

from typing import Any

from app.database import Database, utc_now

DEFAULT_WARN_WAL_MB = 32.0
DEFAULT_FAIL_WAL_MB = 128.0
DEFAULT_WARN_LOG_ROWS = 25000


def _bytes_to_mb(n: int) -> float:
    return round(max(0, int(n or 0)) / (1024 * 1024), 2)


def audit_storage_and_wal(
    db: Database,
    *,
    warn_wal_mb: float = DEFAULT_WARN_WAL_MB,
    fail_wal_mb: float = DEFAULT_FAIL_WAL_MB,
    warn_log_rows: int = DEFAULT_WARN_LOG_ROWS,
) -> dict[str, Any]:
    """Read-only audit of SQLite main DB size, WAL bloat, and log table accumulation."""
    st = db.get_storage_maintenance_status()
    db_mb = _bytes_to_mb(st["db_size_bytes"])
    wal_mb = _bytes_to_mb(st["wal_size_bytes"])
    total_mb = _bytes_to_mb(st["total_size_bytes"])
    counts = st.get("table_counts") or {}
    log_rows = int(counts.get("webhook_logs", 0)) + int(counts.get("llm_usage_logs", 0))

    status = "ok"
    fix_hint = ""
    if wal_mb >= float(fail_wal_mb):
        status = "fail"
        detail = (
            f"Critical SQLite WAL bloat: {wal_mb} MB WAL file "
            f"(DB {db_mb} MB, {log_rows} log rows)."
        )
        fix_hint = "Run 'venv/bin/python scripts/vps_maintenance.py' immediately to truncate WAL and prune old logs."
    elif wal_mb >= float(warn_wal_mb):
        status = "warn"
        detail = (
            f"Elevated SQLite WAL size: {wal_mb} MB WAL file "
            f"(DB {db_mb} MB, {log_rows} log rows)."
        )
        fix_hint = "Schedule weekly 'venv/bin/python scripts/vps_maintenance.py' via cron to keep WAL compact."
    elif log_rows >= int(warn_log_rows):
        status = "warn"
        detail = (
            f"High log table accumulation: {log_rows} rows across webhook/LLM logs "
            f"(DB {db_mb} MB, WAL {wal_mb} MB)."
        )
        fix_hint = "Run 'venv/bin/python scripts/vps_maintenance.py --webhook-days 30 --llm-days 90' to prune old logs."
    else:
        detail = f"Compact storage (DB {db_mb} MB, WAL {wal_mb} MB, {log_rows} log rows)."

    return {
        "status": status,
        "db_size_mb": db_mb,
        "wal_size_mb": wal_mb,
        "total_size_mb": total_mb,
        "log_rows": log_rows,
        "table_counts": counts,
        "detail": detail,
        "fix_hint": fix_hint,
    }


def run_safe_vps_maintenance(
    db: Database,
    *,
    webhook_logs_days: int = 30,
    llm_logs_days: int = 90,
    run_optimize: bool = True,
    run_vacuum: bool = False,
) -> dict[str, Any]:
    """Execute safe retention cleanup, WAL TRUNCATE checkpoint, PRAGMA optimize, and integrity check."""
    before = db.get_storage_maintenance_status()
    before_total = int(before["total_size_bytes"])

    cleanup = db.run_retention_cleanup(
        webhook_logs_days=webhook_logs_days,
        llm_logs_days=llm_logs_days,
        prune_revoked_tokens=True,
        wal_checkpoint=True,
    )

    optimized = False
    if run_optimize:
        with db.connect() as conn:
            conn.execute("PRAGMA optimize;")
            optimized = True

    vacuumed = False
    if run_vacuum:
        with db.connect() as conn:
            conn.execute("VACUUM;")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            vacuumed = True

    with db.connect() as conn:
        qc = str(conn.execute("PRAGMA quick_check;").fetchone()[0]).strip().lower()
    integrity_ok = qc == "ok"

    after = db.get_storage_maintenance_status()
    after_total = int(after["total_size_bytes"])
    reclaimed_bytes = max(0, before_total - after_total)

    return {
        "ok": integrity_ok,
        "completed_at": utc_now(),
        "integrity_check": qc,
        "deleted_webhook_logs": cleanup["deleted_webhook_logs"],
        "deleted_llm_logs": cleanup["deleted_llm_logs"],
        "deleted_revoked_tokens": cleanup["deleted_revoked_tokens"],
        "wal_checkpointed": cleanup["wal_checkpointed"],
        "optimized": optimized,
        "vacuumed": vacuumed,
        "before_total_bytes": before_total,
        "after_total_bytes": after_total,
        "reclaimed_bytes": reclaimed_bytes,
        "storage": after,
    }
