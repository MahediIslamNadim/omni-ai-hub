#!/usr/bin/env python3
"""VPS CLI: Human-Handoff / AI-Paused Backlog Auditor & Safe Auto-Resume Tool (v2.26.18).

Usage:
  python3 scripts/vps_handoff_audit.py
  python3 scripts/vps_handoff_audit.py --stale-hours 72 --resume-stale --dry-run
  python3 scripts/vps_handoff_audit.py --stale-hours 72 --resume-stale
  python3 scripts/vps_handoff_audit.py --resume-contact 15
  python3 scripts/vps_handoff_audit.py --json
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
from app.handoff_backlog_audit import (  # noqa: E402
    audit_handoff_backlog,
    resume_stale_paused_chats,
)


def _resolve_db_path(explicit: str | None) -> str:
    if explicit:
        return explicit
    return os.environ.get("OMNI_DB_PATH", str(ROOT_DIR / "data" / "omni_ai_hub.db"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit AI-paused human-handoff backlog and safely resume stale paused chats."
    )
    parser.add_argument("--db", default=None, help="Path to SQLite database file.")
    parser.add_argument(
        "--waiting-warn-hours",
        type=float,
        default=2.0,
        help="Hours waiting for human reply before warning (default: 2.0).",
    )
    parser.add_argument(
        "--waiting-fail-hours",
        type=float,
        default=12.0,
        help="Hours waiting for human reply before critical failure (default: 12.0).",
    )
    parser.add_argument(
        "--stale-hours",
        type=float,
        default=72.0,
        help="Idle hours before a non-protected paused chat is eligible for auto-resume (default: 72.0).",
    )
    parser.add_argument(
        "--resume-stale",
        action="store_true",
        help="Safely unpause (ai_paused=0) all non-protected stale paused chats.",
    )
    parser.add_argument(
        "--resume-contact",
        type=int,
        default=None,
        help="Safely unpause a specific contact_id (respects protected tags).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview which contacts would be resumed without modifying SQLite.",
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

    action_result = None
    if args.resume_stale or args.resume_contact is not None:
        action_result = resume_stale_paused_chats(
            db,
            stale_hours=args.stale_hours,
            contact_id=args.resume_contact,
            dry_run=args.dry_run,
        )

    report = audit_handoff_backlog(
        db,
        waiting_warn_hours=args.waiting_warn_hours,
        waiting_fail_hours=args.waiting_fail_hours,
        stale_resume_hours=args.stale_hours,
    )
    payload: dict[str, object] = {"db_path": db_path, "audit": report}
    if action_result is not None:
        payload["action"] = action_result

    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[Omni AI Hub Handoff Backlog Audit] status={report['status'].upper()}")
        print(f"Summary: {report['summary']}")
        m = report["metrics"]
        print(
            f"Paused: {m['total_paused']} total | Critical Waiting: {m['waiting_critical_count']} | "
            f"Warn Waiting: {m['waiting_warn_count']} | Stale Resumable: {m['stale_resumable_count']} | "
            f"Protected: {m['protected_paused_count']}"
        )
        if action_result is not None:
            mode = "DRY-RUN" if action_result["dry_run"] else "APPLIED"
            print(
                f"Auto-Resume ({mode}): resumed={action_result['resumed_count']} "
                f"{action_result['resumed_contact_ids']} "
                f"(skipped protected: {action_result['skipped_protected_ids']})"
            )
        for rec in report["recommendations"]:
            print(f"  - Recommendation: {rec}")

    if report["status"] == "fail":
        return 2
    if report["status"] == "warn":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
