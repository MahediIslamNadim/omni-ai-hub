#!/usr/bin/env python3
"""CLI 24h/7d LLM SLO Latency (p50/p95), Error-Rate & Fallback Telemetry Tool (v2.26.13).

Usage:
  venv/bin/python scripts/vps_llm_telemetry.py
  venv/bin/python scripts/vps_llm_telemetry.py --hours 168 --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, llm_telemetry
from app.config import DB_PATH
from app.database import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — LLM SLO Latency (p50/p95), Error-Rate & Fallback Telemetry CLI"
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=llm_telemetry.DEFAULT_WINDOW_HOURS,
        help=f"Rolling telemetry window in hours (default: {llm_telemetry.DEFAULT_WINDOW_HOURS}).",
    )
    parser.add_argument(
        "--warn-p95",
        type=int,
        default=llm_telemetry.DEFAULT_WARN_P95_MS,
        help=f"p95 latency warning threshold in ms (default: {llm_telemetry.DEFAULT_WARN_P95_MS}).",
    )
    parser.add_argument(
        "--fail-p95",
        type=int,
        default=llm_telemetry.DEFAULT_FAIL_P95_MS,
        help=f"p95 latency critical threshold in ms (default: {llm_telemetry.DEFAULT_FAIL_P95_MS}).",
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
    report = llm_telemetry.compute_llm_slo_report(
        db,
        window_hours=args.hours,
        warn_p95_ms=args.warn_p95,
        fail_p95_ms=args.fail_p95,
    )
    payload = {"version": __version__, **report}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[OmniAI Hub v{__version__}] LLM SLO ({args.hours}h): {report['status'].upper()} — {report['detail']}")
        for m in report["by_model"]:
            print(
                f"  - {m['model']}: {m['calls']} calls, avg={m['avg_ms']}ms, "
                f"err={m['errors']}, fb={m['fallbacks']}, tokens={m['tokens']}"
            )
        if report["fix_hint"]:
            print(f"  Hint: {report['fix_hint']}")
    return 2 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
