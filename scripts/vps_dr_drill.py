#!/usr/bin/env python3
"""Cron / systemd-ready Disaster-Recovery Restore Dry-Run CLI for Ubuntu VPS (v2.26.45).

Safely verifies that the latest (or specified) SQLite backup can be decompressed,
restored into an isolated temporary directory, passes PRAGMA integrity_check and
PRAGMA foreign_key_check, boots cleanly via `Database()`, and has no silent row-count
drift against the live database — without ever modifying the live production DB.

Usage:
  venv/bin/python scripts/vps_dr_drill.py
  venv/bin/python scripts/vps_dr_drill.py --create-if-missing
  venv/bin/python scripts/vps_dr_drill.py --filename omni_ai_hub_20270102_030000_cron.db.gz
  venv/bin/python scripts/vps_dr_drill.py --lang en --json

Exit codes:
  0 = OK   (isolated restore, integrity, schema boot & drift checks passed)
  1 = WARN (no backups yet, stale backup, FK warning, or table row drift)
  2 = FAIL (backup corrupt, missing required tables, restore or app boot failed)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import dr_drill  # noqa: E402
from app.config import DB_PATH  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — Automated Disaster-Recovery Restore Dry-Run Drill CLI"
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DB_PATH,
        help="Path to live SQLite database (defaults to configured OMNI_DB_PATH).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Optional backup directory override (defaults to <db_dir>/backups).",
    )
    parser.add_argument(
        "--filename",
        type=str,
        default=None,
        help="Specific backup filename to test (defaults to newest valid backup).",
    )
    parser.add_argument(
        "--create-if-missing",
        action="store_true",
        help="Create an initial backup snapshot if no backups exist yet.",
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=26.0,
        help="Maximum acceptable backup age in hours before warning (default: 26).",
    )
    parser.add_argument(
        "--drift-warn-pct",
        type=float,
        default=25.0,
        help="Row-count drift percentage threshold against live DB before warning (default: 25).",
    )
    parser.add_argument(
        "--lang",
        choices=("bn", "en"),
        default="bn",
        help="Human-readable report language (default: bn).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON report for monitoring/automation.",
    )
    args = parser.parse_args(argv)

    report = dr_drill.run_restore_drill(
        args.db_path,
        args.backup_dir,
        filename=args.filename,
        create_if_missing=args.create_if_missing,
        max_age_hours=args.max_age_hours,
        drift_warn_pct=args.drift_warn_pct,
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(dr_drill.format_dr_drill_report(report, lang=args.lang))

    status = report.get("status")
    if status == "ok":
        return 0
    if status == "warn":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
