"""Tests for v2.26.18 — Human-Handoff Backlog Auditor & Safe Stale-Chat Auto-Resume CLI."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import __version__, health_doctor
from app.database import Database
from app.handoff_backlog_audit import audit_handoff_backlog, resume_stale_paused_chats
from scripts import vps_handoff_audit


def _seed_paused_contact(
    db: Database,
    *,
    external_id: str,
    platform: str = "whatsapp",
    tags: str = "",
    inbound_hours_ago: float | None = None,
    human_reply_hours_ago: float | None = None,
    last_msg_hours_ago: float = 1.0,
) -> int:
    now = datetime.now(timezone.utc)
    last_ts = (now - timedelta(hours=last_msg_hours_ago)).isoformat(timespec="seconds")
    contact = db.upsert_contact(platform, external_id, "Patient")
    cid = int(contact["id"])
    with db.connect() as conn:
        conn.execute(
            "UPDATE contacts SET ai_paused = 1, tags = ?, last_message_at = ? WHERE id = ?",
            (tags, last_ts, cid),
        )
        if inbound_hours_ago is not None:
            in_ts = (now - timedelta(hours=inbound_hours_ago)).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO messages (contact_id, platform, direction, sender_type, external_msg_id, content, status, error_detail, created_at)
                VALUES (?, ?, 'inbound', 'customer', NULL, 'Need help', 'received', '', ?)
                """,
                (cid, platform, in_ts),
            )
        if human_reply_hours_ago is not None:
            out_ts = (now - timedelta(hours=human_reply_hours_ago)).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO messages (contact_id, platform, direction, sender_type, external_msg_id, content, status, error_detail, created_at)
                VALUES (?, ?, 'outbound', 'human', NULL, 'Staff reply', 'sent', '', ?)
                """,
                (cid, platform, out_ts),
            )
    return cid


def test_v22618_version_bump():
    assert __version__.startswith("2.26.")


def test_handoff_audit_healthy_on_empty_and_recently_handled_db(tmp_path: Path):
    db = Database(db_path=tmp_path / "handoff_ok.db")
    rep_empty = audit_handoff_backlog(db)
    assert rep_empty["status"] == "ok"
    assert rep_empty["metrics"]["total_paused"] == 0

    # Paused contact already answered by human 1 hour ago -> healthy
    _seed_paused_contact(
        db,
        external_id="8801711112222",
        inbound_hours_ago=2.0,
        human_reply_hours_ago=1.0,
        last_msg_hours_ago=1.0,
    )
    rep_ok = audit_handoff_backlog(db)
    assert rep_ok["status"] == "ok"
    assert rep_ok["metrics"]["total_paused"] == 1
    assert rep_ok["metrics"]["waiting_critical_count"] == 0
    assert rep_ok["metrics"]["waiting_warn_count"] == 0


def test_handoff_audit_detects_critical_waiting_and_masks_phone_pii(tmp_path: Path):
    db = Database(db_path=tmp_path / "handoff_fail.db")
    raw_phone = "8801798765432"
    _seed_paused_contact(
        db,
        external_id=raw_phone,
        inbound_hours_ago=16.0,
        human_reply_hours_ago=None,
        last_msg_hours_ago=16.0,
    )

    rep = audit_handoff_backlog(db, waiting_warn_hours=2.0, waiting_fail_hours=12.0)
    assert rep["status"] == "fail"
    assert rep["metrics"]["waiting_critical_count"] == 1

    serialized = json.dumps(rep)
    assert raw_phone not in serialized
    assert "880****5432" in serialized


def test_resume_stale_paused_chats_respects_protected_tags_and_dry_run(tmp_path: Path):
    db = Database(db_path=tmp_path / "handoff_resume.db")
    # 1. Stale resolved chat (idle 100h, human replied after inbound) -> resumable
    cid_stale = _seed_paused_contact(
        db,
        external_id="8801700001111",
        tags="followup",
        inbound_hours_ago=105.0,
        human_reply_hours_ago=100.0,
        last_msg_hours_ago=100.0,
    )
    # 2. Protected VIP/blocked chat (idle 200h) -> must NOT be auto-resumed
    cid_vip = _seed_paused_contact(
        db,
        external_id="8801700002222",
        tags="vip, manual_only",
        inbound_hours_ago=205.0,
        human_reply_hours_ago=200.0,
        last_msg_hours_ago=200.0,
    )
    # 3. Active waiting chat (no human reply) -> must NOT be auto-resumed
    cid_waiting = _seed_paused_contact(
        db,
        external_id="8801700003333",
        inbound_hours_ago=80.0,
        human_reply_hours_ago=None,
        last_msg_hours_ago=80.0,
    )

    dry = resume_stale_paused_chats(db, stale_hours=72.0, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["resumed_contact_ids"] == [cid_stale]

    applied = resume_stale_paused_chats(db, stale_hours=72.0, dry_run=False)
    assert applied["resumed_count"] == 1
    assert applied["resumed_contact_ids"] == [cid_stale]

    # Explicit contact resume on protected VIP should also be blocked
    vip_attempt = resume_stale_paused_chats(db, contact_id=cid_vip)
    assert vip_attempt["resumed_count"] == 0
    assert vip_attempt["skipped_protected_ids"] == [cid_vip]

    with db.connect() as conn:
        paused_map = {
            int(r["id"]): int(r["ai_paused"])
            for r in conn.execute("SELECT id, ai_paused FROM contacts").fetchall()
        }
    assert paused_map[cid_stale] == 0
    assert paused_map[cid_vip] == 1
    assert paused_map[cid_waiting] == 1


def test_vps_handoff_audit_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "handoff_cli.db"
    db = Database(db_path=db_file)
    _seed_paused_contact(
        db,
        external_id="8801812345678",
        inbound_hours_ago=120.0,
        human_reply_hours_ago=110.0,
        last_msg_hours_ago=110.0,
    )

    rc = vps_handoff_audit.main(["--db", str(db_file), "--resume-stale", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"]["resumed_count"] == 1
    assert out["audit"]["status"] == "ok"
    assert out["audit"]["metrics"]["total_paused"] == 0

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "handoff_backlog_health" in checks
    assert checks["handoff_backlog_health"]["status"] == "ok"
