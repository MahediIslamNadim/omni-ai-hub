"""Tests for v2.26.19 — Secret-Sanitized Diagnostic Support Bundle Exporter & CLI."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import zipfile
from pathlib import Path

from app import __version__
from app.database import Database
from app.support_bundle import (
    build_support_bundle_data,
    export_support_bundle_zip,
    redact_recursive,
)
from scripts import vps_support_bundle


def test_v22619_version_bump():
    assert __version__.startswith("2.26.")


def test_redact_recursive_scrubs_all_secret_and_phone_patterns():
    dirty = {
        "auth": "Bearer sk-1234567890abcdefghij",
        "meta": "EAAGm0PX4ZCpsBA1234567890SECRET",
        "tg": "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
        "hash": "scrypt$c2FsdF92YWx1ZQ==$ZGlnZXN0X3ZhbHVlMTIzNDU=",
        "nested": ["Call +8801712345678 or 01898765432", "api_key=super_secret_val"],
    }
    clean, hits = redact_recursive(dirty)
    assert hits >= 6
    serialized = json.dumps(clean)
    for secret in (
        "sk-1234567890abcdefghij",
        "EAAGm0PX4ZCpsBA1234567890SECRET",
        "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
        "c2FsdF92YWx1ZQ==",
        "01712345678",
        "01898765432",
        "super_secret_val",
    ):
        assert secret not in serialized


def test_build_support_bundle_data_aggregates_all_audits_without_leaking_secrets(tmp_path: Path):
    db = Database(db_path=tmp_path / "bundle_data.db")
    secret_key = "gsk_SUPER_SECRET_GROQ_KEY_99999"
    db.update_settings({"llm_api_key": secret_key, "whatsapp_access_token": "EAAG_SECRET_TOKEN_12345"})

    bundle = build_support_bundle_data(db, probe_bridge=False, window_hours=24)
    assert bundle["manifest"]["app_version"] == __version__
    assert "health_doctor" in bundle
    assert "safe_config" in bundle
    expected_audits = {
        "rbac_sessions",
        "delivery_dlq",
        "handoff_backlog",
        "lead_pipeline",
        "llm_slo",
        "webhook_traffic",
        "kb_quality",
        "storage_wal",
    }
    assert expected_audits.issubset(set(bundle["audits"].keys()))

    serialized = json.dumps(bundle)
    assert secret_key not in serialized
    assert "EAAG_SECRET_TOKEN_12345" not in serialized


def test_export_support_bundle_zip_creates_verified_archive_with_checksums_and_0600_mode(tmp_path: Path):
    db = Database(db_path=tmp_path / "bundle_zip.db")
    out_zip = tmp_path / "diag" / "support_bundle.zip"

    meta = export_support_bundle_zip(db, out_zip, probe_bridge=False, window_hours=24)
    assert out_zip.exists()
    assert meta["size_bytes"] > 0
    assert set(meta["files"]) == {
        "manifest.json",
        "health_doctor.json",
        "safe_config.json",
        "audits.json",
    }

    if os.name == "posix":
        mode = stat.S_IMODE(out_zip.stat().st_mode)
        assert mode == 0o600

    with zipfile.ZipFile(out_zip, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for fname, expected_sha in manifest["files_sha256"].items():
            actual_sha = hashlib.sha256(zf.read(fname)).hexdigest()
            assert actual_sha == expected_sha


def test_vps_support_bundle_cli_end_to_end(tmp_path: Path, capsys):
    db_file = tmp_path / "bundle_cli.db"
    Database(db_path=db_file)
    out_zip = tmp_path / "cli_diag.zip"

    rc = vps_support_bundle.main(["--db", str(db_file), "--out", str(out_zip), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["output_path"] == str(out_zip)
    assert out_zip.exists()
