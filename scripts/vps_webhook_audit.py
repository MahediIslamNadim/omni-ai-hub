#!/usr/bin/env python3
"""CLI 24h/7d Webhook Traffic, HMAC Auth-Failure & 5xx Error Auditor (v2.26.14).

Usage:
  venv/bin/python scripts/vps_webhook_audit.py
  venv/bin/python scripts/vps_webhook_audit.py --hours 168 --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, webhook_telemetry
from app.config import DB_PATH
from app.database import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — 24h/7d Webhook Traffic, Auth-Failure & 5xx Error Auditor"
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=webhook_telemetry.DEFAULT_WINDOW_HOURS,
        help=f"Rolling telemetry window in hours (default: {webhook_telemetry.DEFAULT_WINDOW_HOURS}).",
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
    report = webhook_telemetry.audit_webhook_traffic(db, window_hours=args.hours)
    payload = {"version": __version__, **report}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[OmniAI Hub v{__version__}] Webhook Audit ({args.hours}h): {report['status'].upper()} — {report['detail']}")
        for plat, stats in report["by_platform"].items():
            print(
                f"  - {plat}: {stats['total']} total, {stats['ok_2xx']} OK, "
                f"{stats['auth_fail']} auth_fail, {stats['err_5xx']} 5xx"
            )
        if report["fix_hint"]:
            print(f"  Hint: {report['fix_hint']}")
    return 2 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
