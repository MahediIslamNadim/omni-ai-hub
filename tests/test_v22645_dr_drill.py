"""Tests for v2.26.45 — Automated Disaster-Recovery Restore Dry-Run Drill & Backup Schema Verifier."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app import __version__, backup_manager, dr_drill, security
from app.database import Database
from scripts import vps_dr_drill


def _seed_clinic_db(db_path: Path) -> Database:
    db = Database(db_path)
    contact = db.upsert_contact("whatsapp", "8801711000001", "Rahim Uddin")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="খতনা খরচ কত?",
    )
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="আমাদের ক্লিনিকে আধুনিক ডিভাইস খতনা করা হয়।",
        status="sent",
    )
    db.upsert_captured_lead(
        contact_id=contact["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Rahim Uddin",
        phone="01711000001",
        address="Katkhal, Mithamain",
        product="Device Cosmetic Circumcision",
        notes="Friday afternoon",
    )
    db.create_kb(
        title="Clinic Hours",
        category="clinic",
        keywords="hours,open,সময়",
        content="প্রতিদিন বিকাল ৩টা থেকে রাত ৯টা খোলা।",
    )
    db.create_user("admin", security.hash_password("StrongPassword123!"), role="admin")
    return db


def test_v22645_version_and_backup_inspect_tables(tmp_path: Path):
    assert __version__ >= "2.26.45"
    db = _seed_clinic_db(tmp_path / "clinic.db")
    snap = backup_manager.create_sqlite_backup(db.db_path, label="schema_check", compress=True)
    verified = backup_manager.verify_backup(backup_manager.get_backup_dir(db.db_path), snap["filename"])

    assert verified["valid"] is True
    tables = verified["tables"]
    # Real production tables must now be inspected accurately
    assert tables["contacts"] == 1
    assert tables["messages"] == 2
    assert tables["leads"] == 1
    assert tables["knowledge_base"] == 1
    assert tables["admin_users"] == 1
    assert "settings" in tables


def test_dr_drill_passes_isolated_restore_without_touching_live_db(tmp_path: Path):
    db_path = tmp_path / "prod.db"
    _seed_clinic_db(db_path)
    bdir = backup_manager.get_backup_dir(db_path)
    snap = backup_manager.create_sqlite_backup(db_path, bdir, label="daily", compress=True)
    live_mtime_before = db_path.stat().st_mtime

    report = dr_drill.run_restore_drill(db_path, bdir)

    assert report["status"] == "ok"
    assert report["reason"] == "drill_passed"
    assert report["backup"]["filename"] == snap["filename"]
    assert report["backup"]["sha256"] == snap["sha256"]
    assert report["restore"]["integrity_ok"] is True
    assert report["restore"]["foreign_key_ok"] is True
    assert report["restore"]["schema_boot_ok"] is True
    assert report["restore"]["missing_tables"] == []
    assert report["table_counts"]["restored"]["contacts"] == 1
    assert report["table_counts"]["restored"]["knowledge_base"] == 1
    assert report["table_counts"]["drift"]["contacts"]["delta"] == 0
    assert report["warnings"] == []
    assert report["errors"] == []
    # Live DB must remain untouched
    assert db_path.stat().st_mtime == live_mtime_before

    bn_text = dr_drill.format_dr_drill_report(report, lang="bn")
    en_text = dr_drill.format_dr_drill_report(report, lang="en")
    assert "[OK]" in bn_text and "DR রিস্টোর ড্রাই-রান ড্রিল" in bn_text
    assert "[OK]" in en_text and "DR Restore Dry-Run Drill" in en_text


def test_dr_drill_no_backups_and_create_if_missing(tmp_path: Path):
    db_path = tmp_path / "empty_bdir.db"
    _seed_clinic_db(db_path)
    bdir = tmp_path / "custom_backups"

    warn_report = dr_drill.run_restore_drill(db_path, bdir)
    assert warn_report["status"] == "warn"
    assert warn_report["reason"] == "no_backups"
    assert warn_report["created_snapshot"] is False

    ok_report = dr_drill.run_restore_drill(db_path, bdir, create_if_missing=True)
    assert ok_report["status"] == "ok"
    assert ok_report["created_snapshot"] is True
    assert ok_report["restore"]["schema_boot_ok"] is True


def test_dr_drill_detects_corrupt_backup_and_row_drift(tmp_path: Path):
    db_path = tmp_path / "drift.db"
    db = _seed_clinic_db(db_path)
    bdir = backup_manager.get_backup_dir(db_path)
    snap = backup_manager.create_sqlite_backup(db_path, bdir, label="before_growth", compress=True)

    # Add 5 more contacts to live DB so drift > 25%
    for idx in range(2, 7):
        db.upsert_contact("whatsapp", f"880171100000{idx}", f"Patient {idx}")

    drift_report = dr_drill.run_restore_drill(db_path, bdir, filename=snap["filename"], drift_warn_pct=25.0)
    assert drift_report["status"] == "warn"
    assert drift_report["reason"] == "restored_with_warnings"
    assert drift_report["table_counts"]["drift"]["contacts"]["live"] == 6
    assert drift_report["table_counts"]["drift"]["contacts"]["restored"] == 1
    assert any("contacts" in w for w in drift_report["warnings"])

    # Corrupt backup must fail hard
    bad_file = bdir / "omni_ai_hub_20270102_120000_corrupt.db.gz"
    bad_file.write_bytes(b"not-a-valid-gzip-stream")
    fail_report = dr_drill.run_restore_drill(db_path, bdir, filename=bad_file.name)
    assert fail_report["status"] == "fail"
    assert fail_report["reason"] == "restore_failed"
    assert fail_report["errors"]


def test_dr_drill_detects_missing_core_tables(tmp_path: Path):
    # Create a valid SQLite DB that is missing required OmniAI Hub tables
    bdir = tmp_path / "partial_backups"
    bdir.mkdir(parents=True, exist_ok=True)
    partial_file = bdir / "omni_ai_hub_20270102_110000_partial.db"
    conn = sqlite3.connect(str(partial_file))
    conn.execute("CREATE TABLE contacts (id INTEGER PRIMARY KEY, name TEXT)")
    conn.commit()
    conn.close()

    report = dr_drill.run_restore_drill(tmp_path / "nonexistent_live.db", bdir, filename=partial_file.name)
    assert report["status"] == "fail"
    assert report["restore"]["integrity_ok"] is True
    assert "messages" in report["restore"]["missing_tables"]
    assert "knowledge_base" in report["restore"]["missing_tables"]


def test_vps_dr_drill_cli_exit_codes_and_json(tmp_path: Path, capsys):
    db_path = tmp_path / "cli_prod.db"
    _seed_clinic_db(db_path)
    bdir = tmp_path / "cli_backups"

    # 1. No backups -> exit code 1 (WARN)
    rc_warn = vps_dr_drill.main(["--db-path", str(db_path), "--backup-dir", str(bdir), "--json"])
    assert rc_warn == 1
    out_warn = json.loads(capsys.readouterr().out)
    assert out_warn["status"] == "warn"

    # 2. --create-if-missing -> exit code 0 (OK)
    rc_ok = vps_dr_drill.main(
        ["--db-path", str(db_path), "--backup-dir", str(bdir), "--create-if-missing", "--json"]
    )
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["status"] == "ok"
    assert out_ok["restore"]["schema_boot_ok"] is True

    # 3. Missing explicit filename -> exit code 2 (FAIL)
    rc_fail = vps_dr_drill.main(
        [
            "--db-path",
            str(db_path),
            "--backup-dir",
            str(bdir),
            "--filename",
            "omni_ai_hub_20270102_000000_missing.db.gz",
            "--lang",
            "en",
        ]
    )
    assert rc_fail == 2
    out_fail = capsys.readouterr().out
    assert "[FAIL]" in out_fail
