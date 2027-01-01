"""Tests for v2.26.15 — Lead, Order & Appointment Pipeline SLA / Stale-Lead Auditor."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import __version__, health_doctor, lead_sla_audit
from app.database import Database
from app.main import create_app
from scripts import vps_lead_audit


def _insert_lead(
    db: Database,
    *,
    status: str = "new",
    lead_type: str = "appointment",
    phone: str = "01712345678",
    hours_ago: float = 1.0,
) -> None:
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO leads (platform, lead_type, customer_name, phone, address, product, notes, status, created_at, updated_at)
            VALUES ('whatsapp', ?, 'Patient', ?, 'Katkhal', 'Circumcision', '', ?, ?, ?)
            """,
            (lead_type, phone, status, ts, ts),
        )


def test_version_bumped_to_22615():
    assert __version__.startswith("2.26.")


def test_lead_pipeline_empty_and_fresh_healthy(tmp_path: Path):
    db = Database(db_path=tmp_path / "lead_ok.db")
    r_empty = lead_sla_audit.audit_lead_pipeline(db)
    assert r_empty["status"] == "ok"
    assert r_empty["total_leads"] == 0

    _insert_lead(db, status="new", phone="01711112222", hours_ago=2.0)
    _insert_lead(db, status="confirmed", phone="01811113333", hours_ago=5.0)

    r_ok = lead_sla_audit.audit_lead_pipeline(db)
    assert r_ok["status"] == "ok"
    assert r_ok["new_total"] == 1
    assert r_ok["stale_warn_count"] == 0
    assert r_ok["conversion_rate_pct"] == 50.0


def test_lead_pipeline_detects_stale_warn_duplicates_and_masks_phone_pii(tmp_path: Path):
    db = Database(db_path=tmp_path / "lead_warn.db")
    raw_phone = "01798765432"
    # Same phone in BD +880 format and Bangla digits -> 1 duplicate phone group + 1 stale (>12h)
    _insert_lead(db, status="new", phone="+8801798765432", hours_ago=20.0)
    _insert_lead(db, status="new", phone="০১৭৯৮৭৬৫৪৩২", hours_ago=2.0)

    rep = lead_sla_audit.audit_lead_pipeline(db)
    assert rep["status"] == "warn"
    assert rep["stale_warn_count"] == 1
    assert rep["duplicate_phone_groups"] == 1
    serialized = json.dumps(rep)
    assert raw_phone not in serialized
    assert "017****5432" in serialized


def test_lead_pipeline_detects_critical_48h_stale_leads_and_computes_conversion_rate(tmp_path: Path):
    db = Database(db_path=tmp_path / "lead_fail.db")
    _insert_lead(db, status="new", phone="01911223344", hours_ago=60.0)
    _insert_lead(db, status="completed", phone="01611223344", hours_ago=72.0)
    _insert_lead(db, status="confirmed", phone="01511223344", hours_ago=10.0)
    _insert_lead(db, status="cancelled", phone="01311223344", hours_ago=80.0)

    rep = lead_sla_audit.audit_lead_pipeline(db)
    assert rep["status"] == "fail"
    assert rep["stale_fail_count"] == 1
    assert rep["conversion_rate_pct"] == 50.0


def test_vps_lead_audit_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "lead_cli.db"
    app = create_app(db_path=db_file)
    db = app.state.db
    _insert_lead(db, status="new", phone="01755556666", hours_ago=1.5)

    rc = vps_lead_audit.main(["--db", str(db_file), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["new_total"] == 1

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "lead_pipeline_health" in checks
    assert checks["lead_pipeline_health"]["status"] == "ok"
