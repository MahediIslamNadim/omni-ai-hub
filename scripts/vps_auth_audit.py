#!/usr/bin/env python3
"""VPS CLI: RBAC Staff-Account Security Audit & Emergency Session Revocation (v2.26.16).

Usage:
  python3 scripts/vps_auth_audit.py
  python3 scripts/vps_auth_audit.py --dormant-days 60 --json
  python3 scripts/vps_auth_audit.py --revoke-user staff1
  python3 scripts/vps_auth_audit.py --revoke-all-sessions
  python3 scripts/vps_auth_audit.py --prune-expired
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

from app.auth_audit import audit_rbac_and_sessions, revoke_user_sessions  # noqa: E402
from app.database import Database  # noqa: E402


def _resolve_db_path(explicit: str | None) -> str:
    if explicit:
        return explicit
    return os.environ.get("OMNI_DB_PATH", str(ROOT_DIR / "data" / "omni_ai_hub.db"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit Omni AI Hub RBAC accounts and perform emergency session revocation."
    )
    parser.add_argument("--db", default=None, help="Path to SQLite database file.")
    parser.add_argument(
        "--dormant-days",
        type=int,
        default=90,
        help="Days without login before flagging an active account as dormant (default: 90).",
    )
    parser.add_argument(
        "--max-admins",
        type=int,
        default=3,
        help="Maximum recommended active admin accounts (default: 3).",
    )
    parser.add_argument(
        "--revoke-user",
        default=None,
        help="Immediately invalidate all active JWT sessions for a specific username.",
    )
    parser.add_argument(
        "--revoke-all-sessions",
        action="store_true",
        help="Emergency: invalidate active JWT sessions for ALL active staff/admin users.",
    )
    parser.add_argument(
        "--prune-expired",
        action="store_true",
        help="Delete expired entries from the revoked_tokens table.",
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
    if args.revoke_user or args.revoke_all_sessions or args.prune_expired:
        action_result = revoke_user_sessions(
            db,
            username=args.revoke_user,
            revoke_all=args.revoke_all_sessions,
            prune_expired=True,
        )

    report = audit_rbac_and_sessions(
        db,
        dormant_days=args.dormant_days,
        max_recommended_admins=args.max_admins,
    )
    payload = {"db_path": db_path, "audit": report}
    if action_result is not None:
        payload["action"] = action_result

    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[Omni AI Hub RBAC & Session Audit] status={report['status'].upper()}")
        print(f"Summary: {report['summary']}")
        m = report["metrics"]
        print(
            f"Users: {m['total_users']} total "
            f"({m['active_admins']} admin, {m['active_agents']} agent, {m['inactive_users']} inactive) | "
            f"Dormant: {m['dormant_active_count']} | Weak Hash: {m['weak_hash_count']} | "
            f"Revoked Tokens: {m['revoked_tokens_total']} ({m['revoked_tokens_expired']} expired)"
        )
        if action_result is not None:
            print(
                f"Action Applied: revoked_users={action_result['revoked_count']} "
                f"{action_result['affected_users']}, "
                f"pruned_expired_tokens={action_result['pruned_expired_tokens']}"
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
