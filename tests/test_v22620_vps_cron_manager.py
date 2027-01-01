"""Tests for v2.26.20 — Ubuntu VPS Cron & Systemd Operations Schedule Manager."""

from __future__ import annotations

import json
from pathlib import Path

from app import __version__
from app.vps_cron_manager import (
    BLOCK_END,
    BLOCK_START,
    DEFAULT_VPS_JOBS,
    merge_crontab_text,
    remove_managed_crontab_block,
    render_managed_crontab_block,
    render_systemd_service_and_timer,
    validate_vps_paths,
)
from scripts import vps_cron_setup

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_v22620_version_bump():
    assert __version__.startswith("2.26.")


def test_validate_vps_paths_verifies_all_default_scripts_exist():
    res = validate_vps_paths(REPO_ROOT)
    assert res["valid"] is True
    assert res["missing_scripts"] == []
    assert res["job_count"] == len(DEFAULT_VPS_JOBS)


def test_render_and_merge_crontab_is_idempotent_and_preserves_user_entries():
    block = render_managed_crontab_block(REPO_ROOT)
    assert BLOCK_START in block
    assert BLOCK_END in block
    assert "/usr/bin/flock -n" in block
    assert "scripts/vps_backup.py" in block
    assert "scripts/vps_handoff_audit.py" in block

    user_cron = "# Custom user cron\n0 1 * * * /usr/local/bin/custom_job.sh\n"
    merged_once = merge_crontab_text(user_cron, block)
    merged_twice = merge_crontab_text(merged_once, block)
    assert merged_once == merged_twice
    assert "/usr/local/bin/custom_job.sh" in merged_twice
    assert merged_twice.count(BLOCK_START) == 1

    removed = remove_managed_crontab_block(merged_twice)
    assert BLOCK_START not in removed
    assert "/usr/local/bin/custom_job.sh" in removed


def test_render_systemd_service_and_timer_includes_hardening_directives():
    svc, tmr = render_systemd_service_and_timer(
        "daily_sqlite_backup",
        REPO_ROOT,
        user="nadim",
    )
    assert "User=nadim" in svc
    assert "NoNewPrivileges=true" in svc
    assert "PrivateTmp=true" in svc
    assert "ProtectSystem=strict" in svc
    assert "scripts/vps_backup.py" in svc

    assert "OnCalendar=*-*-* 03:00:00" in tmr
    assert "Persistent=true" in tmr


def test_vps_cron_setup_cli_preview_and_systemd_export(tmp_path: Path, capsys):
    unit_dir = tmp_path / "systemd_units"
    rc = vps_cron_setup.main(
        [
            "--project-root",
            str(REPO_ROOT),
            "--render-systemd-dir",
            str(unit_dir),
            "--user",
            "ubuntu",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["validation"]["valid"] is True
    assert len(out["written_systemd_units"]) == len(DEFAULT_VPS_JOBS) * 2
    assert (unit_dir / "omni-daily_sqlite_backup.service").is_file()
    assert (unit_dir / "omni-daily_sqlite_backup.timer").is_file()
