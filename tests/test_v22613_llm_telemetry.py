"""Tests for v2.26.13 — 24h LLM SLO Latency (p50/p95), Error-Rate & Fallback Telemetry."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app import __version__, health_doctor, llm_telemetry
from app.database import Database
from app.main import create_app
from scripts import vps_llm_telemetry


def _insert_llm_log(
    db: Database,
    *,
    status: str = "ok",
    latency_ms: int = 400,
    tokens_used: int = 120,
    route_used: str = "text",
    model_used: str = "gemini-3.5-flash-lite",
    fallback_reason: str = "",
    created_at: str | None = None,
) -> None:
    ts = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_usage_logs
                (platform, route_used, provider_used, model_used, status, tokens_used, latency_ms, fallback_reason, created_at)
            VALUES ('whatsapp', ?, 'primary', ?, ?, ?, ?, ?, ?)
            """,
            (route_used, model_used, status, tokens_used, latency_ms, fallback_reason, ts),
        )


def test_version_bumped_to_22613():
    assert __version__.startswith("2.26.")


def test_llm_slo_empty_and_healthy_window(tmp_path: Path):
    db = Database(db_path=tmp_path / "slo_ok.db")
    r_empty = llm_telemetry.compute_llm_slo_report(db)
    assert r_empty["status"] == "ok"
    assert r_empty["total_calls"] == 0

    for lat in (250, 300, 400, 500, 650, 900):
        _insert_llm_log(db, status="ok", latency_ms=lat, tokens_used=150)

    r_ok = llm_telemetry.compute_llm_slo_report(db)
    assert r_ok["status"] == "ok"
    assert r_ok["total_calls"] == 6
    assert r_ok["error_rate_pct"] == 0.0
    assert r_ok["latency_ms"]["p50"] == 400
    assert r_ok["latency_ms"]["p95"] == 900
    assert r_ok["total_tokens"] == 900
    assert "text" in r_ok["by_route"]


def test_llm_slo_detects_high_p95_latency_and_fallback_degradation(tmp_path: Path):
    db = Database(db_path=tmp_path / "slo_warn.db")
    # 5 calls with 2 fallbacks (40% fallback rate) and p95 = 9500ms -> warn
    for i, lat in enumerate((600, 700, 800, 1200, 9500)):
        st = "fallback" if i < 2 else "ok"
        _insert_llm_log(db, status=st, latency_ms=lat, fallback_reason="429 rate limit" if st == "fallback" else "")

    r_warn = llm_telemetry.compute_llm_slo_report(db)
    assert r_warn["status"] == "warn"
    assert r_warn["latency_ms"]["p95"] == 9500
    assert r_warn["fallback_rate_pct"] == 40.0
    assert r_warn["top_fallback_reasons"][0]["reason"] == "429 rate limit"


def test_llm_slo_detects_critical_error_rate_and_redacts_secrets(tmp_path: Path):
    db = Database(db_path=tmp_path / "slo_fail.db")
    leaked = "sk-proj-LeakedFallbackKey1234567890abcdef"
    for _ in range(3):
        _insert_llm_log(db, status="ok", latency_ms=300)
    for _ in range(3):
        _insert_llm_log(db, status="error", latency_ms=1500, fallback_reason=f"Auth failed Bearer {leaked}")

    r_fail = llm_telemetry.compute_llm_slo_report(db)
    assert r_fail["status"] == "fail"
    assert r_fail["error_rate_pct"] == 50.0
    serialized = json.dumps(r_fail)
    assert leaked not in serialized


def test_vps_llm_telemetry_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "slo_cli.db"
    app = create_app(db_path=db_file)
    db = app.state.db
    for lat in (300, 450, 500, 600, 750):
        _insert_llm_log(db, status="ok", latency_ms=lat, tokens_used=100)

    rc = vps_llm_telemetry.main(["--db", str(db_file), "--hours", "24", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["total_calls"] == 5
    assert out["latency_ms"]["p95"] == 750

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "llm_slo_telemetry" in checks
    assert checks["llm_slo_telemetry"]["status"] == "ok"
