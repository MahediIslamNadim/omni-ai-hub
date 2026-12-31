"""Comprehensive tests for v2.25.0 — AI System Prompt Version History, Diff & Rollback."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, prompt_versions
from app.database import Database
from app.main import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, Database]:
    db_path = tmp_path / "omni_v225.db"
    app = create_app(db_path=db_path)
    client = TestClient(app)
    db: Database = app.state.db
    r = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert r.status_code in (200, 201), r.text
    return client, db


def test_v225_version_bump() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 25, 0)


def test_auto_snapshot_baseline_dedup_diff_and_rollback(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)

    # Seed initial prompt directly before first UI edit
    db.update_settings(
        {
            "system_prompt": "Line 1: Katkhal Clinic\nLine 2: Fee 5000 BDT",
            "ai_fallback_message": "Please wait for our representative.",
        }
    )

    # Edit system_prompt via PUT /api/settings -> should save baseline + new version
    r_upd = client.put(
        "/api/settings",
        json={
            "system_prompt": "Line 1: Katkhal Clinic\nLine 2: Fee 5500 BDT\nLine 3: Open Sat-Thu",
        },
    )
    assert r_upd.status_code == 200, r_upd.text

    # Saving an unrelated setting should NOT create a duplicate prompt version
    r_other = client.put("/api/settings", json={"business_name": "Katkhal Center"})
    assert r_other.status_code == 200

    # Re-saving identical system_prompt should deduplicate
    r_same = client.put(
        "/api/settings",
        json={
            "system_prompt": "Line 1: Katkhal Clinic\nLine 2: Fee 5500 BDT\nLine 3: Open Sat-Thu",
        },
    )
    assert r_same.status_code == 200

    r_list = client.get("/api/intelligence/prompt-versions")
    assert r_list.status_code == 200, r_list.text
    data = r_list.json()
    assert data["total_versions"] == 2
    versions = data["versions"]
    assert versions[0]["is_active"] is True
    assert versions[0]["source"] == "settings_save"
    assert versions[1]["source"] == "baseline"
    assert versions[1]["is_active"] is False

    baseline_id = versions[1]["id"]

    # Diff baseline vs active prompt
    r_diff = client.get(f"/api/intelligence/prompt-versions/{baseline_id}/diff")
    assert r_diff.status_code == 200, r_diff.text
    diff_data = r_diff.json()
    assert diff_data["identical"] is False
    assert diff_data["added_lines"] >= 1
    assert diff_data["removed_lines"] >= 1
    assert "Fee 5000 BDT" in diff_data["unified_diff"]

    # 1-Click Rollback to baseline
    r_rb = client.post(f"/api/intelligence/prompt-versions/{baseline_id}/rollback")
    assert r_rb.status_code == 200, r_rb.text
    rb = r_rb.json()
    assert rb["ok"] is True
    assert rb["restored_from_id"] == baseline_id

    fresh = db.get_all_settings(masked=False)
    assert fresh["system_prompt"] == "Line 1: Katkhal Clinic\nLine 2: Fee 5000 BDT"

    # Audit log must record prompt_rollback
    logs = db.list_webhook_logs(limit=20)
    assert any(l["event_type"] == "prompt_rollback" for l in logs)


def test_manual_checkpoint_delete_and_agent_rbac(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    db.update_settings({"system_prompt": "Welcome to Katkhal Clinic"})

    # Admin creates manual checkpoint
    r_snap = client.post(
        "/api/intelligence/prompt-versions",
        json={"label": "Before Eid Offer"},
    )
    assert r_snap.status_code == 200, r_snap.text
    snap_id = r_snap.json()["version"]["id"]
    assert r_snap.json()["version"]["label"] == "Before Eid Offer"

    # Create an Agent user and switch session to Agent
    r_u = client.post(
        "/api/users",
        json={
            "username": "agent1",
            "password": "AgentPassword123!",
            "role": "agent",
            "display_name": "Support Agent",
        },
    )
    assert r_u.status_code in (200, 201), r_u.text
    client.post("/api/auth/logout")
    r_login = client.post(
        "/api/auth/login",
        json={"username": "agent1", "password": "AgentPassword123!"},
    )
    assert r_login.status_code == 200

    # Agent can view list & diff
    assert client.get("/api/intelligence/prompt-versions").status_code == 200
    assert client.get(f"/api/intelligence/prompt-versions/{snap_id}/diff").status_code == 200

    # Agent is forbidden from creating, rolling back, or deleting snapshots
    assert client.post("/api/intelligence/prompt-versions", json={"label": "Nope"}).status_code == 403
    assert client.post(f"/api/intelligence/prompt-versions/{snap_id}/rollback").status_code == 403
    assert client.delete(f"/api/intelligence/prompt-versions/{snap_id}").status_code == 403

    # Log back in as Admin and delete snapshot
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"username": "admin", "password": "StrongPassword123!"})
    r_del = client.delete(f"/api/intelligence/prompt-versions/{snap_id}")
    assert r_del.status_code == 200
    assert r_del.json()["deleted_id"] == snap_id


def test_retention_pruning_and_intelligence_ui_card(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)

    # Save 8 distinct snapshots with max_versions=5 -> only latest 5 remain
    for i in range(8):
        prompt_versions.capture_prompt_version(
            db,
            system_prompt=f"Prompt revision #{i}",
            label=f"Rev {i}",
            source="manual",
            actor="admin",
            deduplicate=False,
            max_versions=5,
        )

    listing = prompt_versions.list_prompt_versions(db, limit=20)
    assert listing["total_versions"] == 5
    assert listing["versions"][0]["label"] == "Rev 7"

    # Verify /intelligence HTML renders the new Prompt Version History card
    r_ui = client.get("/intelligence")
    assert r_ui.status_code == 200
    assert "v2.25" in r_ui.text
    assert "AI Prompt Version History &amp; 1-Click Rollback" in r_ui.text
    assert 'id="prompt-ver-list"' in r_ui.text
    assert "savePromptSnapshot()" in r_ui.text
