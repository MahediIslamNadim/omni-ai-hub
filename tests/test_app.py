"""Automated end-to-end tests for OmniAI Hub (auth, encryption, webhooks, KB, handoff, debouncing, multi-LLM, multimodal, leads)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.database import Database
from app.debouncer import MessageDebouncer
from app.comment_automation import extract_facebook_comments, match_comment_rule, render_template
from app.handoff import detect_handoff_trigger
from app.lead_extractor import extract_lead_from_chat
from app.llm_client import LLMResult, generate_ai_reply, retrieve_relevant_kb
from app.main import create_app
from app.meta_client import download_messenger_media, download_whatsapp_media, reply_to_facebook_comment, send_messenger_private_reply
from app.processor import InboundMessage, MediaAttachment, dispatch_ai_reply, enqueue_inbound_message, extract_meta_messages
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


def test_multi_llm_primary_success_skips_fallback() -> None:
    """When primary LLM responds normally, fallback endpoint is never called."""
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "প্রাইমারি থেকে উত্তর!"}}],
                "usage": {"total_tokens": 55},
            },
        )

    settings = {
        "business_name": "Mobile Doctor",
        "system_prompt": "Be helpful.",
        "llm_base_url": "https://primary.local/v1",
        "llm_model": "primary-model",
        "llm_api_key": "pk-123",
        "llm_timeout_seconds": "10",
        "llm_fallback_enabled": "true",
        "llm_fallback_base_url": "https://backup.local/v1",
        "llm_fallback_model": "backup-model",
        "llm_fallback_api_key": "bk-456",
    }

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await generate_ai_reply(
                settings=settings,
                kb_entries=[],
                history=[],
                user_message="হ্যালো",
                http_client=client,
            )
            assert res.reply_text == "প্রাইমারি থেকে উত্তর!"
            assert res.provider_used == "primary"
            assert res.model_used == "primary-model"
            assert res.fallback_reason == ""
            assert called_urls == ["https://primary.local/v1/chat/completions"]

    asyncio.run(_run())


def test_multi_llm_auto_fallback_on_primary_failure_and_audit_log(tmp_path: Path) -> None:
    """Primary 503/timeout automatically fails over to secondary LLM and logs llm_fallback."""
    called_urls: list[str] = []
    auth_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        called_urls.append(url)
        auth_headers[url] = request.headers.get("authorization", "")
        if url.startswith("https://primary.local"):
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ব্যাকআপ LLM থেকে উত্তর!"}}],
                "usage": {"total_tokens": 77},
            },
        )

    settings = {
        "business_name": "Mobile Doctor",
        "system_prompt": "Be helpful.",
        "llm_base_url": "https://primary.local/v1",
        "llm_model": "primary-model",
        "llm_api_key": "pk-123",
        "llm_timeout_seconds": "5",
        "llm_fallback_enabled": "true",
        "llm_fallback_base_url": "https://backup.local/v1",
        "llm_fallback_model": "gemini-2.5-flash",
        "llm_fallback_api_key": "bk-secret-999",
    }

    async def _run() -> None:
        with patch("app.llm_client.asyncio.sleep", new=AsyncMock()):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                res = await generate_ai_reply(
                    settings=settings,
                    kb_entries=[],
                    history=[],
                    user_message="দাম কত?",
                    http_client=client,
                )
        assert res.reply_text == "ব্যাকআপ LLM থেকে উত্তর!"
        assert res.provider_used == "fallback"
        assert res.model_used == "gemini-2.5-flash"
        assert "503" in res.fallback_reason
        assert auth_headers["https://backup.local/v1/chat/completions"] == "Bearer bk-secret-999"
        assert any(u.startswith("https://primary.local") for u in called_urls)
        assert any(u.startswith("https://backup.local") for u in called_urls)

        db = Database(db_path=tmp_path / "fallback_proc.db")
        db.update_settings({"whatsapp_phone_number_id": "111", "whatsapp_access_token": "EAA"})
        contact = db.upsert_contact("whatsapp", "8801799999999", "Sajib")
        db.record_message(
            contact_id=contact["id"],
            platform="whatsapp",
            direction="inbound",
            sender_type="customer",
            external_msg_id="wamid.fb.1",
            content="দাম কত?",
        )
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=res)),
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.fb"])),
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            await dispatch_ai_reply(
                db,
                contact["id"],
                InboundMessage("whatsapp", "8801799999999", "Sajib", "wamid.fb.1", "দাম কত?"),
            )
        logs = db.list_webhook_logs(limit=10)
        assert any(log["event_type"] == "llm_fallback" for log in logs)
        assert any("via fallback LLM" in log["summary"] for log in logs if log["event_type"] == "ai_reply_sent")

    asyncio.run(_run())


def test_fallback_disabled_raises_and_key_is_encrypted_masked(tmp_path: Path) -> None:
    """Fallback key is Fernet-encrypted/masked in API; disabled fallback does not call backup URL."""
    app = create_app(db_path=tmp_path / "fallback_sec.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})

    res = client.put(
        "/api/settings",
        json={
            "llm_fallback_enabled": "true",
            "llm_fallback_base_url": "https://backup.local/v1",
            "llm_fallback_model": "groq-llama",
            "llm_fallback_api_key": "gsk_super_secret_fallback_key",
            "llm_timeout_seconds": "12",
        },
    )
    assert res.status_code == 200
    masked = res.json()
    assert masked["llm_fallback_api_key"] == SECRET_MASK
    assert masked["llm_fallback_enabled"] == "true"
    assert masked["llm_timeout_seconds"] == "12"

    client.put("/api/settings", json={"llm_fallback_api_key": SECRET_MASK, "llm_fallback_model": "groq-llama-70b"})
    raw = app.state.db.get_all_settings(masked=False)
    assert raw["llm_fallback_api_key"] == "gsk_super_secret_fallback_key"
    assert raw["llm_fallback_model"] == "groq-llama-70b"

    fake_fb = LLMResult(
        reply_text="ব্যাকআপ থেকে টেস্ট সফল",
        tokens_used=30,
        latency_ms=180,
        matched_kb_titles=[],
        provider_used="fallback",
        model_used="groq-llama-70b",
        fallback_reason="Primary timeout",
    )
    with patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_fb)):
        test_resp = client.post("/api/test-llm", json={"message": "হ্যালো"})
        assert test_resp.status_code == 200
        body = test_resp.json()
        assert body["provider_used"] == "fallback"
        assert body["model_used"] == "groq-llama-70b"
        assert body["fallback_reason"] == "Primary timeout"

    called_urls: list[str] = []

    def fail_handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        raise httpx.ReadTimeout("Primary timed out")

    async def _run_disabled() -> None:
        with patch("app.llm_client.asyncio.sleep", new=AsyncMock()):
            async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as hc:
                with pytest.raises(RuntimeError, match="LLM request failed"):
                    await generate_ai_reply(
                        settings={
                            "llm_base_url": "https://primary.local/v1",
                            "llm_model": "primary-model",
                            "llm_fallback_enabled": "false",
                            "llm_fallback_base_url": "https://backup.local/v1",
                        },
                        kb_entries=[],
                        history=[],
                        user_message="test",
                        http_client=hc,
                    )
        assert all(u.startswith("https://primary.local") for u in called_urls)

    asyncio.run(_run_disabled())


def test_extract_multimodal_whatsapp_and_messenger_payloads() -> None:
    """Webhook parser extracts WhatsApp and Messenger images and voice notes cleanly."""
    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "8801755555555", "profile": {"name": "Nayeem"}}],
                            "messages": [
                                {
                                    "from": "8801755555555",
                                    "id": "wamid.img.1",
                                    "type": "image",
                                    "image": {"id": "MEDIA_IMG_1", "mime_type": "image/jpeg", "caption": "এই ফোনের ডিসপ্লে হবে?"},
                                },
                                {
                                    "from": "8801755555555",
                                    "id": "wamid.aud.1",
                                    "type": "audio",
                                    "audio": {"id": "MEDIA_AUD_1", "mime_type": "audio/ogg; codecs=opus"},
                                },
                            ],
                        }
                    }
                ]
            }
        ],
    }
    wa_msgs = extract_meta_messages(wa_payload)
    assert len(wa_msgs) == 2
    assert wa_msgs[0].text == "এই ফোনের ডিসপ্লে হবে?"
    assert wa_msgs[0].attachments[0].kind == "image"
    assert wa_msgs[0].attachments[0].media_id == "MEDIA_IMG_1"
    assert wa_msgs[1].text == ""
    assert wa_msgs[1].attachments[0].kind == "audio"
    assert wa_msgs[1].attachments[0].media_id == "MEDIA_AUD_1"

    fb_payload = {
        "object": "page",
        "entry": [
            {
                "id": "PAGE_100",
                "messaging": [
                    {
                        "sender": {"id": "PSID_777"},
                        "recipient": {"id": "PAGE_100"},
                        "message": {
                            "mid": "m_media_1",
                            "attachments": [
                                {"type": "image", "payload": {"url": "https://cdn.fbsbx.com/photo.jpg"}},
                                {"type": "audio", "payload": {"url": "https://cdn.fbsbx.com/voice.mp4"}},
                            ],
                        },
                    }
                ],
            }
        ],
    }
    fb_msgs = extract_meta_messages(fb_payload)
    assert len(fb_msgs) == 1
    assert len(fb_msgs[0].attachments) == 2
    assert fb_msgs[0].attachments[0].kind == "image"
    assert fb_msgs[0].attachments[1].kind == "audio"


def test_meta_media_download_whatsapp_and_messenger_with_size_guard() -> None:
    """Two-step WhatsApp media download, Messenger download, and size-limit guard work properly."""
    fake_jpeg = b"\xff\xd8\xff\xe0FAKE_JPEG_DATA"

    def wa_handler(request: httpx.Request) -> httpx.Response:
        if "graph.facebook.com" in str(request.url):
            assert request.headers.get("authorization") == "Bearer WA_TOKEN"
            return httpx.Response(
                200,
                json={"url": "https://lookaside.fbsbx.com/wa_media/123", "mime_type": "image/jpeg", "file_size": len(fake_jpeg)},
            )
        return httpx.Response(200, content=fake_jpeg, headers={"content-type": "image/jpeg"})

    def fb_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"AUDIO_BYTES_1234567890", headers={"content-type": "audio/ogg; codecs=opus"})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(wa_handler)) as wa_client:
            data, mime = await download_whatsapp_media(media_id="123", access_token="WA_TOKEN", http_client=wa_client)
            assert data == fake_jpeg
            assert mime == "image/jpeg"

            with pytest.raises(ValueError, match="exceeds"):
                await download_whatsapp_media(media_id="123", access_token="WA_TOKEN", max_bytes=5, http_client=wa_client)

        async with httpx.AsyncClient(transport=httpx.MockTransport(fb_handler)) as fb_client:
            data, mime = await download_messenger_media(media_url="https://cdn.fbsbx.com/v.ogg", http_client=fb_client)
            assert data == b"AUDIO_BYTES_1234567890"
            assert mime == "audio/ogg"

            with pytest.raises(ValueError, match="HTTPS"):
                await download_messenger_media(media_url="http://insecure.local/a.ogg", http_client=fb_client)

    asyncio.run(_run())


def test_multimodal_llm_payload_formats_image_and_voice_note() -> None:
    """generate_ai_reply encodes image_url and input_audio blocks for multimodal models."""
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ছবি ও ভয়েস নোট দেখে বুঝলাম, এটা Samsung A52 ডিসপ্লে।"}}],
                "usage": {"total_tokens": 210},
            },
        )

    img_bytes = b"\x89PNG_TEST_IMAGE"
    aud_bytes = b"OggS_TEST_VOICE"

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            res = await generate_ai_reply(
                settings={
                    "business_name": "Mobile Doctor",
                    "system_prompt": "Reply in Bengali.",
                    "llm_base_url": "https://primary.local/v1",
                    "llm_model": "gemini-2.5-flash",
                },
                kb_entries=[],
                history=[],
                user_message="",
                media_items=[
                    {"kind": "image", "mime_type": "image/png", "data_bytes": img_bytes},
                    {"kind": "audio", "mime_type": "audio/ogg; codecs=opus", "data_bytes": aud_bytes},
                ],
                http_client=hc,
            )
        assert "Samsung A52" in res.reply_text
        user_msg = captured_payloads[0]["messages"][-1]
        assert user_msg["role"] == "user"
        assert isinstance(user_msg["content"], list)
        types = [part["type"] for part in user_msg["content"]]
        assert types == ["text", "image_url", "input_audio"]
        assert user_msg["content"][1]["image_url"]["url"] == (
            f"data:image/png;base64,{base64.b64encode(img_bytes).decode('ascii')}"
        )
        assert user_msg["content"][2]["input_audio"] == {
            "data": base64.b64encode(aud_bytes).decode("ascii"),
            "format": "ogg",
        }

    asyncio.run(_run())


def test_debounced_image_plus_text_end_to_end_multimodal(tmp_path: Path) -> None:
    """Customer sending a photo followed by a text question merges into 1 multimodal AI call."""
    db = Database(db_path=tmp_path / "mm_e2e.db")
    db.update_settings(
        {
            "whatsapp_phone_number_id": "123456",
            "whatsapp_access_token": "EAA_WA",
            "debounce_seconds": "0.10",
            "multimodal_enabled": "true",
        }
    )

    async def _run() -> None:
        debouncer = MessageDebouncer(
            on_flush=lambda cid, item, cnt: dispatch_ai_reply(db, cid, item, merged_count=cnt)
        )
        fake_llm = LLMResult(reply_text="জি ভাই, এই মডেলের অরিজিনাল ডিসপ্লে স্টকে আছে।", tokens_used=140, latency_ms=420, matched_kb_titles=[])

        with (
            patch("app.meta_client.download_whatsapp_media", new=AsyncMock(return_value=(b"JPG_DATA", "image/jpeg"))) as mock_dl,
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.mm"])) as mock_wa,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            img_msg = InboundMessage(
                platform="whatsapp",
                sender_id="8801733333333",
                sender_name="Hasan",
                external_msg_id="wamid.mm.1",
                text="",
                attachments=[MediaAttachment(kind="image", media_id="WA_IMG_99", mime_type="image/jpeg")],
            )
            txt_msg = InboundMessage(
                platform="whatsapp",
                sender_id="8801733333333",
                sender_name="Hasan",
                external_msg_id="wamid.mm.2",
                text="এটার ডিসপ্লে স্টকে আছে?",
            )
            await enqueue_inbound_message(db, debouncer, img_msg)
            await asyncio.sleep(0.02)
            await enqueue_inbound_message(db, debouncer, txt_msg)
            await asyncio.sleep(0.18)

            assert mock_dl.await_count == 1
            assert mock_llm.await_count == 1
            assert mock_wa.await_count == 1
            kwargs = mock_llm.await_args.kwargs
            assert kwargs["user_message"] == "এটার ডিসপ্লে স্টকে আছে?"
            assert len(kwargs["media_items"]) == 1
            assert kwargs["media_items"][0]["kind"] == "image"
            assert kwargs["media_items"][0]["data_bytes"] == b"JPG_DATA"

        contacts = db.list_contacts()
        msgs = db.get_contact_messages(contacts[0]["id"])
        assert msgs[0]["content"] == "[Image]"
        assert msgs[1]["content"] == "এটার ডিসপ্লে স্টকে আছে?"
        logs = db.list_webhook_logs(limit=10)
        assert any(l["event_type"] == "media_downloaded" for l in logs)

    asyncio.run(_run())


def test_lead_extractor_bengali_banglish_and_english_orders() -> None:
    """Extractor parses Bengali digits, labeled order fields, and ignores casual greetings."""
    assert extract_lead_from_chat(current_message="হ্যালো ভাই, কেমন আছেন?") is None

    kb = [{"title": "Samsung A52 Original Display", "keywords": "samsung, a52, display, ডিসপ্লে"}]
    order = extract_lead_from_chat(
        current_message="অর্ডার কনফার্ম করুন\nনাম: রাকিব হাসান\nফোন: ০১৭১২-৩৪৫৬৭৮\nঠিকানা: মিরপুর ১০, ঢাকা\nপ্রোডাক্ট: Samsung A52 Display",
        kb_entries=kb,
    )
    assert order is not None
    assert order.lead_type == "order"
    assert order.customer_name == "রাকিব হাসান"
    assert order.phone == "01712345678"
    assert "মিরপুর ১০, ঢাকা" in order.address
    assert "Samsung A52 Display" in order.product

    # Multi-turn Banglish: product in earlier message, phone in current message
    lead = extract_lead_from_chat(
        current_message="ভাই আমাকে কল দিন +8801811223344",
        recent_customer_messages=["Vai Samsung A52 display lagbe"],
        contact_display_name="Tanvir",
        kb_entries=kb,
    )
    assert lead is not None
    assert lead.lead_type == "lead"
    assert lead.customer_name == "Tanvir"
    assert lead.phone == "01811223344"
    assert lead.product == "Samsung A52 Original Display"


def test_lead_capture_end_to_end_merges_and_respects_toggle(tmp_path: Path) -> None:
    """Auto-captured leads enrich same-day open records per contact and skip when disabled."""
    db = Database(db_path=tmp_path / "leads_proc.db")
    db.update_settings({"whatsapp_phone_number_id": "111", "whatsapp_access_token": "EAA", "lead_capture_enabled": "true"})
    db.create_kb("iPhone 13 Display", "Pricing", "iphone, display, ডিসপ্লে", "Original display 7500 BDT")
    contact = db.upsert_contact("whatsapp", "8801788888888", "Arif")

    fake_llm = LLMResult(reply_text="ধন্যবাদ, অর্ডার নোট করেছি।", tokens_used=60, latency_ms=150, matched_kb_titles=[])

    async def _run() -> None:
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)),
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.l1"])),
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            # Turn 1: phone + product -> captured as lead
            db.record_message(
                contact_id=contact["id"],
                platform="whatsapp",
                direction="inbound",
                sender_type="customer",
                external_msg_id="w.l1",
                content="iPhone 13 display লাগবে, আমার নাম্বার 01788888888",
            )
            await dispatch_ai_reply(
                db,
                contact["id"],
                InboundMessage("whatsapp", "8801788888888", "Arif", "w.l1", "iPhone 13 display লাগবে, আমার নাম্বার 01788888888"),
            )

            # Turn 2: customer confirms order + gives address -> upgrades & enriches same lead row
            db.record_message(
                contact_id=contact["id"],
                platform="whatsapp",
                direction="inbound",
                sender_type="customer",
                external_msg_id="w.l2",
                content="অর্ডার কনফার্ম করুন, ঠিকানা: জিন্দাবাজার, সিলেট",
            )
            await dispatch_ai_reply(
                db,
                contact["id"],
                InboundMessage("whatsapp", "8801788888888", "Arif", "w.l2", "অর্ডার কনফার্ম করুন, ঠিকানা: জিন্দাবাজার, সিলেট"),
            )

        leads = db.list_leads()
        assert len(leads) == 1
        assert leads[0]["lead_type"] == "order"
        assert leads[0]["phone"] == "01788888888"
        assert "জিন্দাবাজার, সিলেট" in leads[0]["address"]
        assert leads[0]["product"] == "iPhone 13 Display"
        logs = db.list_webhook_logs(limit=10)
        assert any(l["event_type"] == "order_captured" for l in logs)

        # Disabled toggle skips capture
        db.update_settings({"lead_capture_enabled": "false"})
        contact2 = db.upsert_contact("messenger", "PSID_NO_CAP", "NoCap")
        db.record_message(
            contact_id=contact2["id"],
            platform="messenger",
            direction="inbound",
            sender_type="customer",
            external_msg_id="m.nc1",
            content="অর্ডার করুন 01911223344 মিরপুর ঢাকা",
        )
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)),
            patch("app.meta_client.send_messenger_text", new=AsyncMock(return_value=["m.out.nc1"])),
            patch("app.meta_client.send_messenger_typing", new=AsyncMock()),
        ):
            await dispatch_ai_reply(
                db,
                contact2["id"],
                InboundMessage("messenger", "PSID_NO_CAP", "NoCap", "m.nc1", "অর্ডার করুন 01911223344 মিরপুর ঢাকা"),
            )
        assert len(db.list_leads()) == 1

    asyncio.run(_run())


def test_leads_api_crud_status_update_and_csv_export(tmp_path: Path) -> None:
    """Orders/Leads API supports create, filter, status update, delete, and UTF-8 CSV export with formula sanitization."""
    app = create_app(db_path=tmp_path / "leads_api.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})

    created = client.post(
        "/api/leads",
        json={
            "lead_type": "order",
            "platform": "whatsapp",
            "customer_name": "=CMD|সালমান",
            "phone": "01711000001",
            "address": "কদমচাল বাজার, সিলেট",
            "product": "Samsung LCD",
            "notes": "Urgent",
        },
    )
    assert created.status_code == 201
    lead_id = created.json()["id"]

    listed = client.get("/api/leads", params={"lead_type": "order", "search": "01711000001"}).json()
    assert len(listed) == 1
    assert listed[0]["status"] == "new"

    updated = client.patch(f"/api/leads/{lead_id}", json={"status": "confirmed"})
    assert updated.status_code == 200
    assert updated.json()["status"] == "confirmed"

    csv_resp = client.get("/api/leads/export.csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "Customer Name,Phone,Product,Address,Notes" in csv_text
    assert "'=CMD|সালমান" in csv_text
    assert "কদমচাল বাজার, সিলেট" in csv_text

    deleted = client.delete(f"/api/leads/{lead_id}")
    assert deleted.status_code == 200
    assert client.get("/api/leads").json() == []


def test_handoff_detector_bengali_banglish_english_and_custom_keywords() -> None:
    """Auto-handoff detector catches angry, refund, human-request, and custom keywords without false positives."""
    assert detect_handoff_trigger("ভাই ডিসপ্লে পরিবর্তনের দাম কত?") is None
    assert detect_handoff_trigger("অর্ডার কনফার্ম করুন, মিরপুর ১০") is None

    angry = detect_handoff_trigger("আপনারা একদম বাটপার, বাজে সার্ভিস দিচ্ছেন!")
    assert angry is not None
    assert angry.category == "angry_escalation"

    refund = detect_handoff_trigger("আমার পণ্য নষ্ট এসেছে, টাকা ফেরত চাই")
    assert refund is not None
    assert refund.category == "refund_dispute"

    human = detect_handoff_trigger("I want to talk to a human agent please")
    assert human is not None
    assert human.category == "human_request"

    custom = detect_handoff_trigger("ভাই warranty claim করতে চাই", custom_keywords="warranty claim, জরুরি")
    assert custom is not None
    assert custom.category == "custom_keyword"
    assert custom.matched_keyword == "warranty claim"


def test_auto_handoff_pauses_ai_sends_ack_and_telegram_alert(tmp_path: Path) -> None:
    """Angry/refund message auto-pauses AI, skips LLM, sends ack to customer, and alerts Telegram."""
    db = Database(db_path=tmp_path / "handoff_e2e.db")
    db.update_settings(
        {
            "business_name": "Mobile Doctor",
            "whatsapp_phone_number_id": "111",
            "whatsapp_access_token": "EAA_WA",
            "auto_handoff_enabled": "true",
            "handoff_ack_message": "আমাদের প্রতিনিধি শীঘ্রই যোগাযোগ করবেন।",
            "telegram_alerts_enabled": "true",
            "telegram_bot_token": "12345:SECRET_BOT_TOKEN",
            "telegram_chat_id": "99887766",
            "telegram_alert_on_handoff": "true",
        }
    )
    contact = db.upsert_contact("whatsapp", "8801744444444", "Kamal")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="w.ho.1",
        content="ভাই আমার টাকা ফেরত দিন, রিফান্ড চাই!",
    )

    async def _run() -> None:
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock()) as mock_llm,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.ack"])) as mock_wa,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
            patch("app.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg,
        ):
            await dispatch_ai_reply(
                db,
                contact["id"],
                InboundMessage("whatsapp", "8801744444444", "Kamal", "w.ho.1", "ভাই আমার টাকা ফেরত দিন, রিফান্ড চাই!"),
            )
            assert mock_llm.await_count == 0
            assert mock_wa.await_count == 1
            assert mock_wa.await_args.kwargs["text"] == "আমাদের প্রতিনিধি শীঘ্রই যোগাযোগ করবেন।"
            assert mock_tg.await_count == 1
            tg_kwargs = mock_tg.await_args.kwargs
            assert tg_kwargs["bot_token"] == "12345:SECRET_BOT_TOKEN"
            assert tg_kwargs["chat_id"] == "99887766"
            assert "HUMAN HANDOFF" in tg_kwargs["text"]
            assert "Kamal" in tg_kwargs["text"]

        updated_contact = db.get_contact(contact["id"])
        assert updated_contact is not None
        assert updated_contact["ai_paused"] == 1
        logs = db.list_webhook_logs(limit=10)
        assert any(l["event_type"] == "auto_handoff" for l in logs)
        assert any(l["event_type"] == "telegram_alert_sent" for l in logs)

    asyncio.run(_run())


def test_new_order_telegram_alert_token_masking_and_test_endpoint(tmp_path: Path) -> None:
    """New orders trigger Telegram alerts, bot token is Fernet-masked, and /api/test-telegram works."""
    app = create_app(db_path=tmp_path / "tg_order.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})

    res = client.put(
        "/api/settings",
        json={
            "business_name": "Mobile Doctor",
            "whatsapp_phone_number_id": "111",
            "whatsapp_access_token": "EAA_WA",
            "telegram_alerts_enabled": "true",
            "telegram_bot_token": "999999:SUPER_SECRET_TG_TOKEN",
            "telegram_chat_id": "-100555666",
            "telegram_alert_on_order": "true",
        },
    )
    assert res.status_code == 200
    assert res.json()["telegram_bot_token"] == SECRET_MASK

    with patch("app.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg_test:
        test_res = client.post("/api/test-telegram")
        assert test_res.status_code == 200
        assert test_res.json()["ok"] is True
        assert mock_tg_test.await_count == 1
        assert mock_tg_test.await_args.kwargs["bot_token"] == "999999:SUPER_SECRET_TG_TOKEN"

    # End-to-end new order triggers Telegram alert; even if Telegram fails, AI reply still delivers
    db = app.state.db
    contact = db.upsert_contact("whatsapp", "8801766666666", "Farhan")
    order_text = "অর্ডার কনফার্ম করুন\nনাম: ফারহান\nফোন: 01766666666\nঠিকানা: উত্তরা, ঢাকা\nপ্রোডাক্ট: iPhone Battery"
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="w.ord.tg1",
        content=order_text,
    )
    fake_llm = LLMResult(reply_text="আপনার অর্ডারটি কনফার্ম করা হয়েছে!", tokens_used=50, latency_ms=120, matched_kb_titles=[])

    async def _run_order() -> None:
        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)),
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.ord"])) as mock_wa,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
            patch("app.telegram_client.send_telegram_alert", new=AsyncMock(side_effect=RuntimeError("Telegram timeout"))) as mock_tg_ord,
        ):
            await dispatch_ai_reply(
                db,
                contact["id"],
                InboundMessage("whatsapp", "8801766666666", "Farhan", "w.ord.tg1", order_text),
            )
            assert mock_tg_ord.await_count == 1
            assert "NEW ORDER" in mock_tg_ord.await_args.kwargs["text"]
            assert "01766666666" in mock_tg_ord.await_args.kwargs["text"]
            assert mock_wa.await_count == 1  # AI reply still succeeds even when Telegram errors

        logs = db.list_webhook_logs(limit=15)
        assert any(l["event_type"] == "telegram_alert_error" for l in logs)

    asyncio.run(_run_order())


def test_extract_facebook_comments_and_rule_matching() -> None:
    """Extracts Facebook Page feed comments, ignores Page self-comments, and prioritizes post-specific rules."""
    payload = {
        "object": "page",
        "entry": [
            {
                "id": "PAGE_100",
                "changes": [
                    {
                        "field": "feed",
                        "value": {
                            "item": "comment",
                            "verb": "add",
                            "post_id": "PAGE_100_POST_1",
                            "comment_id": "CMT_001",
                            "from": {"id": "USER_77", "name": "Sadia Akter"},
                            "message": "ভাই এটার দাম কত? pp",
                        },
                    },
                    {
                        "field": "feed",
                        "value": {
                            "item": "comment",
                            "verb": "add",
                            "post_id": "PAGE_100_POST_1",
                            "comment_id": "CMT_SELF",
                            "from": {"id": "PAGE_100", "name": "My Business Page"},
                            "message": "ইনবক্স চেক করুন!",
                        },
                    },
                ],
            }
        ],
    }
    comments = extract_facebook_comments(payload)
    assert len(comments) == 1
    assert comments[0].comment_id == "CMT_001"
    assert comments[0].sender_name == "Sadia Akter"

    rules = [
        {"id": 1, "name": "Global Price", "post_id": "", "keywords": "দাম, price", "enabled": 1},
        {"id": 2, "name": "Post 1 Special", "post_id": "PAGE_100_POST_1", "keywords": "pp, দাম", "enabled": 1},
    ]
    matched = match_comment_rule(comments[0], rules)
    assert matched is not None
    assert matched["id"] == 2
    assert render_template("ধন্যবাদ {name}!", comments[0].sender_name) == "ধন্যবাদ Sadia Akter!"


def test_comment_to_dm_webhook_end_to_end_and_deduplication(tmp_path: Path) -> None:
    """Signed Facebook feed comment webhook triggers public reply + private DM once and deduplicates retries."""
    app = create_app(db_path=tmp_path / "comment_e2e.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    client.put(
        "/api/settings",
        json={
            "meta_app_secret": "fb_secret_key",
            "messenger_page_id": "PAGE_200",
            "messenger_page_token": "EAA_PAGE_TOKEN",
            "comment_automation_enabled": "true",
        },
    )

    rule_res = client.post(
        "/api/comment-rules",
        json={
            "name": "Price Auto DM",
            "post_id": "",
            "keywords": "price, দাম, pp",
            "public_reply": "ধন্যবাদ {name}! আপনার ইনবক্সে দাম পাঠিয়েছি।",
            "private_dm": "আসসালামু আলাইকুম {name}, অরিজিনাল ডিসপ্লের দাম ২,৫০০ টাকা।",
            "enabled": True,
        },
    )
    assert rule_res.status_code == 201
    rule_id = rule_res.json()["id"]

    feed_payload = {
        "object": "page",
        "entry": [
            {
                "id": "PAGE_200",
                "changes": [
                    {
                        "field": "feed",
                        "value": {
                            "item": "comment",
                            "verb": "add",
                            "post_id": "PAGE_200_POST_99",
                            "comment_id": "CMT_999",
                            "from": {"id": "USER_88", "name": "Mehedi"},
                            "message": "Price koto vai?",
                        },
                    }
                ],
            }
        ],
    }
    raw_bytes = json.dumps(feed_payload).encode("utf-8")
    sig = _sign(raw_bytes, "fb_secret_key")

    with (
        patch("app.meta_client.reply_to_facebook_comment", new=AsyncMock(return_value="CMT_REPLY_1")) as mock_pub,
        patch("app.meta_client.send_messenger_private_reply", new=AsyncMock(return_value="MID_DM_1")) as mock_dm,
    ):
        r1 = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
        assert r1.status_code == 200
        assert r1.json()["comments_queued"] == 1
        assert mock_pub.await_count == 1
        assert mock_dm.await_count == 1
        assert "Mehedi" in mock_pub.await_args.kwargs["message"]
        assert "Mehedi" in mock_dm.await_args.kwargs["text"]
        assert mock_dm.await_args.kwargs["comment_id"] == "CMT_999"

        # Meta webhook retry of same comment_id must be ignored
        r2 = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
        assert r2.status_code == 200
        assert mock_pub.await_count == 1
        assert mock_dm.await_count == 1

    rules = client.get("/api/comment-rules").json()
    assert len(rules) == 1
    assert rules[0]["id"] == rule_id
    assert rules[0]["hits_count"] == 1
    logs = client.get("/api/logs").json()
    assert any(l["event_type"] == "comment_to_dm" for l in logs)


def test_comment_rules_api_crud_and_meta_client_endpoints(tmp_path: Path) -> None:
    """Comment rules CRUD API validates inputs and Meta client sends exact Graph API comment/private-reply payloads."""
    app = create_app(db_path=tmp_path / "comment_crud.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})

    bad = client.post("/api/comment-rules", json={"name": "Empty", "keywords": "pp", "public_reply": "", "private_dm": ""})
    assert bad.status_code == 400

    created = client.post(
        "/api/comment-rules",
        json={"name": "Rule A", "keywords": "pp", "public_reply": "Check inbox", "private_dm": "Hi {name}"},
    )
    assert created.status_code == 201
    rid = created.json()["id"]

    updated = client.put(
        f"/api/comment-rules/{rid}",
        json={"name": "Rule A Updated", "post_id": "P_1", "keywords": "price", "public_reply": "", "private_dm": "DM only", "enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Rule A Updated"
    assert updated.json()["enabled"] == 0

    assert client.delete(f"/api/comment-rules/{rid}").status_code == 200
    assert client.get("/api/comment-rules").json() == []

    # Verify Meta Graph API payload formats
    seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        if "/comments" in str(request.url):
            return httpx.Response(200, json={"id": "REPLY_ID_1"})
        return httpx.Response(200, json={"message_id": "DM_ID_1"})

    async def _run_http() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            cid = await reply_to_facebook_comment(
                comment_id="CMT_10",
                page_access_token="TOK",
                message="Inbox checked!",
                http_client=hc,
            )
            assert cid == "REPLY_ID_1"
            mid = await send_messenger_private_reply(
                page_id="PAGE_10",
                comment_id="CMT_10",
                page_access_token="TOK",
                text="Hello via DM",
                http_client=hc,
            )
            assert mid == "DM_ID_1"

    asyncio.run(_run_http())
    assert seen[0][1] == {"message": "Inbox checked!"}
    assert seen[1][1] == {"recipient": {"comment_id": "CMT_10"}, "message": {"text": "Hello via DM"}}


def test_websocket_inbox_auth_guard_and_ping_pong(tmp_path: Path) -> None:
    """Unauthenticated WebSocket clients are rejected (1008); authenticated admin gets connected ack + ping/pong."""
    app = create_app(db_path=tmp_path / "ws_auth.db")
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/inbox"):
            pass
    assert exc_info.value.code == 1008

    setup = client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    assert setup.status_code == 200

    with client.websocket_connect("/ws/inbox") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        assert hello["data"]["username"] == "nadim"
        assert hello["data"]["active_clients"] == 1

        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "pong"

    assert app.state.realtime.active_count == 0


def test_websocket_realtime_broadcast_on_webhook_and_manual_reply(tmp_path: Path) -> None:
    """Signed WhatsApp webhook and manual dashboard reply stream live events over WebSocket."""
    app = create_app(db_path=tmp_path / "ws_live.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    client.put(
        "/api/settings",
        json={
            "meta_app_secret": "ws_secret",
            "whatsapp_phone_number_id": "111222",
            "whatsapp_access_token": "EAA_WS",
            "debounce_seconds": "0",
        },
    )

    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "8801712345678", "profile": {"name": "Rashed"}}],
                            "messages": [
                                {
                                    "from": "8801712345678",
                                    "id": "wamid.ws.1",
                                    "type": "text",
                                    "text": {"body": "ভাই দোকান কয়টা পর্যন্ত খোলা?"},
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    raw_bytes = json.dumps(wa_payload).encode("utf-8")
    sig = _sign(raw_bytes, "ws_secret")
    fake_llm = LLMResult(reply_text="রাত ১০টা পর্যন্ত খোলা থাকে।", tokens_used=45, latency_ms=110, matched_kb_titles=[])

    with client.websocket_connect("/ws/inbox") as ws:
        assert ws.receive_json()["type"] == "connected"

        with (
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)),
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.ws1"])),
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            r = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
            assert r.status_code == 200

        evt1 = ws.receive_json()
        evt2 = ws.receive_json()
        assert evt1["type"] == "message_received"
        assert evt1["data"]["contact"]["display_name"] == "Rashed"
        assert evt1["data"]["message"]["content"] == "ভাই দোকান কয়টা পর্যন্ত খোলা?"
        assert evt2["type"] == "message_sent"
        assert evt2["data"]["message"]["sender_type"] == "ai"
        assert evt2["data"]["message"]["content"] == "রাত ১০টা পর্যন্ত খোলা থাকে।"

        contact_id = evt1["data"]["contact"]["id"]
        with patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.human1"])):
            manual = client.post(f"/api/contacts/{contact_id}/send", json={"text": "আসুন ভাই, স্বাগতম!", "pause_ai": True})
            assert manual.status_code == 200

        evt3 = ws.receive_json()
        evt4 = ws.receive_json()
        assert evt3["type"] == "handoff_triggered"
        assert evt3["data"]["ai_paused"] == 1
        assert evt4["type"] == "message_sent"
        assert evt4["data"]["message"]["sender_type"] == "human"


def test_websocket_broadcasts_handoff_and_lead_capture_events(tmp_path: Path) -> None:
    """Auto-handoff and captured orders broadcast real-time alerts to connected WebSocket clients."""
    app = create_app(db_path=tmp_path / "ws_events.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    client.put(
        "/api/settings",
        json={
            "meta_app_secret": "ws_secret_2",
            "whatsapp_phone_number_id": "111222",
            "whatsapp_access_token": "EAA_WS",
            "debounce_seconds": "0",
            "auto_handoff_enabled": "true",
            "lead_capture_enabled": "true",
        },
    )

    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "8801799887766", "profile": {"name": "Nabil"}}],
                            "messages": [
                                {
                                    "from": "8801799887766",
                                    "id": "wamid.ws.ho1",
                                    "type": "text",
                                    "text": {"body": "অর্ডার কনফার্ম করুন 01799887766 ঠিকানা: মিরপুর ঢাকা, তবে আমি একজন মানুষের সাথে কথা বলতে চাই"},
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    raw_bytes = json.dumps(wa_payload).encode("utf-8")
    sig = _sign(raw_bytes, "ws_secret_2")

    with client.websocket_connect("/ws/inbox") as ws:
        assert ws.receive_json()["type"] == "connected"

        with (
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out.ack1"])),
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            r = client.post("/webhook", content=raw_bytes, headers={"X-Hub-Signature-256": sig})
            assert r.status_code == 200

        events = [ws.receive_json() for _ in range(4)]
        types = [e["type"] for e in events]
        assert "message_received" in types
        assert "lead_captured" in types
        assert "handoff_triggered" in types
        assert "message_sent" in types


def _make_minimal_text_pdf(text: str) -> bytes:
    """Build a valid single-page PDF 1.4 with selectable ASCII text for pypdf testing."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET\n".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"endstream\nendobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(buf)


def test_kb_csv_and_pdf_catalog_import_and_deduplication(tmp_path: Path) -> None:
    """Dashboard supports CSV template download, CSV & PDF catalog bulk import, duplicate skipping, and type guards."""
    app = create_app(db_path=tmp_path / "kb_import.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})

    tpl = client.get("/api/kb/template.csv")
    assert tpl.status_code == 200
    assert "text/csv" in tpl.headers["content-type"]
    assert "Samsung A52 Original Display" in tpl.content.decode("utf-8-sig")

    csv_bytes = (
        "\ufefftitle,category,keywords,price,warranty,content\n"
        "iPhone 13 Original Display,Pricing,iphone 13 display,7500 BDT,6 Months,অরিজিনাল ডিসপ্লে ১ ঘণ্টায় পরিবর্তন।\n"
        "Charging Port Repair,Service,,800 BDT,1 Month,সব মডেলের চার্জিং পোর্ট রিপেয়ার করা হয়।\n"
    ).encode("utf-8")

    r1 = client.post(
        "/api/kb/import",
        files={"file": ("catalog.csv", csv_bytes, "text/csv")},
        data={"category": "Shop Catalog", "skip_duplicates": "true"},
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["ok"] is True
    assert body1["imported"] == 2
    assert body1["skipped"] == 0

    # Re-uploading same CSV with skip_duplicates=true skips both
    r_dup = client.post(
        "/api/kb/import",
        files={"file": ("catalog.csv", csv_bytes, "text/csv")},
        data={"category": "Shop Catalog", "skip_duplicates": "true"},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["imported"] == 0
    assert r_dup.json()["skipped"] == 2

    # Upload real text PDF catalog
    pdf_bytes = _make_minimal_text_pdf("Samsung S23 Ultra OLED Display Replacement Price 14500 BDT Warranty 6 Months")
    r_pdf = client.post(
        "/api/kb/import",
        files={"file": ("price_list.pdf", pdf_bytes, "application/pdf")},
        data={"category": "PDF Catalog", "skip_duplicates": "true"},
    )
    assert r_pdf.status_code == 200
    assert r_pdf.json()["imported"] == 1

    # Unsupported file extension rejected
    r_bad = client.post(
        "/api/kb/import",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
    )
    assert r_bad.status_code == 400

    kb_entries = client.get("/api/kb").json()
    assert len(kb_entries) == 3
    iphone_row = [k for k in kb_entries if k["title"] == "iPhone 13 Original Display"][0]
    assert "7500 BDT" in iphone_row["content"]
    assert "6 Months" in iphone_row["content"]
    pdf_row = [k for k in kb_entries if k["title"].startswith("price_list")][0]
    assert "14500 BDT" in pdf_row["content"]
    assert pdf_row["keywords"] != ""


def test_business_hours_evaluator_modes_timezones_and_overnight(tmp_path: Path) -> None:
    """Business hours evaluator handles Asia/Dhaka open/closed, Friday off-day, overnight shifts, and all 3 AI modes."""
    from datetime import datetime, timezone
    from app.business_hours import evaluate_business_hours

    base_settings = {
        "business_hours_enabled": "true",
        "business_hours_timezone": "Asia/Dhaka",
        "business_hours_days": "sat,sun,mon,tue,wed,thu",
        "business_hours_start": "09:00",
        "business_hours_end": "21:00",
        "business_hours_mode": "office_hours_ai",
        "after_hours_message": "এখন অফিস বন্ধ, আগামীকাল যোগাযোগ করব।",
    }

    # Tuesday 14:00 Asia/Dhaka (08:00 UTC) -> OPEN
    tue_open = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)
    d_open = evaluate_business_hours(base_settings, now_utc=tue_open)
    assert d_open.is_open is True
    assert d_open.action == "run_ai"

    # Tuesday 22:30 Asia/Dhaka (16:30 UTC) -> CLOSED -> send_away_message
    tue_closed = datetime(2026, 12, 29, 16, 30, tzinfo=timezone.utc)
    d_closed = evaluate_business_hours(base_settings, now_utc=tue_closed)
    assert d_closed.is_open is False
    assert d_closed.action == "send_away_message"
    assert "অফিস বন্ধ" in d_closed.away_message

    # Friday 12:00 Asia/Dhaka (06:00 UTC) -> CLOSED (Friday not in open days)
    fri_noon = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    d_fri = evaluate_business_hours(base_settings, now_utc=fri_noon)
    assert d_fri.is_open is False

    # after_hours_ai mode: OPEN pauses AI silently; CLOSED runs AI
    after_mode = dict(base_settings, business_hours_mode="after_hours_ai")
    assert evaluate_business_hours(after_mode, now_utc=tue_open).action == "pause_silent"
    assert evaluate_business_hours(after_mode, now_utc=tue_closed).action == "run_ai"

    # always_ai_with_notice mode: CLOSED runs AI with prompt_note
    notice_mode = dict(base_settings, business_hours_mode="always_ai_with_notice")
    d_notice = evaluate_business_hours(notice_mode, now_utc=tue_closed)
    assert d_notice.action == "run_ai"
    assert "IMPORTANT OFFICE HOURS NOTICE" in d_notice.prompt_note

    # Overnight shift 22:00 -> 06:00: 01:00 Wed Asia/Dhaka (19:00 Tue UTC) belongs to Tue shift -> OPEN
    overnight = dict(base_settings, business_hours_start="22:00", business_hours_end="06:00")
    wed_1am_dhaka = datetime(2026, 12, 29, 19, 0, tzinfo=timezone.utc)
    assert evaluate_business_hours(overnight, now_utc=wed_1am_dhaka).is_open is True

    # API /api/schedule/status & /api/stats expose schedule_status
    app = create_app(db_path=tmp_path / "sched_api.db")
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "nadim", "password": "StrongPassword123!"})
    st = client.get("/api/schedule/status")
    assert st.status_code == 200
    assert st.json()["timezone"] == "Asia/Dhaka"
    stats = client.get("/api/stats").json()
    assert "schedule_status" in stats


def test_business_hours_pipeline_enforcement_and_away_reply(tmp_path: Path) -> None:
    """dispatch_ai_reply enforces pause_silent, send_away_message, and prompt_note injection."""
    from app.business_hours import ScheduleDecision

    db = Database(db_path=tmp_path / "sched_pipe.db")
    db.update_settings(
        {
            "whatsapp_phone_number_id": "111",
            "whatsapp_access_token": "EAA_WA",
            "business_hours_enabled": "true",
        }
    )
    contact = db.upsert_contact("whatsapp", "8801711223344", "Tariq")

    async def _run() -> None:
        # 1) pause_silent -> skips LLM & Meta
        silent_dec = ScheduleDecision(True, True, "after_hours_ai", "pause_silent", reason="Office is OPEN")
        with (
            patch("app.business_hours.evaluate_business_hours", return_value=silent_dec),
            patch("app.llm_client.generate_ai_reply", new=AsyncMock()) as mock_llm,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock()) as mock_wa,
        ):
            await dispatch_ai_reply(db, contact["id"], InboundMessage("whatsapp", "8801711223344", "Tariq", "w.s1", "হ্যালো"))
            assert mock_llm.await_count == 0
            assert mock_wa.await_count == 0
        assert any(l["event_type"] == "schedule_paused" for l in db.list_webhook_logs(limit=5))

        # 2) send_away_message -> sends away message without calling LLM
        away_dec = ScheduleDecision(
            True, False, "office_hours_ai", "send_away_message",
            away_message="অফিস এখন বন্ধ, সকাল ৯টায় খুলবে।",
            reason="Office is CLOSED",
        )
        with (
            patch("app.business_hours.evaluate_business_hours", return_value=away_dec),
            patch("app.llm_client.generate_ai_reply", new=AsyncMock()) as mock_llm2,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.away.1"])) as mock_wa2,
        ):
            await dispatch_ai_reply(db, contact["id"], InboundMessage("whatsapp", "8801711223344", "Tariq", "w.s2", "দাম কত?"))
            assert mock_llm2.await_count == 0
            assert mock_wa2.await_count == 1
            assert mock_wa2.await_args.kwargs["text"] == "অফিস এখন বন্ধ, সকাল ৯টায় খুলবে।"
        assert any(l["event_type"] == "after_hours_away" for l in db.list_webhook_logs(limit=5))

        # 3) always_ai_with_notice -> calls LLM with off-hours prompt_note appended
        notice_dec = ScheduleDecision(
            True, False, "always_ai_with_notice", "run_ai",
            prompt_note="IMPORTANT OFFICE HOURS NOTICE: Shop is currently CLOSED.",
            reason="Office is CLOSED",
        )
        fake_llm = LLMResult(reply_text="দাম ২,৫০০ টাকা। এখন দোকান বন্ধ, কাল সকাল ৯টায় যোগাযোগ করব।", tokens_used=60, latency_ms=100, matched_kb_titles=[])
        with (
            patch("app.business_hours.evaluate_business_hours", return_value=notice_dec),
            patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fake_llm)) as mock_llm3,
            patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.notice.1"])) as mock_wa3,
            patch("app.meta_client.mark_whatsapp_read", new=AsyncMock()),
        ):
            await dispatch_ai_reply(db, contact["id"], InboundMessage("whatsapp", "8801711223344", "Tariq", "w.s3", "দাম কত?"))
            assert mock_llm3.await_count == 1
            assert "IMPORTANT OFFICE HOURS NOTICE" in mock_llm3.await_args.kwargs["settings"]["system_prompt"]
            assert mock_wa3.await_count == 1

    asyncio.run(_run())
