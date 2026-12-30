"""Tests for Step 31: Docker-free WhatsApp QR-Code Bridge (Baileys) integration."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import meta_client, whatsapp_qr_bridge
from app.main import create_app


def _make_client(tmp_path: Path):
    app = create_app(db_path=tmp_path / "test_qr.db")
    return app, TestClient(app)


def _route_exists(app, path: str) -> bool:
    return any(getattr(r, "path", None) == path for r in app.routes)


# ---------------------------------------------------------------------------
# Unit tests for app/whatsapp_qr_bridge.py
# ---------------------------------------------------------------------------

def test_normalize_wa_jid():
    assert whatsapp_qr_bridge.normalize_wa_jid("8801624025914@s.whatsapp.net") == "8801624025914"
    assert whatsapp_qr_bridge.normalize_wa_jid("8801624025914:12@s.whatsapp.net") == "8801624025914"
    assert whatsapp_qr_bridge.normalize_wa_jid("+880 1624-025914") == "8801624025914"
    assert whatsapp_qr_bridge.normalize_wa_jid("") == ""


def test_verify_bridge_secret():
    assert whatsapp_qr_bridge.verify_bridge_secret("", "") is True
    assert whatsapp_qr_bridge.verify_bridge_secret("any", "") is True
    assert whatsapp_qr_bridge.verify_bridge_secret("my-secret", "my-secret") is True
    assert whatsapp_qr_bridge.verify_bridge_secret("wrong", "my-secret") is False
    assert whatsapp_qr_bridge.verify_bridge_secret("", "my-secret") is False


def test_parse_qr_webhook_payload_customer_and_owner():
    ev = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {
            "from": "8801711000000@s.whatsapp.net",
            "push_name": "Karim",
            "text": "আসসালামু আলাইকুম, খরচ কত?",
            "message_id": "BAE51234",
            "from_me": False,
        }
    )
    assert ev is not None
    assert ev.contact_id == "8801711000000"
    assert ev.contact_name == "Karim"
    assert ev.from_me is False
    assert "খরচ কত" in ev.text

    ev_me = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {
            "from": "8801711000000@s.whatsapp.net",
            "text": "ওয়ালাইকুমুস সালাম, আমি কল দিচ্ছি।",
            "message_id": "BAE59999",
            "from_me": True,
        }
    )
    assert ev_me is not None
    assert ev_me.from_me is True

    assert (
        whatsapp_qr_bridge.parse_qr_webhook_payload(
            {"from": "1203630123456@g.us", "text": "Group hi"}
        )
        is None
    )
    assert (
        whatsapp_qr_bridge.parse_qr_webhook_payload(
            {"from": "status@broadcast", "text": "Status"}
        )
        is None
    )


def test_meta_client_routes_to_qr_bridge():
    """When provider='qr_bridge', send_whatsapp_text delegates to whatsapp_qr_bridge.send_via_qr_bridge."""
    import inspect

    sig = inspect.signature(meta_client.send_whatsapp_text)
    if "provider" not in sig.parameters:
        pytest.skip("Run scripts/apply_wa_qr_bridge_patch.py to enable QR bridge routing in meta_client")

    with patch.object(
        whatsapp_qr_bridge,
        "send_via_qr_bridge",
        new=AsyncMock(return_value=(True, "qr_msg_42")),
    ) as mock_send:
        sent_ids = asyncio.run(
            meta_client.send_whatsapp_text(
                phone_number_id="",
                access_token="",
                recipient_phone="8801711000000",
                text="হ্যালো স্যার",
                provider="qr_bridge",
                qr_bridge_url="http://127.0.0.1:3010",
                qr_bridge_secret="sec-123",
            )
        )
        assert sent_ids == ["qr_msg_42"]
        mock_send.assert_awaited_once()


# ---------------------------------------------------------------------------
# FastAPI integration tests (guarded when patcher has not been run yet)
# ---------------------------------------------------------------------------

def test_qr_webhook_secret_and_owner_auto_pause(tmp_path: Path):
    app, client = _make_client(tmp_path)
    if not _route_exists(app, "/api/whatsapp-qr/webhook"):
        pytest.skip("Run scripts/apply_wa_qr_bridge_patch.py to enable /api/whatsapp-qr/webhook")

    repo = app.state.db
    repo.update_settings({"whatsapp_qr_bridge_secret": "top-secret-bridge"})

    resp_bad = client.post(
        "/api/whatsapp-qr/webhook",
        headers={"X-Bridge-Secret": "wrong"},
        json={"from": "8801711223344@s.whatsapp.net", "text": "hi"},
    )
    assert resp_bad.status_code == 403

    resp_owner = client.post(
        "/api/whatsapp-qr/webhook",
        headers={"X-Bridge-Secret": "top-secret-bridge"},
        json={
            "from": "8801711223344@s.whatsapp.net",
            "push_name": "Rahim",
            "text": "আমি সরাসরি ফোন করে কথা বলছি",
            "message_id": "OWNER_MSG_1",
            "from_me": True,
        },
    )
    assert resp_owner.status_code == 200
    body = resp_owner.json()
    assert body["ok"] is True
    assert body["from_me"] is True
    assert body["ai_paused"] is True

    contact = repo.get_contact(body["contact_id"])
    assert contact is not None
    assert int(contact["ai_paused"]) == 1


def test_qr_webhook_queues_customer_message_and_auto_enables_provider(tmp_path: Path):
    app, client = _make_client(tmp_path)
    if not _route_exists(app, "/api/whatsapp-qr/webhook"):
        pytest.skip("Run scripts/apply_wa_qr_bridge_patch.py to enable /api/whatsapp-qr/webhook")

    repo = app.state.db
    assert repo.get_all_settings(masked=False).get("whatsapp_provider") == "cloud_api"

    with patch("app.main.enqueue_inbound_message", new=AsyncMock()) as mock_enqueue:
        resp = client.post(
            "/api/whatsapp-qr/webhook",
            json={
                "from": "8801812345678@s.whatsapp.net",
                "push_name": "Hasan",
                "text": "সিরিয়াল নিতে চাই",
                "message_id": "CUST_MSG_1",
                "from_me": False,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["queued"] is True
        mock_enqueue.assert_awaited_once()

    # Auto-switched to qr_bridge when Cloud API is unconfigured
    assert repo.get_all_settings(masked=False).get("whatsapp_provider") == "qr_bridge"


def test_whatsapp_qr_web_page_renders(tmp_path: Path):
    app, client = _make_client(tmp_path)
    if not _route_exists(app, "/whatsapp-qr"):
        pytest.skip("Run scripts/apply_wa_qr_bridge_patch.py to enable /whatsapp-qr")

    resp = client.get("/whatsapp-qr")
    assert resp.status_code == 200
    assert "WhatsApp QR Link" in resp.text
    assert "/api/whatsapp-qr/status" in resp.text
    assert "wa-qr-image" in resp.text
