"""Tests for v2.18.0 Live Automation Engine Toggle Controls & Audit Logging."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import __version__, automation_status
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v218.db")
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


def test_version_at_least_2_18_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 18, 0)


def test_toggle_engines_updates_health_and_writes_audit_log(tmp_path):
    db = Database(tmp_path / "toggle_v218.db")

    res = automation_status.set_automation_engine_enabled(db, "followup_engine", False, actor="nadim")
    assert res["engine_id"] == "followup_engine"
    assert res["setting_key"] == "followup_enabled"
    assert res["enabled"] is False
    by_id = {e["id"]: e for e in res["health"]["engines"]}
    assert by_id["followup_engine"]["status"] == "paused"
    assert by_id["followup_engine"]["setting_enabled"] is False
    assert by_id["followup_engine"]["toggleable"] is True
    assert by_id["adaptive_memory"]["toggleable"] is False

    # Re-enable and verify
    res2 = automation_status.set_automation_engine_enabled(db, "followup_engine", True, actor="nadim")
    by_id2 = {e["id"]: e for e in res2["health"]["engines"]}
    assert by_id2["followup_engine"]["status"] == "healthy"
    assert by_id2["followup_engine"]["setting_enabled"] is True

    # Audit log recorded
    logs = db.list_webhook_logs(limit=10)
    toggle_logs = [l for l in logs if l["event_type"] == "automation_toggle"]
    assert len(toggle_logs) == 2
    assert "followup_engine" in toggle_logs[0]["summary"]


def test_toggle_rejects_non_toggleable_and_unknown_engines(tmp_path):
    db = Database(tmp_path / "bad_toggle_v218.db")
    with pytest.raises(ValueError):
        automation_status.set_automation_engine_enabled(db, "adaptive_memory", False)
    with pytest.raises(ValueError):
        automation_status.set_automation_engine_enabled(db, "does_not_exist", True)


def test_toggle_endpoint_rbac_master_ai_and_ui_controls(tmp_path):
    app, _db, state = _build_test_app(tmp_path)
    client = TestClient(app)

    # Admin pauses master AI
    r = client.patch("/api/intelligence/automations/ai_master/toggle", json={"enabled": False})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["health"]["ai_master_enabled"] is False
    assert body["health"]["overall_status"] == "paused"

    # Admin resumes master AI
    r2 = client.patch("/api/intelligence/automations/ai_master/toggle", json={"enabled": True})
    assert r2.status_code == 200
    assert r2.json()["health"]["ai_master_enabled"] is True

    # Non-toggleable returns 400
    r3 = client.patch("/api/intelligence/automations/broadcast_engine/toggle", json={"enabled": False})
    assert r3.status_code == 400

    # Agent (non-admin) receives 403
    state["role"] = "agent"
    r4 = client.patch("/api/intelligence/automations/sla_monitor/toggle", json={"enabled": False})
    assert r4.status_code == 403

    # UI renders toggle controls with strict CSP 'self'
    page = client.get("/intelligence")
    assert page.status_code == 200
    assert "toggleEngine(" in page.text
    assert 'id="master-ai-toggle-btn"' in page.text
    assert "/api/intelligence/automations/" in page.text
    assert "fonts.googleapis.com" not in page.text
