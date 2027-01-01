#!/usr/bin/env python3
"""VPS CLI: Outbound Delivery Dead-Letter Queue (DLQ) Auditor & Safe Replay Tool (v2.26.17).

Usage:
  python3 scripts/vps_delivery_audit.py
  python3 scripts/vps_delivery_audit.py --hours 48 --json
  python3 scripts/vps_delivery_audit.py --requeue-id 42
  python3 scripts/vps_delivery_audit.py --requeue-exhausted --limit 25
  python3 scripts/vps_delivery_audit.py --purge-days 30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import Database  # noqa: E402
from app.delivery_dlq_audit import (  # noqa: E402
    audit_delivery_dlq,
    purge_old_dlq_entries,
    requeue_dlq_messages,
)


def _resolve_db_path(explicit: str | None) -> str:
    if explicit:
        return explicit
    return os.environ.get("OMNI_DB_PATH", str(ROOT_DIR / "data" / "omni_ai_hub.db"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit Omni AI Hub outbound delivery DLQ and safely replay or purge entries."
    )
    parser.add_argument("--db", default=None, help="Path to SQLite database file.")
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help="Lookback window in hours for DLQ audit (default: 24).",
    )
    parser.add_argument(
        "--requeue-id",
        type=int,
        default=None,
        help="Reset a specific failed message_id back to 'retrying'.",
    )
    parser.add_argument(
        "--requeue-exhausted",
        action="store_true",
        help="Reset exhausted DLQ entries back to 'retrying' for replay.",
    )
    parser.add_argument(
        "--include-permanent",
        action="store_true",
        help="Also allow requeuing permanent_error rows (use only after fixing tokens/permissions).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Max messages to requeue in one batch (default: 50).",
    )
    parser.add_argument(
        "--purge-days",
        type=int,
        default=None,
        help="Purge completed/exhausted DLQ tracker rows older than N days.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    db_path = _resolve_db_path(args.db)
    db = Database(db_path=Path(db_path))

    actions: dict[str, object] = {}
    if args.requeue_id is not None or args.requeue_exhausted:
        actions["requeue"] = requeue_dlq_messages(
            db,
            message_id=args.requeue_id,
            requeue_exhausted=args.requeue_exhausted,
            include_permanent=args.include_permanent,
            limit=args.limit,
        )
    if args.purge_days is not None:
        actions["purge"] = purge_old_dlq_entries(db, older_than_days=args.purge_days)

    report = audit_delivery_dlq(db, window_hours=args.hours)
    payload: dict[str, object] = {"db_path": db_path, "audit": report}
    if actions:
        payload["actions"] = actions

    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[Omni AI Hub Delivery DLQ Audit] status={report['status'].upper()}")
        print(f"Summary: {report['summary']}")
        m = report["metrics"]
        print(
            f"Window ({args.hours}h): recovered={m['window_recovered']}, "
            f"retrying={m['window_retrying']}, exhausted={m['window_exhausted']}, "
            f"permanent_error={m['window_permanent_error']}, untracked_failed={m['untracked_failed']}"
        )
        if report["top_error_reasons"]:
            print("Top Error Reasons:")
            for item in report["top_error_reasons"]:
                print(f"  - ({item['count']}x) {item['reason']}")
        if "requeue" in actions:
            rq = actions["requeue"]
            print(
                f"Requeued: {rq['requeued_count']} message(s) {rq['requeued_message_ids']} "
                f"(skipped permanent: {rq['skipped_permanent_ids']})"
            )
        if "purge" in actions:
            pg = actions["purge"]
            print(f"Purged: {pg['purged_count']} tracker row(s) older than {pg['cutoff_iso']}")
        for rec in report["recommendations"]:
            print(f"  - Recommendation: {rec}")

    if report["status"] == "fail":
        return 2
    if report["status"] == "warn":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
