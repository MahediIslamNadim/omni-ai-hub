"""Tests for v2.26.17 — Outbound Delivery DLQ Auditor & Safe Replay/Purge CLI."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import __version__, health_doctor, retry_queue
from app.database import Database
from app.delivery_dlq_audit import (
    audit_delivery_dlq,
    purge_old_dlq_entries,
    requeue_dlq_messages,
)
from scripts import vps_delivery_audit


def _seed_failed_outbound(
    db: Database,
    *,
    platform: str = "whatsapp",
    tracker_status: str = "exhausted",
    last_error: str = "ConnectTimeout",
    hours_ago: float = 1.0,
    with_tracker: bool = True,
) -> int:
    retry_queue.ensure_tables(db)
    contact = db.upsert_contact(platform, f"user-{platform}", "Test Customer")
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (contact_id, platform, direction, sender_type, external_msg_id, content, status, error_detail, created_at)
            VALUES (?, ?, 'outbound', 'ai', NULL, 'Test reply', 'failed', ?, ?)
            """,
            (int(contact["id"]), platform, last_error, ts),
        )
        msg_id = int(cur.lastrowid)
        if with_tracker:
            conn.execute(
                """
                INSERT INTO outbound_retry_tracker (message_id, attempt_count, status, next_retry_at, last_error, updated_at)
                VALUES (?, 3, ?, '', ?, ?)
                """,
                (msg_id, tracker_status, last_error, ts),
            )
    return msg_id


def test_v22617_version_bump():
    assert __version__.startswith("2.26.")


def test_dlq_audit_healthy_on_empty_and_recovered_queue(tmp_path: Path):
    db = Database(db_path=tmp_path / "dlq_ok.db")
    rep_empty = audit_delivery_dlq(db)
    assert rep_empty["status"] == "ok"
    assert rep_empty["metrics"]["window_exhausted"] == 0

    _seed_failed_outbound(db, tracker_status="recovered", last_error="")
    rep_rec = audit_delivery_dlq(db)
    assert rep_rec["status"] == "ok"
    assert rep_rec["metrics"]["window_recovered"] == 1


def test_dlq_audit_detects_exhausted_permanent_errors_and_redacts_secrets(tmp_path: Path):
    db = Database(db_path=tmp_path / "dlq_fail.db")
    leaked_token = "EAAGm0PX4ZCpsBA1234567890SECRET"
    leaked_phone = "01798765432"

    for _ in range(5):
        _seed_failed_outbound(
            db,
            platform="messenger",
            tracker_status="permanent_error",
            last_error=f"Invalid OAuth Bearer {leaked_token} for phone {leaked_phone}",
            hours_ago=2.0,
        )
    for _ in range(3):
        _seed_failed_outbound(
            db,
            platform="whatsapp",
            tracker_status="exhausted",
            last_error="QR Bridge 503 Service Unavailable",
            hours_ago=3.0,
        )

    rep = audit_delivery_dlq(db, window_hours=24)
    assert rep["status"] == "fail"
    assert rep["metrics"]["window_permanent_error"] == 5
    assert rep["metrics"]["window_exhausted"] == 3
    assert rep["platform_failures"]["messenger"] == 5
    assert rep["platform_failures"]["whatsapp"] == 3

    serialized = json.dumps(rep)
    assert leaked_token not in serialized
    assert leaked_phone not in serialized
    assert "[REDACTED]" in serialized


def test_requeue_dlq_respects_permanent_guard_and_purge_old_entries(tmp_path: Path):
    db = Database(db_path=tmp_path / "dlq_replay.db")
    id_exh = _seed_failed_outbound(db, tracker_status="exhausted", hours_ago=1.0)
    id_perm = _seed_failed_outbound(db, tracker_status="permanent_error", hours_ago=1.0)
    id_old = _seed_failed_outbound(db, tracker_status="recovered", hours_ago=24 * 45)

    # Single permanent_error should be blocked unless include_permanent=True
    r_blocked = requeue_dlq_messages(db, message_id=id_perm, include_permanent=False)
    assert r_blocked["requeued_count"] == 0
    assert r_blocked["skipped_permanent_ids"] == [id_perm]

    # Batch requeue_exhausted should only reset id_exh
    r_batch = requeue_dlq_messages(db, requeue_exhausted=True, include_permanent=False)
    assert r_batch["requeued_count"] == 1
    assert r_batch["requeued_message_ids"] == [id_exh]

    # Purge entries older than 30 days should remove id_old only
    r_purge = purge_old_dlq_entries(db, older_than_days=30)
    assert r_purge["purged_count"] == 1

    with db.connect() as conn:
        statuses = {
            r["message_id"]: r["status"]
            for r in conn.execute("SELECT message_id, status FROM outbound_retry_tracker").fetchall()
        }
    assert statuses[id_exh] == "retrying"
    assert statuses[id_perm] == "permanent_error"
    assert id_old not in statuses


def test_vps_delivery_audit_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "dlq_cli.db"
    db = Database(db_path=db_file)
    id_exh = _seed_failed_outbound(db, tracker_status="exhausted", hours_ago=1.0)

    rc = vps_delivery_audit.main(["--db", str(db_file), "--requeue-id", str(id_exh), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["audit"]["status"] == "ok"
    assert out["actions"]["requeue"]["requeued_count"] == 1

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "delivery_dlq_health" in checks
    assert checks["delivery_dlq_health"]["status"] == "ok"
