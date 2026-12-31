"""Tests for v2.17.0 Unified Automation Health & Ops Telemetry."""

from __future__ import annotations

import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__, automation_status, knowledge_gaps
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v217.db")
    state = {"authed": True}

    def require_auth():
        if not state["authed"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Not authenticated")
        return {"username": "admin", "role": "admin"}

    app = FastAPI()
    app.include_router(create_intelligence_router(db, require_auth, require_auth))
    return app, db, state


def test_version_at_least_2_17_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 17, 0)


def test_collect_automation_health_on_fresh_db(tmp_path):
    db = Database(tmp_path / "fresh_v217.db")
    health = automation_status.collect_automation_health(db)
    assert health["overall_status"] == "healthy"
    assert health["ai_master_enabled"] is True
    assert health["summary"]["total_engines"] == 9
    assert health["summary"]["attention_count"] == 0
    assert len(health["engines"]) == 9


def test_collect_automation_health_attention_and_paused_states(tmp_path):
    db = Database(tmp_path / "attn_v217.db")
    c = db.upsert_contact("whatsapp", "8801711000217", "Attention Patient")
    db.set_contact_ai_paused(c["id"], True)
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="ড্রেসিং করতে কত টাকা লাগে?",
    )
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="দুঃখিত, এই তথ্যটি আমার জানা নেই।",
    )
    asyncio.run(knowledge_gaps.scan_and_alert_knowledge_gaps(db))

    health = automation_status.collect_automation_health(db)
    assert health["overall_status"] == "attention"
    assert health["summary"]["attention_count"] >= 2
    by_id = {e["id"]: e for e in health["engines"]}
    assert by_id["knowledge_gaps"]["status"] == "attention"
    assert by_id["sla_monitor"]["status"] == "attention"

    # Global AI off switches overall_status to paused
    db.update_settings({"ai_master_enabled": "false"})
    paused_health = automation_status.collect_automation_health(db)
    assert paused_health["overall_status"] == "paused"
    assert paused_health["ai_master_enabled"] is False


def test_automation_health_endpoint_auth_and_ui_grid(tmp_path):
    app, _db, state = _build_test_app(tmp_path)
    client = TestClient(app)

    r = client.get("/api/intelligence/automations/health")
    assert r.status_code == 200
    data = r.json()
    assert data["summary"]["total_engines"] == 9
    assert data["overall_status"] == "healthy"

    page = client.get("/intelligence")
    assert page.status_code == 200
    assert "Autonomous Engines Health" in page.text
    assert "/api/intelligence/automations/health" in page.text
    assert 'id="auto-health-grid"' in page.text

    state["authed"] = False
    assert client.get("/api/intelligence/automations/health").status_code == 401
