"""Safe online SQLite WAL backup, integrity verification, compression, listing, atomic restore, and retention pruning."""

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import sqlite3
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKUP_FILENAME_RE = re.compile(r"^omni_ai_hub_\d{8}_\d{6}(?:_[a-zA-Z0-9_-]{1,24})?\.db(?:\.gz)?$")
SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"
_INSPECT_TABLES: tuple[str, ...] = (
    "contacts",
    "messages",
    "leads",
    "knowledge_base",
    "admin_users",
    "canned_replies",
    "settings",
    "kb_entries",
    "users",
)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_sqlite_integrity(sqlite_path: Path) -> tuple[bool, str, dict[str, int]]:
    """Verify SQLite header magic, PRAGMA integrity_check, and collect core table counts."""
    with sqlite_path.open("rb") as fh:
        header = fh.read(16)
    if header != SQLITE_HEADER_MAGIC:
        return False, "invalid SQLite file header", {}

    conn = sqlite3.connect(str(sqlite_path), timeout=15.0)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        if not rows or rows[0][0] != "ok":
            detail = "; ".join(str(r[0]) for r in rows[:3]) or "integrity_check failed"
            return False, detail, {}

        existing_tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        table_counts: dict[str, int] = {}
        for tbl in _INSPECT_TABLES:
            if tbl in existing_tables:
                table_counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        return True, "ok", table_counts
    except sqlite3.DatabaseError as exc:
        return False, str(exc), {}
    finally:
        conn.close()


def get_backup_dir(db_path: Path | str) -> Path:
    """Resolve the backup directory for a given SQLite database path."""
    env_dir = os.getenv("OMNI_BACKUP_DIR", "").strip()
    if env_dir:
        out = Path(env_dir)
    else:
        out = Path(db_path).resolve().parent / "backups"
    out.mkdir(parents=True, exist_ok=True)
    return out


def is_valid_backup_filename(filename: str) -> bool:
    """Strictly validate backup filenames to prevent path traversal."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return False
    return bool(BACKUP_FILENAME_RE.match(filename))


def resolve_backup_file(backup_dir: Path, filename: str) -> Path | None:
    """Return the resolved backup file path if valid and strictly inside backup_dir."""
    if not is_valid_backup_filename(filename):
        return None
    base = backup_dir.resolve()
    candidate = (base / filename).resolve()
    if candidate.parent != base or not candidate.is_file():
        return None
    return candidate


def create_sqlite_backup(
    db_path: Path | str,
    backup_dir: Path | str | None = None,
    *,
    label: str = "manual",
    compress: bool = True,
    max_backups: int = 14,
) -> dict[str, Any]:
    """Create a WAL-safe online SQLite snapshot verified with PRAGMA integrity_check."""
    src_path = Path(db_path).resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"SQLite database not found at {src_path}")

    dest_dir = Path(backup_dir).resolve() if backup_dir else get_backup_dir(src_path)
    dest_dir.mkdir(parents=True, exist_ok=True)

    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "", (label or "manual").strip().lower())[:20] or "manual"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ext = ".db.gz" if compress else ".db"
    filename = f"omni_ai_hub_{stamp}_{safe_label}{ext}"
    final_path = dest_dir / filename

    # Avoid filename collision if two backups are triggered within the same second.
    counter = 1
    while final_path.exists():
        filename = f"omni_ai_hub_{stamp}_{safe_label}_{counter}{ext}"
        final_path = dest_dir / filename
        counter += 1

    tmp_fd, tmp_raw = tempfile.mkstemp(prefix=".omni_bak_", suffix=".db", dir=str(dest_dir))
    os.close(tmp_fd)
    tmp_path = Path(tmp_raw)

    try:
        src_conn = sqlite3.connect(str(src_path), timeout=15.0)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=15.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        ok, detail, _ = _check_sqlite_integrity(tmp_path)
        if not ok:
            raise RuntimeError(f"Backup verification failed: {detail}")

        if compress:
            tmp_gz = tmp_path.with_suffix(".db.gz")
            try:
                with tmp_path.open("rb") as f_in, gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
                    shutil.copyfileobj(f_in, f_out)
                tmp_gz.replace(final_path)
            finally:
                if tmp_gz.exists():
                    tmp_gz.unlink(missing_ok=True)
        else:
            tmp_path.replace(final_path)

        try:
            os.chmod(final_path, 0o600)
        except OSError:
            pass
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    pruned = prune_old_backups(dest_dir, max_backups=max_backups)
    stat = final_path.stat()
    return {
        "filename": final_path.name,
        "path": str(final_path),
        "size_bytes": stat.st_size,
        "compressed": compress,
        "sha256": _file_sha256(final_path),
        "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pruned_count": pruned,
    }


def verify_backup(backup_dir: Path | str, filename: str) -> dict[str, Any]:
    """Verify a stored backup (.db or .db.gz) via SHA-256 and SQLite PRAGMA integrity_check."""
    base = Path(backup_dir).resolve()
    target = resolve_backup_file(base, filename)
    if target is None:
        raise FileNotFoundError(f"Backup file not found or invalid filename: {filename}")

    digest = _file_sha256(target)
    size_bytes = target.stat().st_size

    if target.name.endswith(".gz"):
        tmp_fd, tmp_raw = tempfile.mkstemp(prefix=".omni_verify_", suffix=".db", dir=str(base))
        os.close(tmp_fd)
        tmp_path = Path(tmp_raw)
        try:
            try:
                with gzip.open(target, "rb") as f_in, tmp_path.open("wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)
            except (OSError, EOFError, gzip.BadGzipFile) as exc:
                return {
                    "valid": False,
                    "filename": target.name,
                    "size_bytes": size_bytes,
                    "sha256": digest,
                    "integrity": f"gzip decompression failed: {exc}",
                    "tables": {},
                }
            ok, detail, tables = _check_sqlite_integrity(tmp_path)
        finally:
            tmp_path.unlink(missing_ok=True)
    else:
        ok, detail, tables = _check_sqlite_integrity(target)

    return {
        "valid": ok,
        "filename": target.name,
        "size_bytes": size_bytes,
        "sha256": digest,
        "integrity": detail,
        "tables": tables,
    }


def restore_sqlite_backup(
    backup_dir: Path | str,
    filename: str,
    target_db_path: Path | str,
    *,
    create_safety_backup: bool = True,
) -> dict[str, Any]:
    """Safely restore a verified backup snapshot into target_db_path with an automatic pre-restore safety snapshot."""
    base = Path(backup_dir).resolve()
    target_backup = resolve_backup_file(base, filename)
    if target_backup is None:
        raise FileNotFoundError(f"Backup file not found or invalid filename: {filename}")

    verification = verify_backup(base, filename)
    if not verification["valid"]:
        raise ValueError(f"Refusing to restore invalid backup '{filename}': {verification['integrity']}")

    dest_db = Path(target_db_path).resolve()
    safety_backup_name: str | None = None
    if create_safety_backup and dest_db.is_file():
        safety_info = create_sqlite_backup(dest_db, base, label="pre_restore", compress=True)
        safety_backup_name = safety_info["filename"]

    tmp_path: Path | None = None
    try:
        if target_backup.name.endswith(".gz"):
            tmp_fd, tmp_raw = tempfile.mkstemp(prefix=".omni_restore_", suffix=".db", dir=str(base))
            os.close(tmp_fd)
            tmp_path = Path(tmp_raw)
            with gzip.open(target_backup, "rb") as f_in, tmp_path.open("wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            source_sqlite = tmp_path
        else:
            source_sqlite = target_backup

        src_conn = sqlite3.connect(str(source_sqlite), timeout=15.0)
        dst_conn = sqlite3.connect(str(dest_db), timeout=15.0)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return {
        "restored_from": target_backup.name,
        "safety_backup": safety_backup_name,
        "sha256": verification["sha256"],
        "tables": verification["tables"],
    }


def list_backups(backup_dir: Path | str) -> list[dict[str, Any]]:
    """List valid backup snapshots in newest-first order."""
    base = Path(backup_dir)
    if not base.is_dir():
        return []
    items: list[tuple[float, dict[str, Any]]] = []
    for entry in base.iterdir():
        if not entry.is_file() or not is_valid_backup_filename(entry.name):
            continue
        stat = entry.stat()
        items.append(
            (
                stat.st_mtime,
                {
                    "filename": entry.name,
                    "size_bytes": stat.st_size,
                    "compressed": entry.name.endswith(".gz"),
                    "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
        )
    items.sort(key=lambda pair: (pair[0], pair[1]["filename"]), reverse=True)
    return [item for _, item in items]


def prune_old_backups(backup_dir: Path | str, max_backups: int = 14) -> int:
    """Keep only the newest `max_backups` valid backup files; return count deleted."""
    limit = max(1, min(int(max_backups), 365))
    existing = list_backups(backup_dir)
    removed = 0
    base = Path(backup_dir)
    for stale in existing[limit:]:
        target = resolve_backup_file(base, stale["filename"])
        if target:
            target.unlink(missing_ok=True)
            removed += 1
    return removed


def delete_backup(backup_dir: Path | str, filename: str) -> bool:
    """Safely delete a single backup file by validated filename."""
    target = resolve_backup_file(Path(backup_dir), filename)
    if not target:
        return False
    target.unlink(missing_ok=True)
    return True


def check_backup_freshness(
    db_path: Path | str,
    backup_dir: Path | str | None = None,
    *,
    max_age_hours: float = 26.0,
    verify_latest: bool = True,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Audit whether a fresh, integrity-verified SQLite backup exists for production recovery."""
    src_path = Path(db_path).resolve()
    dest_dir = Path(backup_dir).resolve() if backup_dir else get_backup_dir(src_path)
    backups = list_backups(dest_dir)
    if not backups:
        return {
            "status": "warn",
            "reason": "no_backups",
            "count": 0,
            "latest": None,
            "age_hours": None,
            "verified": False,
            "integrity": "",
            "detail": "No SQLite backups found on disk.",
        }

    latest = backups[0]
    latest_path = resolve_backup_file(dest_dir, latest["filename"])
    now = time.time() if now_ts is None else float(now_ts)
    mtime = latest_path.stat().st_mtime if latest_path and latest_path.exists() else now
    age_hours = max(0.0, round((now - mtime) / 3600.0, 2))

    verified = False
    integrity = "skipped"
    if verify_latest:
        v_res = verify_backup(dest_dir, latest["filename"])
        verified = bool(v_res.get("valid"))
        integrity = str(v_res.get("integrity") or "")
        if not verified:
            return {
                "status": "fail",
                "reason": "corrupt_latest",
                "count": len(backups),
                "latest": latest,
                "age_hours": age_hours,
                "verified": False,
                "integrity": integrity,
                "detail": f"Latest backup '{latest['filename']}' failed integrity verification ({integrity}).",
            }

    if age_hours > float(max_age_hours):
        return {
            "status": "warn",
            "reason": "stale_backup",
            "count": len(backups),
            "latest": latest,
            "age_hours": age_hours,
            "verified": verified,
            "integrity": integrity,
            "detail": (
                f"Latest backup '{latest['filename']}' is {age_hours:.1f}h old "
                f"(threshold: {max_age_hours:.0f}h; {len(backups)} snapshot(s) total)."
            ),
        }

    size_kb = round(latest["size_bytes"] / 1024, 1)
    return {
        "status": "ok",
        "reason": "fresh_and_verified" if verify_latest else "fresh",
        "count": len(backups),
        "latest": latest,
        "age_hours": age_hours,
        "verified": verified,
        "integrity": integrity,
        "detail": (
            f"{len(backups)} backup(s) available; latest '{latest['filename']}' "
            f"({size_kb} KB, {age_hours:.1f}h old) integrity verified."
            if verify_latest
            else f"{len(backups)} backup(s) available; latest '{latest['filename']}' ({size_kb} KB, {age_hours:.1f}h old)."
        ),
    }
