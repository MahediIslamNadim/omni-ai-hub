"""Tests for Step 25: SQLite backup PRAGMA integrity_check, SHA-256 verification, and safe atomic restore."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import backup_manager
from app.database import Database


def test_create_and_verify_compressed_backup_reports_sha256_and_table_counts(tmp_path: Path) -> None:
    db_path = tmp_path / "clinic.db"
    backup_dir = tmp_path / "backups"
    db = Database(db_path)
    contact = db.upsert_contact("whatsapp", "8801711000222", "সেলিম ভাই")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="wamid.bak.1",
        content="আসসালামু আলাইকুম",
        status="received",
    )

    info = backup_manager.create_sqlite_backup(db_path, backup_dir, label="daily", compress=True)
    assert len(info["sha256"]) == 64

    verified = backup_manager.verify_backup(backup_dir, info["filename"])
    assert verified["valid"] is True
    assert verified["integrity"] == "ok"
    assert verified["sha256"] == info["sha256"]
    assert verified["tables"]["contacts"] == 1
    assert verified["tables"]["messages"] == 1


def test_verify_and_restore_reject_corrupt_backup_without_touching_live_db(tmp_path: Path) -> None:
    db_path = tmp_path / "live.db"
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_path)
    db.upsert_contact("whatsapp", "8801799000111", "জামাল ভাই")

    bad_file = backup_dir / "omni_ai_hub_20261230_010000_corrupt.db.gz"
    bad_file.write_bytes(b"NOT_A_VALID_GZIP_OR_SQLITE_FILE")

    verified = backup_manager.verify_backup(backup_dir, bad_file.name)
    assert verified["valid"] is False
    assert "gzip" in verified["integrity"].lower()

    with pytest.raises(ValueError, match="Refusing to restore invalid backup"):
        backup_manager.restore_sqlite_backup(backup_dir, bad_file.name, db_path)

    # Live DB must remain untouched
    assert len(db.list_contacts()) == 1
    assert db.list_contacts()[0]["display_name"] == "জামাল ভাই"


def test_restore_sqlite_backup_recovers_data_and_creates_pre_restore_safety_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / "restore_test.db"
    backup_dir = tmp_path / "backups"
    db = Database(db_path)
    db.upsert_contact("whatsapp", "8801711111111", "প্রথম রোগী")
    snap = backup_manager.create_sqlite_backup(db_path, backup_dir, label="clean", compress=True)

    # Mutate live DB after snapshot
    db.upsert_contact("whatsapp", "8801722222222", "দ্বিতীয় রোগী")
    assert len(db.list_contacts()) == 2

    res = backup_manager.restore_sqlite_backup(backup_dir, snap["filename"], db_path, create_safety_backup=True)
    assert res["restored_from"] == snap["filename"]
    assert res["safety_backup"] is not None
    assert "pre_restore" in res["safety_backup"]

    # Live DB now matches snapshot (1 contact), while pre_restore backup preserves the 2-contact state
    db_after = Database(db_path)
    assert len(db_after.list_contacts()) == 1
    assert db_after.list_contacts()[0]["display_name"] == "প্রথম রোগী"

    safety_verified = backup_manager.verify_backup(backup_dir, res["safety_backup"])
    assert safety_verified["valid"] is True
    assert safety_verified["tables"]["contacts"] == 2
