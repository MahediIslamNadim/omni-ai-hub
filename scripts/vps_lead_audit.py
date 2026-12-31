#!/usr/bin/env python3
"""CLI Lead, Order & Appointment Pipeline SLA Auditor (v2.26.15).

Usage:
  venv/bin/python scripts/vps_lead_audit.py
  venv/bin/python scripts/vps_lead_audit.py --warn-hours 12 --fail-hours 48 --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, lead_sla_audit
from app.config import DB_PATH
from app.database import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — Lead, Order & Appointment Pipeline SLA Auditor"
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--warn-hours",
        type=int,
        default=lead_sla_audit.DEFAULT_WARN_STALE_HOURS,
        help=f"Warning threshold in hours for unworked 'new' leads (default: {lead_sla_audit.DEFAULT_WARN_STALE_HOURS}).",
    )
    parser.add_argument(
        "--fail-hours",
        type=int,
        default=lead_sla_audit.DEFAULT_FAIL_STALE_HOURS,
        help=f"Critical threshold in hours for unworked 'new' leads (default: {lead_sla_audit.DEFAULT_FAIL_STALE_HOURS}).",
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
    report = lead_sla_audit.audit_lead_pipeline(
        db,
        warn_stale_hours=args.warn_hours,
        fail_stale_hours=args.fail_hours,
    )
    payload = {"version": __version__, **report}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[OmniAI Hub v{__version__}] Lead Pipeline Audit: {report['status'].upper()} — {report['detail']}")
        for item in report["stale_leads"]:
            print(
                f"  [{item['severity'].upper()}] Lead #{item['id']} ({item['lead_type']}/{item['platform']}) "
                f"phone={item['phone_masked'] or 'missing'} age={item['age_hours']}h"
            )
        if report["fix_hint"]:
            print(f"  Hint: {report['fix_hint']}")
    return 2 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
