"""Tests for v2.26.38 — Bulk Failed Outbound Message Retry & Overview Recovery Card."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app import __version__, meta_client
from app.database import Database
from app.main import create_app


def _make_admin_client(tmp_path: Path, name: str = "bulk_retry.db") -> tuple[TestClient, Database]:
    app = create_app(db_path=tmp_path / name)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"})
    assert resp.status_code == 200
    return client, app.state.db


def _insert_failed_outbound(db: Database, contact_id: int, platform: str, content: str, ext_err: str = "temp_down") -> int:
    msg = db.record_message(
        contact_id=contact_id,
        platform=platform,
        direction="outbound",
        sender_type="ai",
        content=content,
        status="failed",
        error_detail=ext_err,
    )
    return int(msg["id"])


def test_v22638_version_empty_queue_and_validation(tmp_path: Path):
    assert __version__ == "2.26.38"
    client, _ = _make_admin_client(tmp_path, "br_empty.db")

    r_empty = client.post("/api/messages/retry-all", json={})
    assert r_empty.status_code == 200
    assert r_empty.json() == {
        "ok": True,
        "platform": None,
        "attempted": 0,
        "succeeded": 0,
        "failed": 0,
        "remaining": 0,
        "results": [],
    }

    r_bad = client.post("/api/messages/retry-all", json={"platform": "telegram"})
    assert r_bad.status_code == 400


def test_bulk_retry_platform_filter_limit_and_partial_failure(tmp_path: Path, monkeypatch):
    client, db = _make_admin_client(tmp_path, "br_mixed.db")
    wa = db.upsert_contact("whatsapp", "8801711000801", "Karim")
    fb = db.upsert_contact("messenger", "psid_99001", "Nadia")

    m_wa1 = _insert_failed_outbound(db, wa["id"], "whatsapp", "Hello WA 1")
    m_wa2 = _insert_failed_outbound(db, wa["id"], "whatsapp", "Hello WA 2")
    m_fb1 = _insert_failed_outbound(db, fb["id"], "messenger", "Hello FB 1")

    wa_mock = AsyncMock(side_effect=[["wamid.ok1"], RuntimeError("still_down")])
    fb_mock = AsyncMock(return_value=["mid.ok1"])
    monkeypatch.setattr(meta_client, "send_whatsapp_text", wa_mock)
    monkeypatch.setattr(meta_client, "send_messenger_text", fb_mock)

    # 1. Retry only WhatsApp (1 succeeds, 1 fails, FB untouched -> remaining=2)
    r_wa = client.post("/api/messages/retry-all", json={"platform": "whatsapp", "limit": 10})
    assert r_wa.status_code == 200
    d_wa = r_wa.json()
    assert d_wa["ok"] is True
    assert d_wa["platform"] == "whatsapp"
    assert d_wa["attempted"] == 2
    assert d_wa["succeeded"] == 1
    assert d_wa["failed"] == 1
    assert d_wa["remaining"] == 2
    assert {db.get_message(m_wa1)["status"], db.get_message(m_wa2)["status"]} == {"sent", "failed"}
    assert db.get_message(m_fb1)["status"] == "failed"

    # 2. Retry Messenger only (succeeds -> remaining=1)
    r_fb = client.post("/api/messages/retry-all", json={"platform": "messenger", "limit": 5})
    assert r_fb.status_code == 200
    d_fb = r_fb.json()
    assert d_fb["attempted"] == 1
    assert d_fb["succeeded"] == 1
    assert d_fb["failed"] == 0
    assert d_fb["remaining"] == 1
    assert db.get_message(m_fb1)["status"] == "sent"

    # Verify audit log recorded
    logs = db.list_webhook_logs(limit=10)
    assert any(l.get("event_type") == "message_retry_all" for l in logs)


def test_overview_failed_messages_ui_and_strict_csp():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initOverviewFailedMessagesCard()" in pjs
    assert "overview-failed-messages-card" in pjs
    assert "/api/messages/retry-all" in pjs
    assert "ব্যর্থ মেসেজ রিকভারি" in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs
