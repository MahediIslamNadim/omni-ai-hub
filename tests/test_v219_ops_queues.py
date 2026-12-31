"""Tests for v2.19.0 Live Human-Takeover SLA Queue & Patient Feedback Wall."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__, ops_queues, post_visit_care
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v219.db")
    fake_user = lambda: {"username": "staff1", "role": "admin"}
    app = FastAPI()
    app.include_router(create_intelligence_router(db, fake_user, fake_user))
    return app, db


def test_version_at_least_2_19_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 19, 0)


def test_sla_queue_prioritization_and_resume_audit(tmp_path):
    db = Database(tmp_path / "sla_v219.db")
    c_replied = db.upsert_contact("whatsapp", "8801711000219", "Replied Patient")
    c_waiting = db.upsert_contact("messenger", "fb-219-wait", "Waiting Patient")
    db.set_contact_ai_paused(c_replied["id"], True)
    db.set_contact_ai_paused(c_waiting["id"], True)

    db.record_message(
        contact_id=c_replied["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        content="জি, আমরা দেখছি।",
    )
    db.record_message(
        contact_id=c_waiting["id"],
        platform="messenger",
        direction="inbound",
        sender_type="customer",
        content="ড্রেসিংয়ের পর একটু ফুলে গেছে, কী করব?",
    )

    q = ops_queues.list_paused_sla_queue(db)
    assert q["count"] == 2
    assert q["waiting_for_human"] == 1
    # Customer waiting for reply must sort before staff-replied contact
    assert q["paused_contacts"][0]["contact_id"] == c_waiting["id"]
    assert q["paused_contacts"][0]["needs_human_reply"] is True
    assert q["paused_contacts"][1]["needs_human_reply"] is False

    resumed = ops_queues.resume_contact_ai(db, c_waiting["id"], actor="nadim")
    assert resumed["ai_paused"] is False
    assert ops_queues.list_paused_sla_queue(db)["count"] == 1
    logs = [l for l in db.list_webhook_logs(limit=10) if l["event_type"] == "sla_manual_resume"]
    assert len(logs) == 1


def test_patient_feedback_wall_fresh_and_filtered(tmp_path):
    db = Database(tmp_path / "fb_v219.db")
    # Fresh DB without post_visit_feedback table must not error
    empty = ops_queues.list_patient_feedback(db)
    assert empty["count"] == 0
    assert empty["summary"]["avg_rating"] == 0.0

    c1 = db.upsert_contact("whatsapp", "8801711111219", "Happy Guardian")
    c2 = db.upsert_contact("whatsapp", "8801722222219", "Concerned Guardian")
    post_visit_care.ensure_tables(db)
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO post_visit_feedback (contact_id, rating, sentiment, comment, created_at) VALUES (?, ?, ?, ?, ?)",
            (c1["id"], 5, "positive", "খুবই ভালো সার্ভিস ছিল।", "2026-12-30T10:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO post_visit_feedback (contact_id, rating, sentiment, comment, created_at) VALUES (?, ?, ?, ?, ?)",
            (c2["id"], 2, "negative", "অনেকক্ষণ অপেক্ষা করতে হয়েছে।", "2026-12-30T11:00:00+00:00"),
        )

    all_fb = ops_queues.list_patient_feedback(db)
    assert all_fb["count"] == 2
    assert all_fb["summary"]["avg_rating"] == 3.5
    assert all_fb["summary"]["positive_count"] == 1
    assert all_fb["summary"]["negative_count"] == 1

    low_fb = ops_queues.list_patient_feedback(db, max_rating=2)
    assert low_fb["count"] == 1
    assert low_fb["items"][0]["display_name"] == "Concerned Guardian"


def test_sla_and_feedback_api_endpoints_and_ui(tmp_path):
    app, db = _build_test_app(tmp_path)
    c = db.upsert_contact("whatsapp", "8801733333219", "Paused Caller")
    db.set_contact_ai_paused(c["id"], True)
    client = TestClient(app)

    r_sla = client.get("/api/intelligence/sla-queue")
    assert r_sla.status_code == 200
    assert r_sla.json()["count"] == 1

    r_res = client.post(f"/api/intelligence/sla-queue/{c['id']}/resume")
    assert r_res.status_code == 200
    assert r_res.json()["ai_paused"] is False

    assert client.post("/api/intelligence/sla-queue/99999/resume").status_code == 404

    r_fb = client.get("/api/intelligence/patient-feedback")
    assert r_fb.status_code == 200
    assert "summary" in r_fb.json()

    page = client.get("/intelligence")
    assert page.status_code == 200
    assert 'id="sla-queue-list"' in page.text
    assert 'id="feedback-list"' in page.text
    assert "resumeSlaContact(" in page.text
    assert "fonts.googleapis.com" not in page.text
