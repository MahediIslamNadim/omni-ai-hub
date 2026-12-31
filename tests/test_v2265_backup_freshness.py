"""Tests for v2.26.5 — Automated SQLite Backup Freshness Audit & VPS Backup CLI."""

from __future__ import annotations

import json
import time
from pathlib import Path

from app import __version__, backup_manager, health_doctor
from app.main import create_app
from scripts import vps_backup


def test_version_bumped_to_2265():
    assert __version__.startswith("2.26.")


def test_backup_freshness_no_backups_warns(tmp_path: Path):
    app = create_app(db_path=tmp_path / "empty_bak.db")
    db = app.state.db
    report = backup_manager.check_backup_freshness(db.db_path, verify_latest=True)
    assert report["status"] == "warn"
    assert report["reason"] == "no_backups"
    assert report["count"] == 0
    assert report["latest"] is None


def test_backup_freshness_fresh_and_stale(tmp_path: Path):
    app = create_app(db_path=tmp_path / "fresh_bak.db")
    db = app.state.db
    created = backup_manager.create_sqlite_backup(db.db_path, label="daily", compress=True)
    now_ts = time.time()

    fresh = backup_manager.check_backup_freshness(
        db.db_path, max_age_hours=26.0, verify_latest=True, now_ts=now_ts + 3600
    )
    assert fresh["status"] == "ok"
    assert fresh["reason"] == "fresh_and_verified"
    assert fresh["verified"] is True
    assert fresh["count"] == 1
    assert fresh["latest"]["filename"] == created["filename"]

    # Simulate 30 hours elapsed -> stale warning
    stale = backup_manager.check_backup_freshness(
        db.db_path, max_age_hours=26.0, verify_latest=True, now_ts=now_ts + (30 * 3600)
    )
    assert stale["status"] == "warn"
    assert stale["reason"] == "stale_backup"
    assert stale["verified"] is True
    assert stale["age_hours"] >= 29.9


def test_backup_freshness_corrupt_latest_fails(tmp_path: Path):
    app = create_app(db_path=tmp_path / "corrupt_bak.db")
    db = app.state.db
    bdir = backup_manager.get_backup_dir(db.db_path)
    bdir.mkdir(parents=True, exist_ok=True)
    corrupt_file = bdir / "omni_ai_hub_20261231_120000_cron.db.gz"
    corrupt_file.write_bytes(b"not-a-valid-gzip-stream")

    report = backup_manager.check_backup_freshness(db.db_path, verify_latest=True)
    assert report["status"] == "fail"
    assert report["reason"] == "corrupt_latest"
    assert report["verified"] is False


def test_health_doctor_surfaces_backup_freshness_check(tmp_path: Path):
    app = create_app(db_path=tmp_path / "doctor_bak.db")
    db = app.state.db

    r1 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks1 = {c["id"]: c for c in r1["checks"]}
    assert "backup_freshness" in checks1
    assert checks1["backup_freshness"]["status"] == "warn"

    backup_manager.create_sqlite_backup(db.db_path, label="doctor_test", compress=True)
    r2 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks2 = {c["id"]: c for c in r2["checks"]}
    assert checks2["backup_freshness"]["status"] == "ok"
    assert "verified" in checks2["backup_freshness"]["detail"].lower()


def test_vps_backup_cli_end_to_end(tmp_path: Path, capsys):
    app = create_app(db_path=tmp_path / "cli_bak.db")
    db = app.state.db

    # Verify-only before any backup -> exit 1 (warn)
    rc_warn = vps_backup.main(["--db-path", str(db.db_path), "--verify-only", "--json"])
    assert rc_warn == 1
    out_warn = json.loads(capsys.readouterr().out)
    assert out_warn["status"] == "warn"

    # Run backup creation + verification -> exit 0 (ok)
    rc_ok = vps_backup.main(["--db-path", str(db.db_path), "--keep", "7", "--json"])
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["status"] == "ok"
    assert out_ok["verification"]["valid"] is True

    # Verify-only after backup -> exit 0 (ok)
    rc_v = vps_backup.main(["--db-path", str(db.db_path), "--verify-only", "--json"])
    assert rc_v == 0
    out_v = json.loads(capsys.readouterr().out)
    assert out_v["status"] == "ok"
    assert out_v["verified"] is True
