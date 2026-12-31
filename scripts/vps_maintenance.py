#!/usr/bin/env python3
"""Cron-ready Ubuntu VPS SQLite Retention & WAL Maintenance CLI (v2.26.10).

Usage (manual or weekly cron):
  venv/bin/python scripts/vps_maintenance.py
  venv/bin/python scripts/vps_maintenance.py --webhook-days 30 --llm-days 90 --vacuum --json
  venv/bin/python scripts/vps_maintenance.py --audit-only --json

Example weekly cron (Sunday 03:30 AM):
  30 3 * * 0 cd ~/omni-ai-hub && venv/bin/python scripts/vps_maintenance.py --vacuum >> data/maintenance.log 2>&1
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, db_maintenance
from app.config import DB_PATH
from app.database import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — Cron-ready SQLite Retention, WAL Checkpoint & Integrity CLI"
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--webhook-days",
        type=int,
        default=30,
        help="Retain webhook_logs newer than N days (default: 30).",
    )
    parser.add_argument(
        "--llm-days",
        type=int,
        default=90,
        help="Retain llm_usage_logs newer than N days (default: 90).",
    )
    parser.add_argument(
        "--vacuum",
        action="store_true",
        help="Run SQLite VACUUM after retention cleanup for full disk compaction.",
    )
    parser.add_argument(
        "--no-optimize",
        action="store_true",
        help="Skip PRAGMA optimize.",
    )
    parser.add_argument(
        "--audit-only",
        action="store_true",
        help="Run read-only WAL & storage bloat audit without modifying the database.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_file = Path(args.db)
    if not db_file.exists():
        payload = {"ok": False, "error": f"Database file not found: {db_file}"}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"[ERROR] {payload['error']}", file=sys.stderr)
        return 2

    db = Database(db_path=db_file)

    if args.audit_only:
        audit = db_maintenance.audit_storage_and_wal(db)
        payload = {"version": __version__, "mode": "audit_only", **audit}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"[OmniAI Hub v{__version__}] Storage Audit: {audit['status'].upper()} — {audit['detail']}")
            if audit["fix_hint"]:
                print(f"  Hint: {audit['fix_hint']}")
        return 2 if audit["status"] == "fail" else 0

    result = db_maintenance.run_safe_vps_maintenance(
        db,
        webhook_logs_days=args.webhook_days,
        llm_logs_days=args.llm_days,
        run_optimize=not args.no_optimize,
        run_vacuum=args.vacuum,
    )
    payload = {"version": __version__, "mode": "maintenance", **result}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        status_label = "OK" if result["ok"] else "FAILED"
        print(
            f"[OmniAI Hub v{__version__}] Maintenance {status_label}: "
            f"pruned {result['deleted_webhook_logs']} webhook_logs, "
            f"{result['deleted_llm_logs']} llm_usage_logs, "
            f"{result['deleted_revoked_tokens']} expired tokens; "
            f"reclaimed {result['reclaimed_bytes']} bytes "
            f"(quick_check={result['integrity_check']})."
        )
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
