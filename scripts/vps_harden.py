#!/usr/bin/env python3
"""Cron/SSH-ready Ubuntu VPS File-Permission & Secret-Hygiene Hardening CLI (v2.26.11).

Usage:
  venv/bin/python scripts/vps_harden.py --audit-only
  venv/bin/python scripts/vps_harden.py --dry-run
  venv/bin/python scripts/vps_harden.py --apply --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import __version__, vps_hardening
from app.config import BASE_DIR, DB_PATH, SECRET_FILE


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub — Ubuntu VPS File-Permission & Secret-Hygiene Hardening CLI"
    )
    parser.add_argument(
        "--root",
        default=str(BASE_DIR),
        help="Project root directory containing .env (defaults to BASE_DIR).",
    )
    parser.add_argument(
        "--db",
        default=str(DB_PATH),
        help="Path to SQLite database file (defaults to configured DB_PATH).",
    )
    parser.add_argument(
        "--secret-file",
        default=str(SECRET_FILE),
        help="Path to .instance_secret key file (defaults to configured SECRET_FILE).",
    )
    parser.add_argument(
        "--audit-only",
        action="store_true",
        help="Run read-only security audit without modifying permissions (default).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview permission changes without modifying files on disk.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply safe 0600/0700 permission hardening to existing sensitive files/directories.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    project_root = Path(args.root)
    db_path = Path(args.db)
    secret_file = Path(args.secret_file)

    if args.apply or args.dry_run:
        res = vps_hardening.apply_safe_vps_hardening(
            project_root=project_root,
            db_path=db_path,
            secret_file=secret_file,
            dry_run=bool(args.dry_run and not args.apply),
        )
        mode = "dry_run" if res["dry_run"] else "apply"
        payload = {"version": __version__, "mode": mode, **res}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            label = "DRY-RUN" if res["dry_run"] else "APPLIED"
            print(
                f"[OmniAI Hub v{__version__}] VPS Hardening ({label}): "
                f"{res['changed_count']} path(s) tightened; post-audit={res['post_audit']['status'].upper()}."
            )
            for ch in res["changes"]:
                print(f"  - {ch['path']}: {ch['old_mode']} -> {ch['new_mode']}")
        return 0 if res["ok"] else 2

    audit = vps_hardening.audit_vps_security_posture(
        project_root=project_root,
        db_path=db_path,
        secret_file=secret_file,
    )
    payload = {"version": __version__, "mode": "audit_only", **audit}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"[OmniAI Hub v{__version__}] VPS Security Audit: {audit['status'].upper()} — {audit['detail']}")
        if audit["fix_hint"]:
            print(f"  Hint: {audit['fix_hint']}")
    return 2 if audit["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
