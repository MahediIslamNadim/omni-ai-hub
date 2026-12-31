#!/usr/bin/env python3
"""CLI Production Health Doctor for Ubuntu VPS & Local Ubuntu (v2.26.0).

Usage:
    venv/bin/python scripts/vps_doctor.py
    venv/bin/python scripts/vps_doctor.py --json
    venv/bin/python scripts/vps_doctor.py --no-probe
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import Database
from app.health_doctor import run_production_doctor


def main() -> int:
    parser = argparse.ArgumentParser(description="OmniAI Hub Production Health Doctor")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output")
    parser.add_argument("--no-probe", action="store_true", help="Skip live HTTP probe to WhatsApp QR Bridge")
    parser.add_argument("--db", default=None, help="Optional custom SQLite database path")
    args = parser.parse_args()

    db = Database(db_path=args.db)
    report = run_production_doctor(db, probe_bridge=not args.no_probe)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        s = report["summary"]
        print(
            f"OmniAI Hub v{report['version']} — Production Health Doctor "
            f"[{report['status'].upper()} | Score: {report['score']}%]"
        )
        print(
            f"Checks: {s['ok']} OK, {s['warn']} WARN, {s['fail']} FAIL "
            f"(checked at {report['checked_at']})\n"
        )
        for item in report["checks"]:
            tag = item["status"].upper().ljust(4)
            print(f"  [{tag}] {item['title']}: {item['detail']}")
            if item["fix_hint"]:
                print(f"         Fix: {item['fix_hint']}")

    return 2 if report["status"] == "critical" else 0


if __name__ == "__main__":
    raise SystemExit(main())
