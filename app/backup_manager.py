"""Safe online SQLite WAL backup, compression, listing, download validation, and retention pruning."""

from __future__ import annotations

import gzip
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKUP_FILENAME_RE = re.compile(r"^omni_ai_hub_\d{8}_\d{6}(?:_[a-zA-Z0-9_-]{1,24})?\.db(?:\.gz)?$")
SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"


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
    """Create a WAL-safe online SQLite snapshot using sqlite3.Connection.backup()."""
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

        # Verify integrity of the snapshot header before finalizing.
        with tmp_path.open("rb") as fh:
            header = fh.read(16)
        if header != SQLITE_HEADER_MAGIC:
            raise RuntimeError("Backup verification failed: invalid SQLite file header.")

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
        "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pruned_count": pruned,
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
