"""Pytest suite for Interactive Model Test Chat (/api/model-chat & /api/model-chat/targets)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.llm_client import LLMResult
from app.main import create_app


def _setup_admin_and_agent(tmp_path):
    app = create_app(db_path=tmp_path / "model_chat.db")
    admin_client = TestClient(app)
    r = admin_client.post("/api/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r.status_code == 200

    r_staff = admin_client.post(
        "/api/users",
        json={
            "username": "agent1",
            "password": "AgentPass123!",
            "role": "agent",
            "display_name": "Support Agent",
        },
    )
    assert r_staff.status_code == 201

    agent_client = TestClient(app)
    r_login = agent_client.post("/api/auth/login", json={"username": "agent1", "password": "AgentPass123!"})
    assert r_login.status_code == 200
    return app, admin_client, agent_client


def test_model_chat_targets_and_rbac(tmp_path):
    app, admin_client, agent_client = _setup_admin_and_agent(tmp_path)

    # Agent cannot access admin-only model test chat endpoints
    assert agent_client.get("/api/model-chat/targets").status_code == 403
    assert agent_client.post("/api/model-chat", json={"message": "hi"}).status_code == 403

    # Configure primary, fallback, and vision endpoints
    r_put = admin_client.put(
        "/api/settings",
        json={
            "llm_base_url": "https://freellm.example/v1",
            "llm_model": "free-text-1",
            "llm_fallback_enabled": "true",
            "llm_fallback_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "llm_fallback_model": "gemini-2.5-flash",
            "llm_vision_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "llm_vision_model": "gemini-2.5-flash",
        },
    )
    assert r_put.status_code == 200

    res = admin_client.get("/api/model-chat/targets")
    assert res.status_code == 200
    targets = {t["id"]: t for t in res.json()["targets"]}
    assert targets["auto"]["configured"] is True
    assert targets["primary"]["model"] == "free-text-1"
    assert targets["fallback"]["configured"] is True
    assert targets["fallback"]["model"] == "gemini-2.5-flash"
    assert targets["vision"]["configured"] is True
    assert targets["video"]["configured"] is False


def test_model_chat_multi_turn_and_target_isolation(tmp_path):
    app, admin_client, _ = _setup_admin_and_agent(tmp_path)

    admin_client.put(
        "/api/settings",
        json={
            "llm_base_url": "https://freellm.example/v1",
            "llm_model": "free-text-1",
            "llm_fallback_enabled": "true",
            "llm_fallback_base_url": "https://gemini.example/v1",
            "llm_fallback_model": "gemini-2.5-flash",
        },
    )
    admin_client.post(
        "/api/kb",
        json={
            "title": "Delivery Charge",
            "category": "Shipping",
            "keywords": "delivery, charge",
            "content": "Inside Dhaka 60 BDT.",
            "enabled": True,
        },
    )

    captured_calls: list[dict] = []

    async def fake_generate_ai_reply(**kwargs):
        captured_calls.append(kwargs)
        return LLMResult(
            reply_text="OK from model",
            tokens_used=42,
            latency_ms=180,
            matched_kb_titles=["Delivery Charge"] if kwargs["kb_entries"] else [],
            provider_used="primary",
            model_used=kwargs["settings"]["llm_model"],
            route_used="text",
        )

    with patch("app.llm_client.generate_ai_reply", new=AsyncMock(side_effect=fake_generate_ai_reply)):
        # 1. Multi-turn chat with auto target and KB enabled
        r1 = admin_client.post(
            "/api/model-chat",
            json={
                "message": "What is the delivery charge?",
                "history": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi! How can I help?"},
                ],
                "target": "auto",
                "use_kb": True,
                "use_system_prompt": True,
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["ok"] is True
        assert d1["reply"] == "OK from model"
        assert d1["model_used"] == "free-text-1"
        assert d1["latency_ms"] == 180
        assert d1["tokens_used"] == 42
        assert d1["matched_kb"] == ["Delivery Charge"]
        assert len(captured_calls[0]["history"]) == 2
        assert captured_calls[0]["history"][0]["direction"] == "inbound"
        assert captured_calls[0]["history"][1]["direction"] == "outbound"

        # 2. Targeted fallback test isolates fallback endpoint & disables KB/system prompt
        r2 = admin_client.post(
            "/api/model-chat",
            json={
                "message": "Ping",
                "history": [],
                "target": "fallback",
                "use_kb": False,
                "use_system_prompt": False,
            },
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["model_used"] == "gemini-2.5-flash"
        assert d2["matched_kb"] == []
        call2 = captured_calls[1]
        assert call2["settings"]["llm_base_url"] == "https://gemini.example/v1"
        assert call2["settings"]["llm_fallback_enabled"] == "false"
        assert call2["kb_entries"] == []

    # 3. Unconfigured target returns 400
    r3 = admin_client.post(
        "/api/model-chat",
        json={"message": "Test video", "target": "video"},
    )
    assert r3.status_code == 400
    assert "not configured" in r3.json()["detail"].lower()

    # 4. Upstream error returns 502 with error detail
    with patch("app.llm_client.generate_ai_reply", new=AsyncMock(side_effect=RuntimeError("HTTP 401: Invalid API Key"))):
        r4 = admin_client.post(
            "/api/model-chat",
            json={"message": "Ping", "target": "primary"},
        )
        assert r4.status_code == 502
        assert "Invalid API Key" in r4.json()["detail"]
