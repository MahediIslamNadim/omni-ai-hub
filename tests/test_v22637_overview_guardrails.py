"""Tests for v2.26.37 — Overview Live AI Guardrails & 1-Click Quick Controls."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, automation_status
from app.database import Database
from app.main import create_app


def _make_admin_client(tmp_path: Path, name: str = "guardrails.db") -> tuple[TestClient, Database]:
    app = create_app(db_path=tmp_path / name)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"})
    assert resp.status_code == 200
    return client, app.state.db


def test_v22637_version_and_collect_guardrails_status(tmp_path: Path):
    assert __version__.startswith("2.26.")
    db = Database(tmp_path / "gr_unit.db")
    db.update_settings(
        {
            "welcome_message_enabled": "true",
            "welcome_message_text": "আসসালামু আলাইকুম! আমাদের ক্লিনিকে স্বাগতম।",
            "auto_resume_enabled": "true",
            "auto_resume_minutes": "30",
            "price_call_redirect_enabled": "true",
            "price_call_redirect_phone": "01743-945926",
            "reply_language": "bn",
        }
    )
    c1 = db.upsert_contact("whatsapp", "8801711000901", "Hasan")
    db.set_contact_ai_paused(c1["id"], True)

    st = automation_status.collect_guardrails_status(db)
    assert st["paused_contacts_count"] == 1
    assert st["welcome_message"]["enabled"] is True
    assert st["welcome_message"]["configured"] is True
    assert "স্বাগতম" in st["welcome_message"]["preview"]
    assert st["auto_resume"] == {"enabled": True, "minutes": 30}
    assert st["price_call_redirect"] == {"enabled": True, "phone": "01743-945926"}
    assert st["reply_language"] == {"mode": "bn", "label": "বাংলা (bn)"}

    # Also embedded in collect_automation_health()
    health = automation_status.collect_automation_health(db)
    assert "guardrails" in health
    assert health["guardrails"]["paused_contacts_count"] == 1


def test_guardrails_api_status_toggle_validation_and_rbac(tmp_path: Path):
    client, db = _make_admin_client(tmp_path, "gr_api.db")

    # 1. GET /api/guardrails/status
    r0 = client.get("/api/guardrails/status")
    assert r0.status_code == 200
    body0 = r0.json()
    assert "welcome_message" in body0
    assert "auto_resume" in body0
    assert "price_call_redirect" in body0
    assert "reply_language" in body0

    # 2. Toggle welcome_message_enabled ON
    r1 = client.post("/api/guardrails/toggle", json={"key": "welcome_message_enabled", "value": True})
    assert r1.status_code == 200
    assert r1.json()["ok"] is True
    assert r1.json()["guardrails"]["welcome_message"]["enabled"] is True

    # 3. Set auto_resume_minutes to 45 (also enables auto_resume)
    r2 = client.post("/api/guardrails/toggle", json={"key": "auto_resume_minutes", "value": 45})
    assert r2.status_code == 200
    assert r2.json()["guardrails"]["auto_resume"] == {"enabled": True, "minutes": 45}

    # 4. Toggle auto_resume_enabled OFF
    r3 = client.post("/api/guardrails/toggle", json={"key": "auto_resume_enabled", "value": False})
    assert r3.status_code == 200
    assert r3.json()["guardrails"]["auto_resume"]["enabled"] is False

    # 5. Toggle price_call_redirect_enabled ON
    r4 = client.post("/api/guardrails/toggle", json={"key": "price_call_redirect_enabled", "value": "true"})
    assert r4.status_code == 200
    assert r4.json()["guardrails"]["price_call_redirect"]["enabled"] is True

    # 6. Switch reply_language to en, then auto
    r5 = client.post("/api/guardrails/toggle", json={"key": "reply_language", "value": "en"})
    assert r5.status_code == 200
    assert r5.json()["guardrails"]["reply_language"]["mode"] == "en"

    r6 = client.post("/api/guardrails/toggle", json={"key": "reply_language", "value": "auto"})
    assert r6.status_code == 200
    assert r6.json()["guardrails"]["reply_language"]["mode"] == "auto"

    # 7. Validation errors -> 400
    assert client.post("/api/guardrails/toggle", json={"key": "unknown_key", "value": True}).status_code == 400
    assert client.post("/api/guardrails/toggle", json={"key": "auto_resume_minutes", "value": 2}).status_code == 400
    assert client.post("/api/guardrails/toggle", json={"key": "reply_language", "value": "fr"}).status_code == 400

    # 8. RBAC: Agent user can GET status (200) but cannot POST toggle (403)
    create_agent = client.post(
        "/api/users",
        json={"username": "agent1", "password": "AgentPassword123!", "role": "agent"},
    )
    assert create_agent.status_code == 201
    agent_client = TestClient(client.app)
    login_agent = agent_client.post(
        "/api/auth/login",
        json={"username": "agent1", "password": "AgentPassword123!"},
    )
    assert login_agent.status_code == 200
    assert agent_client.get("/api/guardrails/status").status_code == 200
    assert (
        agent_client.post("/api/guardrails/toggle", json={"key": "welcome_message_enabled", "value": False}).status_code
        == 403
    )


def test_overview_guardrails_ui_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initOverviewGuardrailsCard()" in pjs
    assert "overview-guardrails-card" in pjs
    assert "/api/guardrails/status" in pjs
    assert "/api/guardrails/toggle" in pjs
    assert "AI গার্ডরেইল ও কুইক কন্ট্রোল" in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs
