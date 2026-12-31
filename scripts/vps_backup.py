#!/usr/bin/env python3
"""Cron / systemd-ready SQLite Backup & Integrity Verification CLI for Ubuntu VPS (v2.26.5).

Usage:
  venv/bin/python scripts/vps_backup.py                  # Create, verify & prune daily backup
  venv/bin/python scripts/vps_backup.py --keep 30        # Retain last 30 backups
  venv/bin/python scripts/vps_backup.py --verify-only    # Audit latest backup freshness & integrity
  venv/bin/python scripts/vps_backup.py --json           # Machine-readable JSON output

Exit codes:
  0 = OK (backup created & verified, or latest backup is fresh & verified)
  1 = WARN (verify-only found no backups or stale backup)
  2 = FAIL (backup creation failed or latest backup is corrupt)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, backup_manager  # noqa: E402
from app.config import DB_PATH  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — WAL-safe SQLite Backup & Integrity Audit CLI"
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DB_PATH,
        help="Path to SQLite database file (defaults to configured OMNI_DB_PATH).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Optional backup directory override (defaults to <db_dir>/backups).",
    )
    parser.add_argument(
        "--label",
        type=str,
        default="cron",
        help="Backup filename label (default: cron).",
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=14,
        help="Maximum number of recent backups to retain (default: 14).",
    )
    parser.add_argument(
        "--no-compress",
        action="store_true",
        help="Store raw .db instead of gzip-compressed .db.gz.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Check freshness and integrity of the latest existing backup without creating a new one.",
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=26.0,
        help="Maximum acceptable age in hours for --verify-only (default: 26).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output.",
    )
    args = parser.parse_args(argv)

    if args.verify_only:
        report = backup_manager.check_backup_freshness(
            args.db_path,
            args.backup_dir,
            max_age_hours=args.max_age_hours,
            verify_latest=True,
        )
        payload = {"version": __version__, "mode": "verify_only", **report}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            status_tag = report["status"].upper()
            print(f"OmniAI Hub v{__version__} — Backup Freshness Audit [{status_tag}]")
            print(f"  Detail: {report['detail']}")
            if report.get("latest"):
                print(f"  Latest: {report['latest']['filename']} ({report['latest']['size_bytes']} bytes)")
        if report["status"] == "ok":
            return 0
        if report["status"] == "warn":
            return 1
        return 2

    try:
        created = backup_manager.create_sqlite_backup(
            args.db_path,
            args.backup_dir,
            label=args.label,
            compress=not args.no_compress,
            max_backups=args.keep,
        )
        target_dir = args.backup_dir or backup_manager.get_backup_dir(args.db_path)
        verified = backup_manager.verify_backup(target_dir, created["filename"])
        ok = bool(verified.get("valid"))
        payload = {
            "version": __version__,
            "mode": "backup",
            "status": "ok" if ok else "fail",
            "backup": created,
            "verification": verified,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            size_kb = round(created["size_bytes"] / 1024, 1)
            tag = "OK" if ok else "FAIL"
            print(f"OmniAI Hub v{__version__} — VPS SQLite Backup [{tag}]")
            print(f"  File:   {created['filename']} ({size_kb} KB)")
            print(f"  SHA256: {created['sha256'][:16]}...")
            print(f"  Pruned: {created['pruned_count']} old snapshot(s)")
            print(f"  Verify: {verified['integrity']}")
        return 0 if ok else 2
    except Exception as exc:
        payload = {
            "version": __version__,
            "mode": "backup",
            "status": "fail",
            "error": str(exc),
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"OmniAI Hub v{__version__} — VPS SQLite Backup [FAIL]: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
