"""Tests for v2.26.0 — Production Health Doctor, VPS Pre-Flight CLI & Mobile PWA Manifest."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import __version__
from app.database import Database
from app.health_doctor import run_production_doctor
from app.main import create_app


def test_v226_version_bump() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 26, 0)


def test_doctor_fresh_database_flags_missing_admin(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "fresh.db")
    report = run_production_doctor(db, probe_bridge=False)

    assert report["version"] == __version__
    assert report["status"] == "critical"
    assert 0 <= report["score"] <= 100
    checks_by_id = {c["id"]: c for c in report["checks"]}
    assert checks_by_id["db_integrity"]["status"] == "ok"
    assert checks_by_id["admin_account"]["status"] == "fail"
    assert checks_by_id["knowledge_base"]["status"] == "warn"


def test_doctor_qr_bridge_offline_and_online_states(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "qr.db")
    client = TestClient(app)
    r = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert r.status_code == 200

    db = app.state.db
    db.update_settings(
        {
            "whatsapp_provider": "qr_bridge",
            "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",
            "whatsapp_qr_bridge_secret": "SUPER_SECRET_BRIDGE_KEY_999",
            "llm_base_url": "https://api.example.com/v1",
            "llm_model": "gemini-3.5-flash-lite",
            "llm_api_key": "SUPER_SECRET_LLM_API_KEY_999",
            "llm_fallback_enabled": "true",
            "llm_fallback_base_url": "https://backup.example.com/v1",
            "llm_fallback_model": "llama-3.3-70b",
            "messenger_page_id": "123456789",
            "messenger_page_token": "SUPER_SECRET_PAGE_TOKEN_999",
            "meta_app_secret": "SUPER_SECRET_HMAC_999",
            "telegram_alerts_enabled": "true",
            "telegram_bot_token": "SUPER_SECRET_TG_BOT_999",
            "telegram_chat_id": "987654321",
        }
    )
    db.create_kb(title="Circumcision Fee", category="Pricing", keywords="fee,price", content="Cosmetic device fee info")

    # 1) Mock offline bridge -> fail with systemd fix hint
    with patch(
        "app.health_doctor._probe_wa_qr_bridge",
        return_value={"reachable": False, "http_status": 0, "data": {}, "error": "ConnectError"},
    ):
        offline_report = run_production_doctor(db, probe_bridge=True)
    wa_off = {c["id"]: c for c in offline_report["checks"]}["whatsapp_channel"]
    assert wa_off["status"] == "fail"
    assert "omni-wa-qr-bridge" in wa_off["fix_hint"]

    # 2) Mock connected bridge -> healthy score >= 85 and zero secret leakage
    with patch(
        "app.health_doctor._probe_wa_qr_bridge",
        return_value={
            "reachable": True,
            "http_status": 200,
            "data": {"status": "connected", "connected": True, "phone": "8801700000000"},
        },
    ):
        online_report = run_production_doctor(db, probe_bridge=True)

    wa_on = {c["id"]: c for c in online_report["checks"]}["whatsapp_channel"]
    assert wa_on["status"] == "ok"
    assert "8801700000000" in wa_on["detail"]
    assert online_report["score"] >= 85
    assert online_report["status"] == "healthy"

    # Secret redaction check: no configured secret may appear anywhere in serialized output
    serialized = json.dumps(online_report)
    for leaked in (
        "SUPER_SECRET_BRIDGE_KEY_999",
        "SUPER_SECRET_LLM_API_KEY_999",
        "SUPER_SECRET_PAGE_TOKEN_999",
        "SUPER_SECRET_HMAC_999",
        "SUPER_SECRET_TG_BOT_999",
    ):
        assert leaked not in serialized


def test_doctor_api_auth_ui_and_pwa_manifest(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "api.db")
    client = TestClient(app)

    # Unauthenticated request must be rejected
    unauth = client.get("/api/intelligence/doctor?probe_bridge=false")
    assert unauth.status_code == 401

    # Setup Admin & authenticate
    setup = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert setup.status_code == 200

    res = client.get("/api/intelligence/doctor?probe_bridge=false")
    assert res.status_code == 200
    payload = res.json()
    assert payload["version"] == __version__
    assert payload["summary"]["total"] == len(payload["checks"])
    assert any(c["id"] == "db_integrity" for c in payload["checks"])

    # Intelligence Hub HTML includes Production Health Doctor card
    hub = client.get("/intelligence")
    assert hub.status_code == 200
    assert 'id="doctor-checks-list"' in hub.text
    assert "loadHealthDoctor(" in hub.text

    # Mobile PWA Manifest is served & linked from index.html
    manifest_resp = client.get("/static/manifest.json")
    assert manifest_resp.status_code == 200
    manifest_data = manifest_resp.json()
    assert manifest_data["display"] == "standalone"
    assert manifest_data["start_url"] == "/"

    idx_html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert 'rel="manifest" href="/static/manifest.json"' in idx_html
    assert "viewport-fit=cover" in idx_html
