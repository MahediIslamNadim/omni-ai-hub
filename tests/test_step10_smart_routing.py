"""Tests for Step 10: Smart Model Routing (Text vs Vision / Audio-Whisper / Video) & Quota Saver."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm_client, meta_client, processor
from app.database import Database
from app.main import create_app
from app.security import SECRET_MASK


def _base_smart_settings(**overrides: str) -> dict[str, str]:
    settings = {
        "business_name": "Mobile Doctor",
        "system_prompt": "Reply politely in Bengali or English.",
        "llm_base_url": "https://text.example.com/v1",
        "llm_model": "llama-3.3-70b-versatile",
        "llm_api_key": "text-secret-key",
        "llm_temperature": "0.2",
        "llm_max_tokens": "256",
        "llm_timeout_seconds": "10",
        "llm_fallback_enabled": "false",
        "llm_fallback_base_url": "",
        "llm_fallback_model": "",
        "llm_fallback_api_key": "",
        "smart_routing_enabled": "true",
        "llm_vision_base_url": "https://vision.example.com/v1",
        "llm_vision_model": "gemini-2.5-flash",
        "llm_vision_api_key": "vision-secret-key",
        "llm_audio_mode": "stt_to_text",
        "llm_audio_base_url": "https://whisper.example.com/v1",
        "llm_audio_model": "whisper-large-v3-turbo",
        "llm_audio_api_key": "audio-secret-key",
        "llm_video_base_url": "https://video.example.com/v1",
        "llm_video_model": "gemini-2.5-flash-video",
        "llm_video_api_key": "video-secret-key",
    }
    settings.update(overrides)
    return settings


def test_smart_routing_text_only_uses_primary_text_model() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "llama-3.3-70b-versatile"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "আমাদের সার্ভিস চার্জ ৩০০ টাকা।"}}],
                "usage": {"total_tokens": 42},
            },
        )

    async def _run() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(),
                kb_entries=[],
                history=[],
                user_message="সার্ভিস চার্জ কত?",
                http_client=client,
            )

    res = asyncio.run(_run())
    assert calls == ["https://text.example.com/v1/chat/completions"]
    assert res.route_used == "text"
    assert res.provider_used == "primary"
    assert res.model_used == "llama-3.3-70b-versatile"


def test_smart_routing_image_routes_to_vision_model() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append((str(request.url), body["model"]))
        assert request.headers.get("Authorization") == "Bearer vision-secret-key"
        user_msg = body["messages"][-1]["content"]
        assert isinstance(user_msg, list)
        assert any(p.get("type") == "image_url" for p in user_msg)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ছবিতে ফোনের ডিসপ্লে ফাটা দেখা যাচ্ছে।"}}],
                "usage": {"total_tokens": 88},
            },
        )

    async def _run() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(),
                kb_entries=[],
                history=[],
                user_message="এটা ঠিক করতে কত লাগবে?",
                media_items=[{"kind": "image", "mime_type": "image/jpeg", "data_bytes": b"\xff\xd8\xff\xe0img"}],
                http_client=client,
            )

    res = asyncio.run(_run())
    assert calls == [("https://vision.example.com/v1/chat/completions", "gemini-2.5-flash")]
    assert res.route_used == "vision"
    assert res.provider_used == "primary"
    assert res.model_used == "gemini-2.5-flash"


def test_smart_routing_voice_whisper_stt_then_text_model_with_kb_match() -> None:
    calls: list[str] = []
    captured_text_payload: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.endswith("/audio/transcriptions"):
            assert request.headers.get("Authorization") == "Bearer audio-secret-key"
            return httpx.Response(200, json={"text": "আইফোন ব্যাটারি চেঞ্জ করতে কত টাকা লাগবে?"})
        if url.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            captured_text_payload.update(body)
            # Ensure audio bytes were NOT sent to the text model
            last_content = body["messages"][-1]["content"]
            assert isinstance(last_content, str)
            assert "[Voice Note Transcript]: আইফোন ব্যাটারি চেঞ্জ করতে কত টাকা লাগবে?" in last_content
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "আইফোন ব্যাটারি রিপ্লেসমেন্ট ২,৫০০ টাকা।"}}],
                    "usage": {"total_tokens": 64},
                },
            )
        return httpx.Response(404)

    kb = [
        {
            "title": "iPhone Battery Replacement",
            "category": "Pricing",
            "keywords": "আইফোন, ব্যাটারি, battery",
            "content": "iPhone battery replacement costs 2500 BDT with 6 months warranty.",
        },
        {
            "title": "Store Address",
            "category": "Info",
            "keywords": "location, address",
            "content": "Kadamchal Bazar.",
        },
    ]

    async def _run() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(llm_audio_mode="stt_to_text"),
                kb_entries=kb,
                history=[],
                user_message="",
                media_items=[{"kind": "audio", "mime_type": "audio/ogg", "data_bytes": b"OggS\x00\x02voice"}],
                http_client=client,
            )

    res = asyncio.run(_run())
    assert calls == [
        "https://whisper.example.com/v1/audio/transcriptions",
        "https://text.example.com/v1/chat/completions",
    ]
    assert res.route_used == "audio_stt"
    assert res.model_used == "llama-3.3-70b-versatile"
    assert res.transcript == "আইফোন ব্যাটারি চেঞ্জ করতে কত টাকা লাগবে?"
    assert "iPhone Battery Replacement" in res.matched_kb_titles
    assert "2500 BDT" in captured_text_payload["messages"][0]["content"]


def test_smart_routing_voice_direct_audio_mode() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append((str(request.url), body["model"]))
        user_msg = body["messages"][-1]["content"]
        assert isinstance(user_msg, list)
        assert any(p.get("type") == "input_audio" for p in user_msg)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ভয়েস নোট শুনেছি, সাহায্য করছি।"}}],
                "usage": {"total_tokens": 55},
            },
        )

    async def _run() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(
                    llm_audio_mode="direct_audio",
                    llm_audio_base_url="https://audio-llm.example.com/v1",
                    llm_audio_model="gemini-2.5-flash-audio",
                ),
                kb_entries=[],
                history=[],
                user_message="",
                media_items=[{"kind": "audio", "mime_type": "audio/ogg", "data_bytes": b"OggSaudio"}],
                http_client=client,
            )

    res = asyncio.run(_run())
    assert calls == [("https://audio-llm.example.com/v1/chat/completions", "gemini-2.5-flash-audio")]
    assert res.route_used == "audio_direct"
    assert res.model_used == "gemini-2.5-flash-audio"


def test_smart_routing_video_extraction_and_routing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "8801711000001", "profile": {"name": "Rahim"}}],
                            "messages": [
                                {
                                    "id": "wamid.vid1",
                                    "from": "8801711000001",
                                    "type": "video",
                                    "video": {
                                        "id": "vid-media-123",
                                        "mime_type": "video/mp4",
                                        "caption": "ফোন চালু হচ্ছে না, ভিডিও দেখুন",
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    fb_payload = {
        "object": "page",
        "entry": [
            {
                "id": "page-1",
                "messaging": [
                    {
                        "sender": {"id": "psid-999"},
                        "message": {
                            "mid": "m_vid_1",
                            "attachments": [
                                {"type": "video", "payload": {"url": "https://cdn.fb.example/clip.mp4"}}
                            ],
                        },
                    }
                ],
            }
        ],
    }

    wa_msgs = processor.extract_meta_messages(wa_payload)
    fb_msgs = processor.extract_meta_messages(fb_payload)
    assert len(wa_msgs) == 1
    assert wa_msgs[0].attachments[0].kind == "video"
    assert wa_msgs[0].attachments[0].media_id == "vid-media-123"
    assert processor._format_stored_content(wa_msgs[0]).startswith("[Video] ")
    assert len(fb_msgs) == 1
    assert fb_msgs[0].attachments[0].kind == "video"
    assert fb_msgs[0].attachments[0].url == "https://cdn.fb.example/clip.mp4"

    # Verify video routes to dedicated video endpoint with video_url data URI
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "gemini-2.5-flash-video"
        parts = body["messages"][-1]["content"]
        assert any(p.get("type") == "video_url" and p["video_url"]["url"].startswith("data:video/mp4;base64,") for p in parts)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ভিডিওতে দেখা যাচ্ছে পাওয়ার আইসি সমস্যা হতে পারে।"}}],
                "usage": {"total_tokens": 120},
            },
        )

    async def _run_video() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(),
                kb_entries=[],
                history=[],
                user_message=wa_msgs[0].text,
                media_items=[{"kind": "video", "mime_type": "video/mp4", "data_bytes": b"\x00\x00\x00\x18ftypmp42"}],
                http_client=client,
            )

    res = asyncio.run(_run_video())
    assert calls == ["https://video.example.com/v1/chat/completions"]
    assert res.route_used == "video"
    assert res.model_used == "gemini-2.5-flash-video"

    # Verify video download respects multimodal_video_max_mb
    captured_max_bytes: list[int] = []

    async def fake_download_wa(media_id: str, access_token: str, fallback_mime: str, max_bytes: int) -> tuple[bytes, str]:
        captured_max_bytes.append(max_bytes)
        return b"video-bytes", "video/mp4"

    monkeypatch.setattr(meta_client, "download_whatsapp_media", fake_download_wa)
    db = Database(tmp_path / "video_test.db")
    downloaded = asyncio.run(
        processor._download_inbound_media(
            db,
            wa_msgs[0],
            {"multimodal_enabled": "true", "multimodal_max_mb": "5", "multimodal_video_max_mb": "12", "whatsapp_access_token": "tok"},
        )
    )
    assert len(downloaded) == 1
    assert downloaded[0]["kind"] == "video"
    assert captured_max_bytes == [12 * 1024 * 1024]


def test_smart_routing_failover_when_vision_hits_quota_429() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.startswith("https://vision.example.com"):
            return httpx.Response(429, text="quota exceeded")
        if url.startswith("https://text.example.com"):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "প্রাইমারি ফলব্যাক থেকে উত্তর দেওয়া হয়েছে।"}}],
                    "usage": {"total_tokens": 50},
                },
            )
        return httpx.Response(500)

    async def _run() -> llm_client.LLMResult:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await llm_client.generate_ai_reply(
                settings=_base_smart_settings(),
                kb_entries=[],
                history=[],
                user_message="ছবি দেখুন",
                media_items=[{"kind": "image", "mime_type": "image/jpeg", "data_bytes": b"img"}],
                http_client=client,
            )

    res = asyncio.run(_run())
    assert any(u.startswith("https://vision.example.com") for u in calls)
    assert any(u.startswith("https://text.example.com") for u in calls)
    assert res.provider_used == "fallback"
    assert res.route_used == "vision"
    assert "429" in res.fallback_reason


def test_smart_routing_settings_encryption_masking_and_test_llm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(db_path=tmp_path / "smart_api.db")
    client = TestClient(app)

    assert client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"}).status_code == 200

    res = client.put(
        "/api/settings",
        json={
            "smart_routing_enabled": "true",
            "llm_vision_base_url": "https://vision.example.com/v1",
            "llm_vision_model": "gemini-2.5-flash",
            "llm_vision_api_key": "vis-top-secret",
            "llm_audio_mode": "stt_to_text",
            "llm_audio_base_url": "https://api.groq.com/openai/v1",
            "llm_audio_model": "whisper-large-v3-turbo",
            "llm_audio_api_key": "aud-top-secret",
            "llm_video_base_url": "https://video.example.com/v1",
            "llm_video_model": "gemini-2.5-flash",
            "llm_video_api_key": "vid-top-secret",
            "multimodal_video_max_mb": "18",
        },
    )
    assert res.status_code == 200
    masked = client.get("/api/settings").json()
    assert masked["smart_routing_enabled"] == "true"
    assert masked["llm_vision_api_key"] == SECRET_MASK
    assert masked["llm_audio_api_key"] == SECRET_MASK
    assert masked["llm_video_api_key"] == SECRET_MASK
    assert masked["multimodal_video_max_mb"] == "18"

    unmasked = app.state.db.get_all_settings(masked=False)
    assert unmasked["llm_vision_api_key"] == "vis-top-secret"
    assert unmasked["llm_audio_api_key"] == "aud-top-secret"
    assert unmasked["llm_video_api_key"] == "vid-top-secret"

    async def fake_generate(**kwargs: Any) -> llm_client.LLMResult:
        return llm_client.LLMResult(
            reply_text="টেস্ট সফল",
            tokens_used=25,
            latency_ms=40,
            matched_kb_titles=[],
            provider_used="primary",
            model_used="llama-3.3-70b-versatile",
            route_used="text",
        )

    monkeypatch.setattr(llm_client, "generate_ai_reply", fake_generate)
    test_res = client.post("/api/test-llm", json={"message": "হ্যালো"})
    assert test_res.status_code == 200
    body = test_res.json()
    assert body["ok"] is True
    assert body["route_used"] == "text"
