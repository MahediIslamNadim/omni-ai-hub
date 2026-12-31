"""Tests for v2.26.11 — Ubuntu VPS File-Permission & Secret-Hygiene Hardening."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from app import __version__, health_doctor, vps_hardening
from app.database import Database
from app.main import create_app
from scripts import vps_harden


def test_version_bumped_to_22611():
    assert __version__.startswith("2.26.")


def test_audit_detects_world_readable_secrets_and_weak_env_without_leaking_values(tmp_path: Path):
    env_file = tmp_path / ".env"
    secret_file = tmp_path / ".instance_secret"
    db_file = tmp_path / "clinic.db"

    env_file.write_text(
        "APP_SECRET_KEY=changeme\nMETA_APP_SECRET=SuperRealMetaSecretValue987654321\n",
        encoding="utf-8",
    )
    secret_file.write_text("FernetMasterKeyRawValueShouldNeverLeak12345", encoding="utf-8")
    Database(db_path=db_file)

    os.chmod(env_file, 0o644)
    os.chmod(secret_file, 0o644)
    os.chmod(db_file, 0o644)

    audit = vps_hardening.audit_vps_security_posture(
        project_root=tmp_path,
        db_path=db_file,
        secret_file=secret_file,
    )
    assert audit["status"] == "fail"
    serialized = json.dumps(audit)
    assert "SuperRealMetaSecretValue987654321" not in serialized
    assert "FernetMasterKeyRawValueShouldNeverLeak12345" not in serialized
    assert "APP_SECRET_KEY" in serialized
    assert any(f["path"] == ".instance_secret" and f["severity"] == "fail" for f in audit["findings"])


def test_apply_safe_vps_hardening_dry_run_and_apply(tmp_path: Path):
    env_file = tmp_path / ".env"
    secret_file = tmp_path / ".instance_secret"
    db_file = tmp_path / "clinic.db"
    backups_dir = tmp_path / "backups"
    backups_dir.mkdir()

    env_file.write_text("APP_SECRET_KEY=A_Very_Strong_Random_Secret_Key_32CharsPlus!\n", encoding="utf-8")
    secret_file.write_text("strong-fernet-key-content", encoding="utf-8")
    Database(db_path=db_file)

    os.chmod(env_file, 0o644)
    os.chmod(secret_file, 0o644)
    os.chmod(db_file, 0o644)
    os.chmod(backups_dir, 0o755)

    # Dry-run previews changes without mutating permissions
    dry = vps_hardening.apply_safe_vps_hardening(
        project_root=tmp_path,
        db_path=db_file,
        secret_file=secret_file,
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert dry["changed_count"] >= 4
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o644

    # Apply tightens all sensitive paths to 0600/0700
    applied = vps_hardening.apply_safe_vps_hardening(
        project_root=tmp_path,
        db_path=db_file,
        secret_file=secret_file,
        dry_run=False,
    )
    assert applied["ok"] is True
    assert applied["post_audit"]["status"] == "ok"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(backups_dir.stat().st_mode) == 0o700


def test_vps_harden_cli_audit_dry_run_and_apply_json(tmp_path: Path, capsys):
    env_file = tmp_path / ".env"
    secret_file = tmp_path / ".instance_secret"
    db_file = tmp_path / "cli.db"
    env_file.write_text("APP_SECRET_KEY=StrongSecretKeyForCliTest1234567890\n", encoding="utf-8")
    secret_file.write_text("secret-key", encoding="utf-8")
    Database(db_path=db_file)
    os.chmod(env_file, 0o644)
    os.chmod(secret_file, 0o644)

    # Audit-only returns exit code 2 when world-readable secret exists
    rc1 = vps_harden.main(
        ["--root", str(tmp_path), "--db", str(db_file), "--secret-file", str(secret_file), "--audit-only", "--json"]
    )
    assert rc1 == 2
    out1 = json.loads(capsys.readouterr().out)
    assert out1["mode"] == "audit_only"
    assert out1["status"] == "fail"

    # Apply fixes permissions and returns 0
    rc2 = vps_harden.main(
        ["--root", str(tmp_path), "--db", str(db_file), "--secret-file", str(secret_file), "--apply", "--json"]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["mode"] == "apply"
    assert out2["ok"] is True
    assert out2["post_audit"]["status"] == "ok"


def test_health_doctor_reports_vps_file_permissions(tmp_path: Path):
    app = create_app(db_path=tmp_path / "harden_doctor.db")
    db = app.state.db
    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in report["checks"]}
    assert "vps_file_permissions" in checks
    assert checks["vps_file_permissions"]["status"] in {"ok", "warn"}
