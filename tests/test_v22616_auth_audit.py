"""Tests for v2.26.16 — RBAC Staff-Account Security Auditor & Emergency Session-Revocation CLI."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

from app import __version__
from app.auth_audit import audit_rbac_and_sessions, revoke_user_sessions
from app.database import Database
from app.health_doctor import run_production_doctor
from app.security import hash_password
from scripts import vps_auth_audit


def test_v22616_version_bump():
    assert __version__.startswith("2.26.")


def test_auth_audit_healthy_admin_and_agent(tmp_path):
    db = Database(db_path=tmp_path / "healthy_rbac.db")
    now_iso = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
            VALUES (?, ?, 'admin', 'Owner', 1, 1, ?, ?)
            """,
            ("owner", hash_password("StrongPass!123"), now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
            VALUES (?, ?, 'agent', 'Agent One', 1, 1, ?, ?)
            """,
            ("agent1", hash_password("AgentPass!456"), now_iso, now_iso),
        )

    report = audit_rbac_and_sessions(db)
    assert report["status"] == "ok"
    assert report["metrics"]["active_admins"] == 1
    assert report["metrics"]["active_agents"] == 1
    assert report["metrics"]["weak_hash_count"] == 0
    assert report["metrics"]["dormant_active_count"] == 0
    assert report["issues"] == []


def test_auth_audit_detects_weak_hash_dormant_and_excess_admins_without_leaking_secret(tmp_path):
    db = Database(db_path=tmp_path / "risky_rbac.db")
    now = datetime.now(timezone.utc)
    old_iso = (now - timedelta(days=120)).isoformat()
    recent_iso = now.isoformat()
    secret_plaintext_marker = "PLAINTEXT_SUPER_SECRET_DO_NOT_LEAK"

    with db.connect() as conn:
        for idx in range(4):
            conn.execute(
                """
                INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
                VALUES (?, ?, 'admin', ?, 1, 1, ?, ?)
                """,
                (f"admin{idx}", hash_password(f"ValidPass!{idx}99"), f"Admin {idx}", recent_iso, recent_iso),
            )
        conn.execute(
            """
            INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
            VALUES (?, ?, 'agent', 'Legacy Staff', 1, 1, ?, ?)
            """,
            ("legacy_agent", secret_plaintext_marker, old_iso, old_iso),
        )

    report = audit_rbac_and_sessions(db, dormant_days=90, max_recommended_admins=3)
    assert report["status"] == "fail"
    assert report["metrics"]["active_admins"] == 4
    assert report["metrics"]["weak_hash_count"] == 1
    assert report["weak_hash_users"] == ["legacy_agent"]
    assert report["metrics"]["dormant_active_count"] == 1
    assert report["dormant_active_users"][0]["username"] == "legacy_agent"

    serialized = json.dumps(report)
    assert secret_plaintext_marker not in serialized


def test_emergency_revoke_single_and_all_sessions_plus_prune(tmp_path):
    db = Database(db_path=tmp_path / "revoke.db")
    now_iso = datetime.now(timezone.utc).isoformat()
    expired_epoch = int(time.time()) - 3600
    future_epoch = int(time.time()) + 3600

    with db.connect() as conn:
        for uname, role in [("owner", "admin"), ("staff1", "agent"), ("disabled1", "agent")]:
            is_active = 0 if uname == "disabled1" else 1
            conn.execute(
                """
                INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (uname, hash_password("StrongPass!123"), role, uname, is_active, now_iso, now_iso),
            )
        conn.execute(
            "INSERT INTO revoked_tokens (jti, expires_at, revoked_at) VALUES (?, ?, ?)",
            ("jti-expired-1", expired_epoch, now_iso),
        )
        conn.execute(
            "INSERT INTO revoked_tokens (jti, expires_at, revoked_at) VALUES (?, ?, ?)",
            ("jti-active-1", future_epoch, now_iso),
        )

    res_single = revoke_user_sessions(db, username="staff1", prune_expired=True)
    assert res_single["revoked_count"] == 1
    assert res_single["affected_users"] == ["staff1"]
    assert res_single["pruned_expired_tokens"] == 1

    res_all = revoke_user_sessions(db, revoke_all=True, prune_expired=True)
    assert res_all["revoked_count"] == 2
    assert set(res_all["affected_users"]) == {"owner", "staff1"}

    with db.connect() as conn:
        versions = {
            r["username"]: r["session_version"]
            for r in conn.execute("SELECT username, session_version FROM admin_users").fetchall()
        }
        remaining_jtis = [
            r["jti"] for r in conn.execute("SELECT jti FROM revoked_tokens").fetchall()
        ]
    assert versions["owner"] == 2
    assert versions["staff1"] == 3
    assert versions["disabled1"] == 1
    assert remaining_jtis == ["jti-active-1"]


def test_vps_auth_audit_cli_and_health_doctor_integration(tmp_path, capsys):
    db_file = tmp_path / "cli_rbac.db"
    db = Database(db_path=db_file)
    now_iso = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO admin_users (username, password_hash, role, display_name, is_active, session_version, created_at, last_login_at)
            VALUES (?, ?, 'admin', 'Owner', 1, 1, ?, ?)
            """,
            ("owner", hash_password("StrongPass!123"), now_iso, now_iso),
        )

    exit_code = vps_auth_audit.main(["--db", str(db_file), "--revoke-user", "owner", "--json"])
    assert exit_code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["audit"]["status"] == "ok"
    assert captured["action"]["revoked_count"] == 1

    doctor = run_production_doctor(db, probe_bridge=False)
    rbac_checks = [c for c in doctor["checks"] if c["id"] == "rbac_session_hygiene"]
    assert len(rbac_checks) == 1
    assert rbac_checks[0]["status"] == "ok"
