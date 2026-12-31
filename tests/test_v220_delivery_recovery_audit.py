"""Tests for v2.20.0 Failed-Outbound Delivery Recovery Inspector & Ops Audit Trail."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import __version__, automation_status, ops_queues, retry_queue
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v220.db")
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


def test_version_at_least_2_20_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 20, 0)


def test_failed_outbound_inspector_and_retry_health_alignment(tmp_path):
    db = Database(tmp_path / "retry_v220.db")
    c = db.upsert_contact("whatsapp", "8801744444220", "Retry Patient")
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="আসসালামু আলাইকুম, আপনার সিরিয়াল কনফার্ম হয়েছে।",
        status="failed",
        error_detail="HTTP 503 temporary upstream error",
    )

    rq = ops_queues.list_failed_outbound_deliveries(db)
    assert rq["count"] == 1
    assert rq["summary"]["retrying_count"] == 1
    assert rq["items"][0]["display_name"] == "Retry Patient"
    assert "503" in rq["items"][0]["error_detail"]

    # Health collector must reflect the failed outbound message and aligned setting key
    health = automation_status.collect_automation_health(db)
    by_id = {e["id"]: e for e in health["engines"]}
    assert by_id["retry_queue"]["setting_key"] == "auto_retry_enabled"
    assert by_id["retry_queue"]["status"] == "attention"
    assert "1 queued" in by_id["retry_queue"]["metric_label"]


def test_retry_run_endpoint_rbac_and_audit_trail(tmp_path, monkeypatch):
    app, db, state = _build_test_app(tmp_path)

    async def fake_process(repo, realtime=None):
        return {"checked": 2, "recovered": 1, "deferred": 1, "skipped": 0, "exhausted": 0}

    monkeypatch.setattr(retry_queue, "process_failed_outbound_retries", fake_process)
    client = TestClient(app)

    # Trigger manual recovery as admin
    r = client.post("/api/intelligence/retry-queue/run")
    assert r.status_code == 200
    assert r.json()["recovered"] == 1

    # Audit trail must capture the manual recovery event
    aud = client.get("/api/intelligence/audit-trail")
    assert aud.status_code == 200
    events = aud.json()["events"]
    assert any(ev["event_type"] == "manual_retry_run" for ev in events)

    # Agent (non-admin) blocked from triggering retry run
    state["role"] = "agent"
    assert client.post("/api/intelligence/retry-queue/run").status_code == 403

    # UI renders new panels with strict CSP 'self'
    page = client.get("/intelligence")
    assert page.status_code == 200
    assert 'id="retry-queue-list"' in page.text
    assert 'id="audit-trail-list"' in page.text
    assert "runRetryQueue()" in page.text
    assert "fonts.googleapis.com" not in page.text
