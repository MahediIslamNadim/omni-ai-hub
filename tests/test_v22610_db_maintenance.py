"""Tests for v2.26.10 — SQLite WAL Bloat Audit & Cron-Ready VPS Maintenance CLI."""

from __future__ import annotations

import json
from pathlib import Path

from app import __version__, db_maintenance, health_doctor
from app.database import Database
from app.main import create_app
from scripts import vps_maintenance


def test_version_bumped_to_22610():
    assert __version__.startswith("2.26.")


def test_audit_storage_and_wal_thresholds(tmp_path: Path):
    db_file = tmp_path / "wal_audit.db"
    db = Database(db_path=db_file)

    # Fresh DB -> OK
    r_ok = db_maintenance.audit_storage_and_wal(db, warn_wal_mb=1.0, fail_wal_mb=2.0)
    assert r_ok["status"] == "ok"
    assert r_ok["wal_size_mb"] < 1.0

    # Simulate 1.2 MB WAL file -> WARN
    wal_file = Path(f"{db_file}-wal")
    wal_file.write_bytes(b"0" * int(1.2 * 1024 * 1024))
    r_warn = db_maintenance.audit_storage_and_wal(db, warn_wal_mb=1.0, fail_wal_mb=2.0)
    assert r_warn["status"] == "warn"
    assert "elevated" in r_warn["detail"].lower()

    # Simulate 2.5 MB WAL file -> FAIL
    wal_file.write_bytes(b"0" * int(2.5 * 1024 * 1024))
    r_fail = db_maintenance.audit_storage_and_wal(db, warn_wal_mb=1.0, fail_wal_mb=2.0)
    assert r_fail["status"] == "fail"
    assert "critical" in r_fail["detail"].lower()


def test_run_safe_vps_maintenance_prunes_old_logs_and_verifies_integrity(tmp_path: Path):
    db_file = tmp_path / "maint.db"
    db = Database(db_path=db_file)

    # Insert old (2024) and recent (2099) logs
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at) "
            "VALUES ('whatsapp', 'inbound', 200, 'old', '2024-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at) "
            "VALUES ('whatsapp', 'inbound', 200, 'fresh', '2099-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO llm_usage_logs (platform, route_used, provider_used, model_used, status, tokens_used, latency_ms, created_at) "
            "VALUES ('whatsapp', 'text', 'primary', 'gemini-3.5-flash-lite', 'ok', 100, 120, '2024-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO llm_usage_logs (platform, route_used, provider_used, model_used, status, tokens_used, latency_ms, created_at) "
            "VALUES ('whatsapp', 'text', 'primary', 'gemini-3.5-flash-lite', 'ok', 150, 110, '2099-01-01T00:00:00Z')"
        )

    res = db_maintenance.run_safe_vps_maintenance(
        db,
        webhook_logs_days=30,
        llm_logs_days=90,
        run_optimize=True,
        run_vacuum=True,
    )
    assert res["ok"] is True
    assert res["integrity_check"] == "ok"
    assert res["deleted_webhook_logs"] == 1
    assert res["deleted_llm_logs"] == 1
    assert res["wal_checkpointed"] is True
    assert res["optimized"] is True
    assert res["vacuumed"] is True

    # Recent rows must still be preserved
    assert res["storage"]["table_counts"]["webhook_logs"] == 1
    assert res["storage"]["table_counts"]["llm_usage_logs"] == 1


def test_vps_maintenance_cli_audit_and_run_json(tmp_path: Path, capsys):
    db_file = tmp_path / "cli_maint.db"
    Database(db_path=db_file)

    # Audit-only mode
    rc1 = vps_maintenance.main(["--db", str(db_file), "--audit-only", "--json"])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["mode"] == "audit_only"
    assert out1["status"] == "ok"

    # Full maintenance mode
    rc2 = vps_maintenance.main(["--db", str(db_file), "--webhook-days", "30", "--llm-days", "90", "--json"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["mode"] == "maintenance"
    assert out2["ok"] is True
    assert out2["integrity_check"] == "ok"


def test_health_doctor_reports_wal_and_storage_bloat(tmp_path: Path):
    app = create_app(db_path=tmp_path / "wal_doctor.db")
    db = app.state.db
    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in report["checks"]}
    assert "wal_and_storage_bloat" in checks
    assert checks["wal_and_storage_bloat"]["status"] == "ok"
    assert "wal" in checks["wal_and_storage_bloat"]["detail"].lower()
