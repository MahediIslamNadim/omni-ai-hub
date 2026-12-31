"""Tests for v2.26.9 — Global Secret-Redacting Logging Shield & Correlation Context."""

from __future__ import annotations

import logging
from pathlib import Path

from app import __version__, health_doctor, log_shield
from app.main import create_app


def test_version_bumped_to_2269():
    assert __version__.startswith("2.26.")


def test_log_shield_redacts_secrets_in_msg_args_and_exc_text():
    log_shield.log_shield_metrics.reset()
    flt = log_shield.SecretRedactingLogFilter()

    secret_meta = "EAABsbCS1iHgBO7FakeMetaToken1234567890"
    secret_openai = "sk-proj-1234567890abcdef1234567890"
    secret_google = "AIzaSyD1234567890abcdef1234567890"
    secret_tg = "123456789:AAFakeTelegramBotToken1234567890"

    # 1. Secrets in record.msg and tuple args
    rec1 = logging.LogRecord(
        name="omni_ai_hub.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=10,
        msg=f"Meta error token={secret_meta} auth=Bearer {secret_openai} url=%s",
        args=(f"https://api.telegram.org/bot{secret_tg}/sendMessage?api_key={secret_google}",),
        exc_info=None,
    )
    assert flt.filter(rec1) is True
    formatted1 = rec1.getMessage()
    for leaked in (secret_meta, secret_openai, secret_google, secret_tg):
        assert leaked not in formatted1
    assert "[REDACTED" in formatted1

    # 2. Secrets in dict args and exc_text
    rec2 = logging.LogRecord(
        name="httpx",
        level=logging.WARNING,
        pathname=__file__,
        lineno=20,
        msg="Upstream call failed: %(url)s",
        args=({"url": f"https://graph.facebook.com/v21.0/me?access_token={secret_meta}"},),
        exc_info=None,
    )
    rec2.exc_text = f"httpx.HTTPStatusError: Authorization: Bearer {secret_openai}"
    assert flt.filter(rec2) is True
    assert secret_meta not in rec2.getMessage()
    assert secret_openai not in (rec2.exc_text or "")

    snap = log_shield.log_shield_metrics.snapshot()
    assert snap["records_processed"] >= 2
    assert snap["records_redacted"] >= 2


def test_log_shield_install_is_idempotent():
    log_shield.install_global_log_shield()
    log_shield.install_global_log_shield()
    assert log_shield.is_installed() is True
    root = logging.getLogger()
    shield_filters = [f for f in root.filters if isinstance(f, log_shield.SecretRedactingLogFilter)]
    assert len(shield_filters) == 1


def test_correlation_context_and_request_id_sanitization():
    # Valid caller ID preserved
    with log_shield.correlation_context("req-2026-abc123") as rid:
        assert rid == "req-2026-abc123"
        assert log_shield.get_request_id() == "req-2026-abc123"
    assert log_shield.get_request_id() == "-"

    # Malicious header injection (CRLF / spaces / script) replaced with fresh hex ID
    unsafe_rid = log_shield.sanitize_request_id("bad\r\nX-Injected: 1")
    assert "\r" not in unsafe_rid and "\n" not in unsafe_rid
    assert len(unsafe_rid) == 12


def test_health_doctor_reports_log_secret_redaction(tmp_path: Path):
    app = create_app(db_path=tmp_path / "log_shield_doctor.db")
    db = app.state.db
    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in report["checks"]}
    assert "log_secret_redaction" in checks
    assert checks["log_secret_redaction"]["status"] == "ok"
    assert "active" in checks["log_secret_redaction"]["detail"].lower()
