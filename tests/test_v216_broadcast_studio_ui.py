"""Tests for v2.16.0 Targeted Broadcast Studio Web UI in /intelligence."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__, meta_client
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v216.db")
    fake_admin = lambda: {"username": "admin", "role": "admin"}
    app = FastAPI()
    app.include_router(create_intelligence_router(db, fake_admin, fake_admin))
    return app, db


def test_version_at_least_2_16_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 16, 0)


def test_intelligence_page_contains_broadcast_studio_and_csp_self(tmp_path):
    app, _db = _build_test_app(tmp_path)
    client = TestClient(app)

    res = client.get("/intelligence")
    assert res.status_code == 200
    html = res.text

    assert "OmniAI Hub v2.0" in html
    assert "v2.16" in html
    assert "Targeted Broadcast Studio" in html
    assert 'id="bc-title"' in html
    assert 'id="bc-segment"' in html
    assert 'id="bc-msg"' in html
    assert 'id="bc-preview-box"' in html
    assert 'id="bc-history"' in html
    assert "previewBroadcast()" in html
    assert "sendBroadcast()" in html
    assert "/api/intelligence/broadcasts/preview" in html
    assert "/api/intelligence/broadcasts" in html
    assert "omni_ui_theme" in html
    # Strict CSP 'self': zero external CDN links
    assert "fonts.googleapis.com" not in html
    assert "cdn.jsdelivr.net" not in html


def test_broadcast_studio_end_to_end_preview_send_history(tmp_path, monkeypatch):
    app, db = _build_test_app(tmp_path)
    c1 = db.upsert_contact("whatsapp", "8801711000216", "Farhan Ahmed")
    db.update_contact_tags(c1["id"], "vip")

    async def fake_wa(**kwargs):
        return ["wamid.v216.1"]

    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_wa)
    client = TestClient(app)

    prev = client.post(
        "/api/intelligence/broadcasts/preview",
        json={"segment": "tag:vip", "message_template": "প্রিয় {name}, শুক্রবার ক্লিনিক খোলা।"},
    )
    assert prev.status_code == 200
    assert prev.json()["matched_count"] == 1

    send = client.post(
        "/api/intelligence/broadcasts",
        json={
            "title": "ভিআইপি নোটিশ",
            "segment": "tag:vip",
            "message_template": "প্রিয় {name}, শুক্রবার ক্লিনিক খোলা।",
            "ignore_quiet_hours": True,
        },
    )
    assert send.status_code == 200
    assert send.json()["sent_count"] == 1

    hist = client.get("/api/intelligence/broadcasts")
    assert hist.status_code == 200
    campaigns = hist.json()["campaigns"]
    assert len(campaigns) == 1
    assert campaigns[0]["title"] == "ভিআইপি নোটিশ"
    assert campaigns[0]["segment"] == "tag:vip"
