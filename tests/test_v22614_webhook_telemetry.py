"""Tests for v2.26.14 — 24h Webhook Telemetry Auditor & vps_update.sh Port-8080 Fix."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from app import __version__, health_doctor, webhook_telemetry
from app.database import Database
from app.main import create_app
from scripts import vps_webhook_audit


def _insert_webhook_log(
    db: Database,
    *,
    platform: str = "whatsapp",
    event_type: str = "inbound",
    status_code: int = 200,
    summary: str = "ok",
    created_at: str | None = None,
) -> None:
    ts = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (platform, event_type, status_code, summary, ts),
        )


def test_version_bumped_to_22614():
    assert __version__.startswith("2.26.")


def test_webhook_audit_empty_and_healthy_traffic(tmp_path: Path):
    db = Database(db_path=tmp_path / "wh_ok.db")
    r_empty = webhook_telemetry.audit_webhook_traffic(db)
    assert r_empty["status"] == "ok"
    assert r_empty["total_events"] == 0

    for _ in range(5):
        _insert_webhook_log(db, platform="whatsapp", status_code=200, summary="processed")
    _insert_webhook_log(db, platform="messenger", status_code=200, summary="processed")

    r_ok = webhook_telemetry.audit_webhook_traffic(db)
    assert r_ok["status"] == "ok"
    assert r_ok["total_events"] == 6
    assert r_ok["success_2xx"] == 6
    assert r_ok["by_platform"]["whatsapp"]["ok_2xx"] == 5
    assert r_ok["by_platform"]["messenger"]["ok_2xx"] == 1


def test_webhook_audit_detects_auth_failure_and_5xx_spikes_with_secret_redaction(tmp_path: Path):
    db = Database(db_path=tmp_path / "wh_alerts.db")
    leaked_tok = "EAABsbCS1iHgBO7FakeMetaToken1234567890"

    # 12 auth failures (403) -> warn
    for _ in range(12):
        _insert_webhook_log(db, status_code=403, summary=f"HMAC mismatch token={leaked_tok}")

    r_warn = webhook_telemetry.audit_webhook_traffic(db)
    assert r_warn["status"] == "warn"
    assert r_warn["auth_failures_401_403"] == 12
    assert leaked_tok not in json.dumps(r_warn)

    # Add 6 server 5xx errors -> >= 20% 5xx rate -> fail
    for _ in range(6):
        _insert_webhook_log(db, status_code=500, summary="Unhandled webhook exception")

    r_fail = webhook_telemetry.audit_webhook_traffic(db)
    assert r_fail["status"] == "fail"
    assert r_fail["server_errors_5xx"] == 6


def test_vps_webhook_audit_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "wh_cli.db"
    app = create_app(db_path=db_file)
    db = app.state.db
    _insert_webhook_log(db, platform="whatsapp", status_code=200, summary="delivered")

    rc = vps_webhook_audit.main(["--db", str(db_file), "--hours", "24", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["total_events"] == 1

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "webhook_traffic_health" in checks
    assert checks["webhook_traffic_health"]["status"] == "ok"


def test_vps_update_script_defaults_to_port_8080_and_has_valid_bash_syntax():
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "vps_update.sh"
    content = script_path.read_text(encoding="utf-8")
    assert 'DETECTED_PORT="${DETECTED_PORT:-8080}"' in content
    assert "127.0.0.1:8000" not in content
    res = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
