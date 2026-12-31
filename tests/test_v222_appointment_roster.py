"""Tests for v2.22.0 Live Clinic Appointment Roster & Pre-Visit Reminder Control Center."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import __version__, appointment_reminders, ops_queues
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path: Path):
    db = Database(tmp_path / "test_v222.db")
    state = {"role": "admin"}

    def require_auth():
        return {"username": "staff1", "role": state["role"]}

    def require_admin():
        if state["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return {"username": "admin", "role": "admin"}

    app = FastAPI()
    app.include_router(create_intelligence_router(db, require_auth, require_admin))
    return app, db, state


def test_version_at_least_2_22_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 22, 0)


def test_upcoming_appointments_roster_bucketing_and_reminders(tmp_path: Path):
    db = Database(tmp_path / "appt_roster.db")
    c1 = db.upsert_contact("whatsapp", "8801711111222", "Today Patient")
    c2 = db.upsert_contact("messenger", "555444333222", "Tomorrow Patient")

    # Anchor UTC time -> 2026-12-31 12:00 Asia/Dhaka (06:00 UTC)
    now_utc = datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc)
    l_today, _ = db.upsert_captured_lead(
        contact_id=c1["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Rahim Mia",
        phone="01711111222",
        address="Katkhal, Mithamain, Kishoreganj",
        product="Device Circumcision",
        notes="Visit date: 2026-12-31",
    )
    l_tomorrow, _ = db.upsert_captured_lead(
        contact_id=c2["id"],
        platform="messenger",
        lead_type="appointment",
        customer_name="Karim Uddin",
        phone="01822222333",
        address="Katkhal, Mithamain, Kishoreganj",
        product="Device Circumcision",
        notes="Visit date: 2027-01-01",
    )

    appointment_reminders.ensure_tables(db)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO appointment_reminder_log (lead_id, contact_id, visit_date, reminder_kind, status, error_detail, sent_at)
            VALUES (?, ?, '2026-12-31', 'same_day', 'sent', '', '2026-12-31T03:00:00+00:00')
            """,
            (l_today["id"], c1["id"]),
        )

    roster = ops_queues.list_upcoming_appointments(db, now_utc=now_utc)
    assert roster["summary"]["total_active"] == 2
    assert roster["summary"]["today_count"] == 1
    assert roster["summary"]["tomorrow_count"] == 1
    assert roster["summary"]["reminders_sent_count"] == 1
    # Today must be sorted before Tomorrow
    assert roster["appointments"][0]["lead_id"] == l_today["id"]
    assert roster["appointments"][0]["bucket"] == "today"
    assert roster["appointments"][0]["reminders_sent"] == ["same_day"]
    assert roster["appointments"][1]["lead_id"] == l_tomorrow["id"]
    assert roster["appointments"][1]["bucket"] == "tomorrow"


def test_appointment_endpoints_status_update_rbac_and_ui(tmp_path: Path, monkeypatch):
    app, db, state = _build_test_app(tmp_path)
    c = db.upsert_contact("whatsapp", "8801799999222", "Clinic Patient")
    lead, _ = db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Tariqul Islam",
        phone="01799999222",
        address="Katkhal, Mithamain, Kishoreganj",
        product="Device Circumcision",
        notes="Visit date: 2026-12-31",
    )

    async def fake_reminders(repo, realtime=None):
        return {"reminders_sent": 2, "roster_sent": True}

    monkeypatch.setattr(appointment_reminders, "process_appointment_reminders", fake_reminders)
    client = TestClient(app)

    # List roster
    r_list = client.get("/api/intelligence/appointments")
    assert r_list.status_code == 200
    assert r_list.json()["count"] == 1

    # Confirm then Complete via PATCH
    r_conf = client.patch(f"/api/intelligence/appointments/{lead['id']}/status", json={"status": "confirmed"})
    assert r_conf.status_code == 200
    assert r_conf.json()["status"] == "confirmed"

    # Invalid status -> 400; missing lead -> 404
    assert client.patch(f"/api/intelligence/appointments/{lead['id']}/status", json={"status": "bogus"}).status_code == 400
    assert client.patch("/api/intelligence/appointments/99999/status", json={"status": "completed"}).status_code == 404

    # Admin triggers manual pre-visit reminders run
    r_run = client.post("/api/intelligence/appointments/run-reminders")
    assert r_run.status_code == 200
    assert r_run.json()["reminders_sent"] == 2

    # Audit trail records both status update and manual reminder run
    aud = client.get("/api/intelligence/audit-trail").json()["events"]
    ev_types = {ev["event_type"] for ev in aud}
    assert "appointment_status_update" in ev_types
    assert "manual_reminder_run" in ev_types

    # Agent blocked from running reminders manually
    state["role"] = "agent"
    assert client.post("/api/intelligence/appointments/run-reminders").status_code == 403

    # UI renders new panel & strict CSP 'self'
    page = client.get("/intelligence")
    assert page.status_code == 200
    assert 'id="appt-roster-list"' in page.text
    assert "runAppointmentReminders()" in page.text
    assert "setAppointmentStatus(" in page.text
    assert "fonts.googleapis.com" not in page.text
