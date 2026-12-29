"""Automated tests for Step 9: Staff Accounts (RBAC: Admin vs Agent) & Daily SQLite Auto-Backup."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app


def test_staff_rbac_admin_vs_agent(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "rbac.db")
    admin_client = TestClient(app)
    agent_client = TestClient(app)

    # First-run setup creates Admin
    setup_res = admin_client.post("/api/auth/setup", json={"username": "owner", "password": "OwnerPassword123!"})
    assert setup_res.status_code == 200
    assert setup_res.json()["role"] == "admin"

    st = admin_client.get("/api/auth/status").json()
    assert st["authenticated"] is True
    assert st["role"] == "admin"

    # Admin creates an Agent staff account
    create_res = admin_client.post(
        "/api/users",
        json={
            "username": "staff_karim",
            "password": "AgentPassword123!",
            "role": "agent",
            "display_name": "Karim Support",
        },
    )
    assert create_res.status_code == 201
    agent_user = create_res.json()
    assert agent_user["role"] == "agent"
    assert agent_user["is_active"] is True
    assert "password_hash" not in agent_user

    # Duplicate username -> 409; invalid role -> 400
    assert (
        admin_client.post(
            "/api/users",
            json={"username": "staff_karim", "password": "AnotherPassword123!", "role": "agent"},
        ).status_code
        == 409
    )
    assert (
        admin_client.post(
            "/api/users",
            json={"username": "badrole", "password": "AnotherPassword123!", "role": "superadmin"},
        ).status_code
        == 400
    )

    # Admin cannot self-disable, self-demote, or self-delete
    users = admin_client.get("/api/users").json()
    owner_id = next(u["id"] for u in users if u["username"] == "owner")
    assert admin_client.patch(f"/api/users/{owner_id}", json={"is_active": False}).status_code == 400
    assert admin_client.patch(f"/api/users/{owner_id}", json={"role": "agent"}).status_code == 400
    assert admin_client.delete(f"/api/users/{owner_id}").status_code == 400

    # Seed a KB entry and a Lead as Admin
    assert (
        admin_client.post(
            "/api/kb",
            json={"title": "Warranty", "category": "Policy", "keywords": "warranty", "content": "7 days replacement."},
        ).status_code
        == 201
    )

    # Agent logs in
    login_res = agent_client.post("/api/auth/login", json={"username": "staff_karim", "password": "AgentPassword123!"})
    assert login_res.status_code == 200
    assert login_res.json()["role"] == "agent"

    # Agent CAN access operational routes (stats, schedule, read-only KB, contacts, leads, CSV export, WebSocket)
    assert agent_client.get("/api/stats").status_code == 200
    assert agent_client.get("/api/schedule/status").status_code == 200
    assert len(agent_client.get("/api/kb").json()) == 1
    assert agent_client.get("/api/contacts").status_code == 200

    lead_res = agent_client.post(
        "/api/leads",
        json={"lead_type": "order", "customer_name": "Rafiq", "phone": "01711223344", "product": "Charger"},
    )
    assert lead_res.status_code == 201
    lead_id = lead_res.json()["id"]
    assert agent_client.patch(f"/api/leads/{lead_id}", json={"status": "confirmed"}).status_code == 200
    assert agent_client.get("/api/leads/export.csv").status_code == 200

    with agent_client.websocket_connect("/ws/inbox") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        assert hello["data"]["role"] == "agent"

    # Agent is BLOCKED (403) from Admin-only endpoints
    assert agent_client.get("/api/settings").status_code == 403
    assert agent_client.put("/api/settings", json={"business_name": "Hacked"}).status_code == 403
    assert agent_client.post("/api/kb", json={"title": "X", "content": "Y"}).status_code == 403
    assert agent_client.delete(f"/api/leads/{lead_id}").status_code == 403
    assert agent_client.get("/api/comment-rules").status_code == 403
    assert agent_client.get("/api/logs").status_code == 403
    assert agent_client.get("/api/users").status_code == 403
    assert agent_client.get("/api/backups").status_code == 403
    assert agent_client.post("/api/backups/create").status_code == 403

    # Admin disables Agent -> existing session cookie is immediately invalidated
    disable_res = admin_client.patch(f"/api/users/{agent_user['id']}", json={"is_active": False})
    assert disable_res.status_code == 200
    assert disable_res.json()["is_active"] is False
    assert agent_client.get("/api/stats").status_code == 401
    assert (
        agent_client.post("/api/auth/login", json={"username": "staff_karim", "password": "AgentPassword123!"}).status_code
        == 403
    )

    # Admin deletes Agent cleanly
    assert admin_client.delete(f"/api/users/{agent_user['id']}").status_code == 200
    assert len(admin_client.get("/api/users").json()) == 1


def test_rbac_schema_migration_legacy_db(tmp_path: Path) -> None:
    import sqlite3

    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE admin_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_login_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO admin_users (username, password_hash, created_at) VALUES (?, ?, ?)",
        ("legacy_owner", "scrypt$abc$def", "2026-01-01T00:00:00Z"),
    )
    conn.commit()
    conn.close()

    repo = Database(db_path=db_file)
    migrated = repo.get_admin_by_username("legacy_owner")
    assert migrated is not None
    assert migrated["role"] == "admin"
    assert migrated["is_active"] == 1
    assert migrated["display_name"] == ""


def test_sqlite_backup_and_download_api(tmp_path: Path) -> None:
    import gzip
    import sqlite3
    import subprocess
    import sys

    db_file = tmp_path / "backup_test.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)

    assert client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"}).status_code == 200
    assert client.put("/api/settings", json={"backup_retention_count": "2"}).status_code == 200

    # Create first compressed backup via API
    b1 = client.post("/api/backups/create", json={"label": "manual", "compress": True})
    assert b1.status_code == 201
    fname1 = b1.json()["filename"]
    assert fname1.endswith(".db.gz")
    assert b1.json()["size_bytes"] > 0

    # List backups
    listing = client.get("/api/backups")
    assert listing.status_code == 200
    assert listing.json()["retention_count"] == 2
    assert any(b["filename"] == fname1 for b in listing.json()["backups"])

    # Download backup and verify valid SQLite data inside gzip
    dl = client.get(f"/api/backups/{fname1}/download")
    assert dl.status_code == 200
    raw_sqlite = gzip.decompress(dl.content)
    assert raw_sqlite.startswith(b"SQLite format 3\x00")
    restored_path = tmp_path / "restored.db"
    restored_path.write_bytes(raw_sqlite)
    conn = sqlite3.connect(str(restored_path))
    row = conn.execute("SELECT username, role FROM admin_users WHERE username = 'nadim'").fetchone()
    conn.close()
    assert row == ("nadim", "admin")

    # Path traversal / invalid filenames are rejected
    assert client.get("/api/backups/..%2Fbackup_test.db/download").status_code == 404
    assert client.delete("/api/backups/not_a_backup.txt").status_code == 404

    # Retention pruning (keep max 2)
    b2 = client.post("/api/backups/create", json={"label": "snap2", "compress": True})
    b3 = client.post("/api/backups/create", json={"label": "snap3", "compress": True})
    assert b2.status_code == 201
    assert b3.status_code == 201
    backups_after = client.get("/api/backups").json()["backups"]
    assert len(backups_after) == 2

    # Delete one backup via API
    target_del = backups_after[0]["filename"]
    assert client.delete(f"/api/backups/{target_del}").status_code == 200
    assert len(client.get("/api/backups").json()["backups"]) == 1

    # Verify standalone Ubuntu VPS CLI backup script
    cli_backup_dir = tmp_path / "cli_backups"
    proc = subprocess.run(
        [
            sys.executable,
            "deploy/backup_db.py",
            "--db",
            str(db_file),
            "--backup-dir",
            str(cli_backup_dir),
            "--label",
            "daily",
            "--keep",
            "5",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "[OK] Created backup" in proc.stdout
    cli_files = list(cli_backup_dir.glob("omni_ai_hub_*_daily.db.gz"))
    assert len(cli_files) == 1
