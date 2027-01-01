"""Tests for v2.26.35 — Live Inbox Auto-Resume Countdown & Bulk Resume All Paused AI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, processor
from app.main import create_app


def _make_admin_client(tmp_path: Path, name: str = "inbox_resume.db") -> tuple[TestClient, object]:
    app = create_app(db_path=tmp_path / name)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"})
    assert resp.status_code == 200
    return client, app.state.db


def test_v22635_version_and_compute_auto_resume_status():
    assert __version__.startswith("2.26.")
    now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    settings = {"auto_resume_enabled": "true", "auto_resume_minutes": "30"}

    # Active countdown: 10 minutes elapsed -> 20 minutes remaining
    c_counting = {
        "ai_paused": 1,
        "last_message_at": (now - timedelta(minutes=10)).isoformat(),
    }
    st_counting = processor.compute_auto_resume_status(c_counting, settings, now=now)
    assert st_counting["paused"] is True
    assert st_counting["enabled"] is True
    assert st_counting["configured_minutes"] == 30
    assert st_counting["remaining_minutes"] == 20
    assert st_counting["ready_to_resume"] is False
    assert st_counting["resume_at"] is not None

    # Ready to auto-resume: 35 minutes elapsed -> 0 remaining, ready_to_resume=True
    c_ready = {
        "ai_paused": 1,
        "last_message_at": (now - timedelta(minutes=35)).isoformat(),
    }
    st_ready = processor.compute_auto_resume_status(c_ready, settings, now=now)
    assert st_ready["remaining_minutes"] == 0
    assert st_ready["ready_to_resume"] is True

    # Auto-resume disabled -> remaining_minutes is None
    st_disabled = processor.compute_auto_resume_status(
        c_counting, {"auto_resume_enabled": "false", "auto_resume_minutes": "30"}, now=now
    )
    assert st_disabled["paused"] is True
    assert st_disabled["enabled"] is False
    assert st_disabled["remaining_minutes"] is None
    assert st_disabled["ready_to_resume"] is False

    # Not paused contact
    st_active = processor.compute_auto_resume_status({"ai_paused": 0}, settings, now=now)
    assert st_active["paused"] is False
    assert st_active["remaining_minutes"] is None


def test_contacts_api_auto_resume_status_and_bulk_resume(tmp_path: Path):
    client, db = _make_admin_client(tmp_path, "bulk_resume.db")
    db.update_settings({"auto_resume_enabled": "true", "auto_resume_minutes": "30"})

    wa1 = db.upsert_contact("whatsapp", "8801711000101", "Rahim")
    wa2 = db.upsert_contact("whatsapp", "8801711000102", "Karim")
    fb1 = db.upsert_contact("messenger", "psid_99001", "Sadia")

    db.set_contact_ai_paused(wa1["id"], True)
    db.set_contact_ai_paused(fb1["id"], True)

    # 1. GET /api/contacts returns auto_resume_status for every contact
    r_list = client.get("/api/contacts")
    assert r_list.status_code == 200
    by_id = {c["id"]: c for c in r_list.json()}
    assert by_id[wa1["id"]]["auto_resume_status"]["paused"] is True
    assert by_id[wa1["id"]]["auto_resume_status"]["enabled"] is True
    assert by_id[wa1["id"]]["auto_resume_status"]["configured_minutes"] == 30
    assert isinstance(by_id[wa1["id"]]["auto_resume_status"]["remaining_minutes"], int)
    assert by_id[wa2["id"]]["auto_resume_status"]["paused"] is False

    # 2. GET /api/contacts/{id}/messages also includes auto_resume_status
    r_msg = client.get(f"/api/contacts/{wa1['id']}/messages")
    assert r_msg.status_code == 200
    assert r_msg.json()["contact"]["auto_resume_status"]["paused"] is True
    assert r_msg.json()["contact"]["auto_resume_status"]["configured_minutes"] == 30

    # 3. Platform-scoped bulk resume: WhatsApp only
    r_wa = client.post("/api/contacts/resume-all-paused?platform=whatsapp")
    assert r_wa.status_code == 200
    assert r_wa.json() == {"ok": True, "resumed": 1, "platform": "whatsapp"}
    assert db.get_contact(wa1["id"])["ai_paused"] == 0
    assert db.get_contact(fb1["id"])["ai_paused"] == 1

    # 4. Global bulk resume catches remaining Messenger paused contact
    r_all = client.post("/api/contacts/resume-all-paused")
    assert r_all.status_code == 200
    assert r_all.json() == {"ok": True, "resumed": 1, "platform": "all"}
    assert db.get_contact(fb1["id"])["ai_paused"] == 0

    # 5. Re-running when none paused is safe and returns 0
    r_zero = client.post("/api/contacts/resume-all-paused")
    assert r_zero.status_code == 200
    assert r_zero.json()["resumed"] == 0


def test_inbox_auto_resume_ui_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    appjs = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "initInboxAutoResumeControls()" in pjs
    assert "inbox-resume-all-btn" in pjs
    assert "/api/contacts/resume-all-paused" in pjs
    assert "সব পজড AI চালু করুন ({n})" in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    assert "Human · Auto Ready" in appjs
    assert "Human · Auto ${ar.remaining_minutes}m" in appjs
    assert "Auto-resumes in ${arThread.remaining_minutes}m" in appjs

    app = create_app(db_path=tmp_path / "inbox_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "▶ Resume All Paused ({n})" in resp.text
    assert "▶ সব পজড AI চালু করুন ({n})" in resp.text
