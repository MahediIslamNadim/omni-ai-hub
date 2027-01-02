"""Automated Disaster-Recovery Restore Dry-Run Drill & Schema/Data Drift Verifier (v2.26.45).

Verifies that a stored SQLite backup snapshot (.db or .db.gz) can actually be
decompressed, restored into a completely isolated temporary database, booted by
the real `Database` application layer without migration errors, passes SQLite
`PRAGMA integrity_check` and `PRAGMA foreign_key_check`, contains all required
production tables, and has no unexpected row-count drift against the live DB.

Never modifies the live production SQLite database.
"""

from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any

from app import __version__, backup_manager
from app.database import Database

CORE_REQUIRED_TABLES: tuple[str, ...] = (
    "contacts",
    "messages",
    "leads",
    "knowledge_base",
    "admin_users",
    "settings",
)

TRACKED_TABLES: tuple[str, ...] = (
    "contacts",
    "messages",
    "leads",
    "knowledge_base",
    "admin_users",
    "canned_replies",
    "settings",
)


def _read_table_counts(sqlite_path: Path) -> tuple[dict[str, int], set[str]]:
    """Read row counts for tracked tables from a SQLite file in read-only mode."""
    conn = sqlite3.connect(str(sqlite_path), timeout=15.0)
    try:
        existing = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        counts: dict[str, int] = {}
        for tbl in TRACKED_TABLES:
            if tbl in existing:
                counts[tbl] = int(
                    conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                )
        return counts, existing
    finally:
        conn.close()


def _check_pragmas(sqlite_path: Path) -> tuple[bool, str, bool, int]:
    """Run PRAGMA integrity_check and PRAGMA foreign_key_check on a restored DB."""
    conn = sqlite3.connect(str(sqlite_path), timeout=15.0)
    try:
        integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
        integrity_ok = bool(integrity_rows and integrity_rows[0][0] == "ok")
        integrity_detail = (
            "ok"
            if integrity_ok
            else "; ".join(str(r[0]) for r in integrity_rows[:3]) or "integrity_check failed"
        )
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        fk_ok = len(fk_rows) == 0
        return integrity_ok, integrity_detail, fk_ok, len(fk_rows)
    finally:
        conn.close()


def _compute_drift(
    restored_counts: dict[str, int],
    live_counts: dict[str, int],
    *,
    drift_warn_pct: float = 25.0,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Compare restored snapshot row counts against live database row counts."""
    drift: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    for tbl in TRACKED_TABLES:
        if tbl not in restored_counts and tbl not in live_counts:
            continue
        r_cnt = int(restored_counts.get(tbl, 0))
        l_cnt = int(live_counts.get(tbl, 0))
        delta = l_cnt - r_cnt
        if l_cnt > 0:
            pct = round((abs(delta) / l_cnt) * 100.0, 1)
        else:
            pct = 0.0 if r_cnt == 0 else 100.0

        drift[tbl] = {
            "restored": r_cnt,
            "live": l_cnt,
            "delta": delta,
            "drift_pct": pct,
        }

        if l_cnt > 0 and r_cnt == 0:
            warnings.append(
                f"Table '{tbl}' has {l_cnt} row(s) in live DB but 0 in backup snapshot."
            )
        elif l_cnt >= 4 and pct > float(drift_warn_pct):
            warnings.append(
                f"Table '{tbl}' row drift is {pct:.1f}% (backup={r_cnt}, live={l_cnt})."
            )

    return drift, warnings


def run_restore_drill(
    db_path: Path | str,
    backup_dir: Path | str | None = None,
    *,
    filename: str | None = None,
    create_if_missing: bool = False,
    max_age_hours: float = 26.0,
    drift_warn_pct: float = 25.0,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Execute a zero-impact isolated Disaster-Recovery restore dry-run drill."""
    started = time.perf_counter()
    live_path = Path(db_path).resolve()
    dest_dir = (
        Path(backup_dir).resolve()
        if backup_dir is not None
        else backup_manager.get_backup_dir(live_path)
    )

    warnings: list[str] = []
    errors: list[str] = []
    created_snapshot = False

    target_filename = (filename or "").strip() or None
    if target_filename is None:
        backups = backup_manager.list_backups(dest_dir)
        if not backups and create_if_missing and live_path.is_file():
            created = backup_manager.create_sqlite_backup(
                live_path, dest_dir, label="dr_drill", compress=True
            )
            created_snapshot = True
            target_filename = created["filename"]
        elif backups:
            target_filename = backups[0]["filename"]

    if not target_filename:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "version": __version__,
            "status": "warn",
            "reason": "no_backups",
            "created_snapshot": False,
            "backup": None,
            "restore": {
                "duration_ms": elapsed_ms,
                "integrity_ok": False,
                "integrity_detail": "skipped",
                "foreign_key_ok": False,
                "foreign_key_violations": 0,
                "schema_boot_ok": False,
                "missing_tables": list(CORE_REQUIRED_TABLES),
            },
            "table_counts": {"restored": {}, "live": {}, "drift": {}},
            "warnings": ["No SQLite backups found on disk to run DR restore drill."],
            "errors": [],
            "summary_en": "WARN: No SQLite backups found on disk for DR restore drill.",
            "summary_bn": "সতর্কতা: DR রিস্টোর ড্রিল চালানোর জন্য ডিস্কে কোনো SQLite ব্যাকআপ পাওয়া যায়নি।",
        }

    resolved_backup = backup_manager.resolve_backup_file(dest_dir, target_filename)
    if resolved_backup is None:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
        msg = f"Backup file not found or invalid filename: {target_filename}"
        return {
            "version": __version__,
            "status": "fail",
            "reason": "backup_not_found",
            "created_snapshot": created_snapshot,
            "backup": {"filename": target_filename},
            "restore": {
                "duration_ms": elapsed_ms,
                "integrity_ok": False,
                "integrity_detail": msg,
                "foreign_key_ok": False,
                "foreign_key_violations": 0,
                "schema_boot_ok": False,
                "missing_tables": list(CORE_REQUIRED_TABLES),
            },
            "table_counts": {"restored": {}, "live": {}, "drift": {}},
            "warnings": [],
            "errors": [msg],
            "summary_en": f"FAIL: {msg}",
            "summary_bn": f"ব্যর্থ: ব্যাকআপ ফাইল পাওয়া যায়নি বা নাম অবৈধ ({target_filename})।",
        }

    stat = resolved_backup.stat()
    now = time.time() if now_ts is None else float(now_ts)
    age_hours = max(0.0, round((now - stat.st_mtime) / 3600.0, 2))
    stale = age_hours > float(max_age_hours)
    if stale:
        warnings.append(
            f"Backup '{target_filename}' is {age_hours:.1f}h old (threshold: {max_age_hours:.0f}h)."
        )

    backup_meta: dict[str, Any] = {
        "filename": resolved_backup.name,
        "size_bytes": stat.st_size,
        "compressed": resolved_backup.name.endswith(".gz"),
        "sha256": "",
        "age_hours": age_hours,
        "stale": stale,
    }

    integrity_ok = False
    integrity_detail = ""
    fk_ok = False
    fk_violations = 0
    schema_boot_ok = False
    missing_tables: list[str] = []
    restored_counts: dict[str, int] = {}
    live_counts: dict[str, int] = {}

    if live_path.is_file():
        try:
            live_counts, _ = _read_table_counts(live_path)
        except Exception as exc:
            warnings.append(f"Could not read live DB table counts: {exc}")

    with tempfile.TemporaryDirectory(prefix="omni_dr_drill_") as tmp_dir:
        sandbox_db_path = Path(tmp_dir) / "restored_drill.db"
        try:
            restore_res = backup_manager.restore_sqlite_backup(
                dest_dir,
                target_filename,
                sandbox_db_path,
                create_safety_backup=False,
            )
            backup_meta["sha256"] = str(restore_res.get("sha256") or "")
        except Exception as exc:
            errors.append(f"Isolated restore failed: {exc}")
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
            return {
                "version": __version__,
                "status": "fail",
                "reason": "restore_failed",
                "created_snapshot": created_snapshot,
                "backup": backup_meta,
                "restore": {
                    "duration_ms": elapsed_ms,
                    "integrity_ok": False,
                    "integrity_detail": str(exc),
                    "foreign_key_ok": False,
                    "foreign_key_violations": 0,
                    "schema_boot_ok": False,
                    "missing_tables": list(CORE_REQUIRED_TABLES),
                },
                "table_counts": {"restored": {}, "live": live_counts, "drift": {}},
                "warnings": warnings,
                "errors": errors,
                "summary_en": f"FAIL: Isolated restore failed for '{target_filename}': {exc}",
                "summary_bn": f"ব্যর্থ: '{target_filename}' আইসোলেটেড রিস্টোর ব্যর্থ হয়েছে ({exc})।",
            }

        # 1. SQLite PRAGMA integrity & foreign key checks
        try:
            integrity_ok, integrity_detail, fk_ok, fk_violations = _check_pragmas(
                sandbox_db_path
            )
            if not integrity_ok:
                errors.append(f"PRAGMA integrity_check failed: {integrity_detail}")
            if not fk_ok:
                warnings.append(
                    f"PRAGMA foreign_key_check reported {fk_violations} violation(s)."
                )
        except Exception as exc:
            errors.append(f"PRAGMA verification error: {exc}")

        # 2. Check core table presence & raw counts BEFORE booting app schema
        try:
            restored_counts, existing_tables = _read_table_counts(sandbox_db_path)
            missing_tables = [
                tbl for tbl in CORE_REQUIRED_TABLES if tbl not in existing_tables
            ]
            if missing_tables:
                errors.append(
                    f"Restored DB is missing core table(s): {', '.join(missing_tables)}."
                )
        except Exception as exc:
            errors.append(f"Failed inspecting restored tables: {exc}")

        # 3. Boot real Database() layer & run read-only smoke queries
        if not errors:
            try:
                drill_db = Database(sandbox_db_path)
                _ = drill_db.get_all_settings(masked=True)
                _ = drill_db.list_kb()
                _ = drill_db.list_contacts(limit=5)
                schema_boot_ok = True
            except Exception as exc:
                schema_boot_ok = False
                errors.append(f"Application Database() boot/smoke query failed: {exc}")

    drift, drift_warnings = _compute_drift(
        restored_counts, live_counts, drift_warn_pct=drift_warn_pct
    )
    warnings.extend(drift_warnings)

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)

    if errors:
        status = "fail"
        reason = "verification_failed"
        summary_en = (
            f"FAIL: DR restore drill failed for '{target_filename}' "
            f"({len(errors)} error(s)) in {elapsed_ms} ms."
        )
        summary_bn = (
            f"ব্যর্থ: '{target_filename}' ব্যাকআপের DR রিস্টোর ড্রিল ব্যর্থ "
            f"({len(errors)}টি ত্রুটি, {elapsed_ms} ms)।"
        )
    elif warnings:
        status = "warn"
        reason = "restored_with_warnings"
        summary_en = (
            f"WARN: '{target_filename}' restored & booted in {elapsed_ms} ms "
            f"with {len(warnings)} warning(s)."
        )
        summary_bn = (
            f"সতর্কতা: '{target_filename}' {elapsed_ms} ms-এ সফলভাবে রিস্টোর ও বুট হয়েছে, "
            f"তবে {len(warnings)}টি সতর্কতা রয়েছে।"
        )
    else:
        status = "ok"
        reason = "drill_passed"
        summary_en = (
            f"OK: '{target_filename}' restored, integrity-verified & app-booted in {elapsed_ms} ms."
        )
        summary_bn = (
            f"সফল: '{target_filename}' {elapsed_ms} ms-এ আইসোলেটেড রিস্টোর, ইন্টিগ্রিটি চেক ও "
            f"অ্যাপ স্কিমা বুট পাস করেছে।"
        )

    return {
        "version": __version__,
        "status": status,
        "reason": reason,
        "created_snapshot": created_snapshot,
        "backup": backup_meta,
        "restore": {
            "duration_ms": elapsed_ms,
            "integrity_ok": integrity_ok,
            "integrity_detail": integrity_detail,
            "foreign_key_ok": fk_ok,
            "foreign_key_violations": fk_violations,
            "schema_boot_ok": schema_boot_ok,
            "missing_tables": missing_tables,
        },
        "table_counts": {
            "restored": restored_counts,
            "live": live_counts,
            "drift": drift,
        },
        "warnings": warnings,
        "errors": errors,
        "summary_en": summary_en,
        "summary_bn": summary_bn,
    }


def format_dr_drill_report(report: dict[str, Any], *, lang: str = "bn") -> str:
    """Format a DR restore drill report for terminal or Telegram output."""
    status = str(report.get("status") or "warn").upper()
    version = str(report.get("version") or __version__)
    b = report.get("backup") or {}
    r = report.get("restore") or {}
    counts = (report.get("table_counts") or {}).get("restored") or {}
    warnings = report.get("warnings") or []
    errors = report.get("errors") or []

    is_bn = (lang or "bn").strip().lower().startswith("bn")
    lines: list[str] = []

    if is_bn:
        lines.append(f"OmniAI Hub v{version} — DR রিস্টোর ড্রাই-রান ড্রিল [{status}]")
        lines.append(f"  সারসংক্ষেপ: {report.get('summary_bn') or report.get('summary_en', '')}")
    else:
        lines.append(f"OmniAI Hub v{version} — DR Restore Dry-Run Drill [{status}]")
        lines.append(f"  Summary: {report.get('summary_en', '')}")

    if b and b.get("filename"):
        size_kb = round(int(b.get("size_bytes") or 0) / 1024.0, 1)
        age_h = b.get("age_hours")
        sha_short = str(b.get("sha256") or "")[:16]
        age_txt = f", {age_h:.1f}h old" if isinstance(age_h, (int, float)) else ""
        lines.append(f"  Backup:  {b['filename']} ({size_kb} KB{age_txt})")
        if sha_short:
            lines.append(f"  SHA256:  {sha_short}...")

    lines.append(
        f"  Checks:  integrity={'OK' if r.get('integrity_ok') else 'FAIL'} | "
        f"fk={'OK' if r.get('foreign_key_ok') else 'WARN'} | "
        f"app_boot={'OK' if r.get('schema_boot_ok') else 'FAIL'} | "
        f"time={r.get('duration_ms', 0)} ms"
    )

    if counts:
        parts = [f"{k}={v}" for k, v in counts.items()]
        lines.append(f"  Tables:  {', '.join(parts)}")

    for w in warnings:
        lines.append(f"  [WARN] {w}")
    for e in errors:
        lines.append(f"  [FAIL] {e}")

    return "\n".join(lines)
