#!/usr/bin/env python3
"""VPS CLI: Ubuntu VPS Cron & Systemd Operations Schedule Installer (v2.26.20).

Usage:
  python3 scripts/vps_cron_setup.py --preview
  python3 scripts/vps_cron_setup.py --install-cron --dry-run
  python3 scripts/vps_cron_setup.py --install-cron
  python3 scripts/vps_cron_setup.py --uninstall-cron
  python3 scripts/vps_cron_setup.py --render-systemd-dir /tmp/omni-systemd --user ubuntu
  python3 scripts/vps_cron_setup.py --json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.vps_cron_manager import (  # noqa: E402
    DEFAULT_VPS_JOBS,
    merge_crontab_text,
    remove_managed_crontab_block,
    render_managed_crontab_block,
    render_systemd_service_and_timer,
    validate_vps_paths,
)


def _read_current_crontab() -> str:
    res = subprocess.run(
        ["crontab", "-l"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return ""
    return res.stdout


def _write_crontab(content: str) -> None:
    subprocess.run(
        ["crontab", "-"],
        input=content,
        text=True,
        check=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate, preview, or install Omni AI Hub Ubuntu VPS cron/systemd schedules."
    )
    parser.add_argument(
        "--project-root",
        default=str(ROOT_DIR),
        help="Path to omni-ai-hub repository root.",
    )
    parser.add_argument(
        "--python-bin",
        default=None,
        help="Path to venv Python interpreter (default: <project-root>/venv/bin/python).",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Print managed crontab block and validation status (default if no action specified).",
    )
    parser.add_argument(
        "--install-cron",
        action="store_true",
        help="Idempotently install/update the managed block in the current user's crontab.",
    )
    parser.add_argument(
        "--uninstall-cron",
        action="store_true",
        help="Remove only the managed Omni AI Hub block from the current user's crontab.",
    )
    parser.add_argument(
        "--render-systemd-dir",
        default=None,
        help="Write hardened .service and .timer unit files to the specified directory.",
    )
    parser.add_argument(
        "--user",
        default="ubuntu",
        help="Linux user for generated systemd service units (default: ubuntu).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview crontab changes without invoking `crontab -`.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    validation = validate_vps_paths(args.project_root, python_bin=args.python_bin)
    managed_block = render_managed_crontab_block(
        args.project_root,
        python_bin=args.python_bin,
    )

    written_units: list[str] = []
    if args.render_systemd_dir:
        out_dir = Path(args.render_systemd_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for job in DEFAULT_VPS_JOBS:
            svc_txt, tmr_txt = render_systemd_service_and_timer(
                job.job_id,
                args.project_root,
                user=args.user,
                python_bin=args.python_bin,
            )
            svc_path = out_dir / f"omni-{job.job_id}.service"
            tmr_path = out_dir / f"omni-{job.job_id}.timer"
            svc_path.write_text(svc_txt, encoding="utf-8")
            tmr_path.write_text(tmr_txt, encoding="utf-8")
            written_units.extend([str(svc_path), str(tmr_path)])

    cron_action = "preview"
    merged_preview = managed_block
    if args.install_cron:
        existing = _read_current_crontab()
        merged_preview = merge_crontab_text(existing, managed_block)
        if args.dry_run:
            cron_action = "install_dry_run"
        else:
            _write_crontab(merged_preview)
            cron_action = "installed"
    elif args.uninstall_cron:
        existing = _read_current_crontab()
        merged_preview = remove_managed_crontab_block(existing)
        if args.dry_run:
            cron_action = "uninstall_dry_run"
        else:
            _write_crontab(merged_preview)
            cron_action = "uninstalled"

    payload = {
        "action": cron_action,
        "validation": validation,
        "written_systemd_units": written_units,
        "managed_crontab_block": managed_block,
    }

    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        status_label = "OK" if validation["valid"] else "MISSING_SCRIPTS"
        print(f"[Omni AI Hub VPS Cron Setup] validation={status_label} action={cron_action}")
        print(
            f"Root: {validation['project_root']} | Jobs: {validation['job_count']} | "
            f"Python Exists: {validation['python_bin_exists']}"
        )
        if written_units:
            print(f"Wrote {len(written_units)} systemd unit file(s) to {args.render_systemd_dir}")
        print("\n--- Managed Crontab Block ---")
        print(managed_block, end="")

    return 0 if validation["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
