"""Automated end-to-end tests for OmniAI Hub (auth, encryption, webhooks, KB, handoff, debouncing)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.database import Database
from app.debouncer import MessageDebouncer
from app.llm_client import LLMResult, retrieve_relevant_kb
from app.main import create_app
from app.processor import InboundMessage, dispatch_ai_reply, enqueue_inbound_message
from app.security import SECRET_MASK


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_full_production_lifecycle(tmp_path: Path) -> None:
    db_file = tmp_path / "test_omni.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/api/stats").status_code == 401

    st = client.get("/api/auth/status").json()
    assert st["needs_setup"] is True
    assert st["authenticated"] is False

    r = client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    assert r.status_code == 200
    assert r.json()["authenticated"] is True

    r2 = client.post("/api/auth/setup", json={"username": "hacker", "password": "StrongPassword123!"})
    assert r2.status_code == 403

    r = client.put(
        "/api/settings",
        json={
            "business_name": "Mobile Doctor",
            "meta_app_secret": "super_secret_meta_key",
            "whatsapp_phone_number_id": "1234567890",
            "whatsapp_access_token": "EAA_WA_TOKEN",
            "messenger_page_token": "EAA_FB_TOKEN",
            "llm_base_url": "http://127.0.0.1:8000/v1",
            "llm_model": "gemini-2.5-flash",
            "debounce_seconds": "0",
        },
    )
    assert r.status_code == 200
    masked = r.json()
    assert masked["meta_app_secret"] == SECRET_MASK
    assert masked["whatsapp_access_token"] == SECRET_MASK
    assert masked["business_name"] == "Mobile Doctor"
    assert masked["debounce_seconds"] == "0"

    client.put("/api/settings", json={"meta_app_secret": SECRET_MASK, "business_name": "Mobile Doctor BD"})
    raw_settings = app.state.db.get_all_settings(masked=False)
    assert raw_settings["meta_app_secret"] == "super_secret_meta_key"
    assert raw_settings["business_name"] == "Mobile Doctor BD"

    kb_res = client.post(
        "/api/kb",
        json={
            "title": "ডিসপ্লে পরিবর্তন চার্জ",
            "category": "Pricing",
            "keywords": "display, screen, ডিসপ্লে, দাম, চার্জ",
            "content": "অরিজিনাল ডিসপ্লে পরিবর্তনের চার্জ ২,৫০০ টাকা থেকে শুরু।",
            "enabled": True,
        },
    )
    assert kb_res.status_code == 201
    matched = retrieve_relevant_kb("ভাই ডিসপ্লে পরিবর্তনের দাম কত?", app.state.db.list_kb(only_enabled=True))
    assert len(matched) == 1
    assert matched[0]["title"] == "ডিসপ্লে পরিবর্তন চার্জ"

    verify_token = raw_settings["meta_verify_token"]
    ok_verify = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": verify_token, "hub.challenge": "CHALLENGE_999"},
    )
    assert ok_verify.status_code == 200
    assert ok_verify.text == "CHALLENGE_999"

    bad_verify = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "CHALLENGE_999"},
    )
    assert bad_verify.status_code == 403

    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "8801700000001", "profile": {"name": "Karim"}}],
                            "messages": [
                                {
                                    "from": "8801700000001",
                                    "id": "wamid.HBgM8801700000001_001",
                                    "type": "text",
                                    "text": {"body": "ভাই ডিসপ্লে দাম কত?"},
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    raw_bytes = json.dumps(wa_payload).encode("utf-8")

    bad_post = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert bad_post.status_code == 403

    fake_llm = LLMResult(
        reply_text="অরিজিনাল ডিসপ্লে পরিবর্তনের চার্জ ২,৫০০ টাকা থেকে শুরু।",
        tokens_used=120,
        latency_ms=340,
        matched_kb_titles=["ডিসপ্লে পরিবর্তন চার্জ"],
    )
    with (
        patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm,
        patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.1"])) as mock_wa,
        patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()) as mock_read,
    ):
        sig = _sign(raw_bytes, "super_secret_meta_key")
        resp = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
        assert resp.status_code == 200
        assert mock_llm.await_count == 1
        assert mock_wa.await_count == 1
        assert mock_read.await_count == 1

        resp_dup = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
        assert resp_dup.status_code == 200
        assert mock_llm.await_count == 1

    contacts = client.get("/api/contacts").json()
    assert len(contacts) == 1
    cid = contacts[0]["id"]
    thread = client.get(f"/api/contacts/{cid}/messages").json()
    assert len(thread["messages"]) == 2

    toggle = client.post(f"/api/contacts/{cid}/toggle-ai", json={"paused": True})
    assert toggle.status_code == 200
    assert toggle.json()["ai_paused"] == 1

    wa_payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"] = "wamid.HBgM8801700000001_002"
    wa_payload["entry"][0]["changes"][0]["value"]["messages"][0]["text"]["body"] = "হ্যালো ভাই আছেন?"
    raw_bytes_2 = json.dumps(wa_payload).encode("utf-8")
    with patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm_2:
        resp2 = client.post(
            "/webhook",
            content=raw_bytes_2,
            headers={"X-Hub-Signature-256": _sign(raw_bytes_2, "super_secret_meta_key")},
        )
        assert resp2.status_code == 200
        assert mock_llm_2.await_count == 0

    fb_payload = {
        "object": "page",
        "entry": [
            {
                "id": "PAGE_999",
                "messaging": [
                    {
                        "sender": {"id": "PSID_555"},
                        "recipient": {"id": "PAGE_999"},
                        "message": {"mid": "m_mid_001", "text": "Hello from Facebook"},
                    }
                ],
            }
        ],
    }
    fb_bytes = json.dumps(fb_payload).encode("utf-8")
    with (
        patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)),
        patch("app.meta_client.send_messenger_text", new=AsyncMock(return_value=["m_out_1"])) as mock_fb,
        patch("app.meta_client.send_messenger_typing", new=AsyncMock()),
    ):
        fb_resp = client.post(
            "/webhook",
            content=fb_bytes,
            headers={"X-Hub-Signature-256": _sign(fb_bytes, "super_secret_meta_key")},
        )
        assert fb_resp.status_code == 200
        assert mock_fb.await_count == 1

    stats = client.get("/api/stats").json()
    assert stats["total_contacts"] == 2
    assert stats["wa_month_sent"] == 1
    assert stats["fb_month_sent"] == 1
    assert stats["paused_contacts"] == 1


def test_message_debouncing_merges_rapid_burst(tmp_path: Path) -> None:
    """Rapid back-to-back messages from one customer merge into a single AI reply."""
    db = Database(db_path=tmp_path / "debounce.db")
    db.update_settings(
        {
            "whatsapp_phone_number_id": "123456",
            "whatsapp_access_token": "EAA_TEST",
            "debounce_seconds": "0.12",
        }
    )

    async def _run() -> None:
        debouncer = MessageDebouncer(
            on_flush=lambda cid, item, cnt: dispatch_ai_reply(db, cid, item, merged_count=cnt)
        )
        fake_llm = LLMResult(
            reply_text="জি ভাই আছি! ডিসপ্লে পরিবর্তনের চার্জ ২,৫০০ টাকা।",
            tokens_used=95,
            latency_ms=210,
            matched_kb_titles=[],
        )
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.burst"])) as mock_wa,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            burst = [
                InboundMessage("whatsapp", "8801711111111", "Rahim", "wamid.b1", "ভাই"),
                InboundMessage("whatsapp", "8801711111111", "Rahim", "wamid.b2", "আছেন?"),
                InboundMessage("whatsapp", "8801711111111", "Rahim", "wamid.b3", "ডিসপ্লে দাম কত?"),
                InboundMessage("whatsapp", "8801711111111", "Rahim", "wamid.b2", "আছেন?"),
            ]
            for msg in burst:
                await enqueue_inbound_message(db, debouncer, msg)
                await asyncio.sleep(0.03)

            assert debouncer.pending_count() == 1
            await asyncio.sleep(0.22)
            assert debouncer.pending_count() == 0

            assert mock_llm.await_count == 1
            assert mock_wa.await_count == 1
            called_kwargs = mock_llm.await_args.kwargs
            assert called_kwargs["user_message"] == "ভাই\nআছেন?\nডিসপ্লে দাম কত?"
            assert called_kwargs["history"] == []

        contacts = db.list_contacts()
        assert len(contacts) == 1
        msgs = db.get_contact_messages(contacts[0]["id"])
        assert len(msgs) == 4
        logs = db.list_webhook_logs(limit=10)
        assert any(log["event_type"] == "debounced_merge" for log in logs)

    asyncio.run(_run())


def test_message_debouncing_isolates_contacts_and_respects_pause(tmp_path: Path) -> None:
    """Two customers debounce independently; pausing AI mid-window skips reply on flush."""
    db = Database(db_path=tmp_path / "debounce_iso.db")
    db.update_settings(
        {
            "whatsapp_phone_number_id": "123456",
            "whatsapp_access_token": "EAA_TEST",
            "messenger_page_token": "EAA_FB",
            "debounce_seconds": "0.15",
        }
    )

    async def _run() -> None:
        debouncer = MessageDebouncer(
            on_flush=lambda cid, item, cnt: dispatch_ai_reply(db, cid, item, merged_count=cnt)
        )
        fake_llm = LLMResult(reply_text="ধন্যবাদ!", tokens_used=40, latency_ms=100, matched_kb_titles=[])

        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.c1"])) as mock_wa,
            patch("app.meta_client.send_messenger_text", new=AsyncMock(return_value=["m.out.c2"])) as mock_fb,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
            patch("app.meta_client.send_messenger_typing", new=AsyncMock()),
        ):
            await enqueue_inbound_message(db, debouncer, InboundMessage("whatsapp", "8801722222222", "A", "w.1", "হ্যালো"))
            await enqueue_inbound_message(db, debouncer, InboundMessage("messenger", "PSID_888", "B", "m.1", "হাই"))
            await enqueue_inbound_message(db, debouncer, InboundMessage("messenger", "PSID_888", "B", "m.2", "দাম কত?"))

            wa_contact = [c for c in db.list_contacts() if c["platform"] == "whatsapp"][0]
            db.set_contact_ai_paused(wa_contact["id"], True)

            await debouncer.flush_all()

            assert mock_llm.await_count == 1
            assert mock_wa.await_count == 0
            assert mock_fb.await_count == 1
            assert mock_llm.await_args.kwargs["user_message"] == "হাই\nদাম কত?"

    asyncio.run(_run())
