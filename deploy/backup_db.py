#!/usr/bin/env python3
"""Standalone CLI script for automated daily SQLite backups on Ubuntu VPS (systemd timer / cron)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.backup_manager import create_sqlite_backup, get_backup_dir  # noqa: E402
from app.config import DB_PATH  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a WAL-safe compressed SQLite backup for OmniAI Hub.")
    parser.add_argument("--db", default=str(DB_PATH), help="Path to omni_ai_hub.db")
    parser.add_argument("--backup-dir", default="", help="Destination directory for backups")
    parser.add_argument("--label", default="daily", help="Backup label suffix (default: daily)")
    parser.add_argument("--keep", type=int, default=14, help="Number of recent backups to retain (default: 14)")
    parser.add_argument("--no-compress", action="store_true", help="Store raw .db instead of .db.gz")
    args = parser.parse_args()

    db_path = Path(args.db)
    backup_dir = Path(args.backup_dir) if args.backup_dir else get_backup_dir(db_path)

    result = create_sqlite_backup(
        db_path=db_path,
        backup_dir=backup_dir,
        label=args.label,
        compress=not args.no_compress,
        max_backups=args.keep,
    )
    print(
        f"[OK] Created backup {result['filename']} "
        f"({result['size_bytes']} bytes, pruned={result['pruned_count']}) in {backup_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
