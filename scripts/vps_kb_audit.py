#!/usr/bin/env python3
"""CLI Knowledge Base Quality, Duplicate & Price-Conflict Auditor (v2.26.12).

Usage:
  venv/bin/python scripts/vps_kb_audit.py
  venv/bin/python scripts/vps_kb_audit.py --max-chars 3500 --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, kb_auditor
from app.config import DB_PATH
from app.database import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — Knowledge Base Quality, Duplicate & Conflict Auditor"
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=kb_auditor.DEFAULT_MAX_ENTRY_CHARS,
        help=f"Maximum recommended KB entry length in chars (default: {kb_auditor.DEFAULT_MAX_ENTRY_CHARS}).",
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
    report = kb_auditor.audit_knowledge_base(db, max_entry_chars=args.max_chars)
    payload = {"version": __version__, **report}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[OmniAI Hub v{__version__}] KB Audit: {report['status'].upper()} — {report['detail']}")
        for iss in report["issues"]:
            print(f"  [{iss['severity'].upper()}] ({iss['type']}) {iss['message']}")
        if report["fix_hint"]:
            print(f"  Hint: {report['fix_hint']}")
    return 2 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
