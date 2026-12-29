"""Tests for Step 16 (v1.16.0): Smart LLM Provider Presets, Auto-URL Normalization, Error Sanitization & Parallel Health Check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm_client
from app.main import create_app


def _setup_admin_and_agent(tmp_path: Path) -> tuple[TestClient, TestClient]:
    app = create_app(db_path=tmp_path / "test_step16.db")
    admin_client = TestClient(app)
    resp = admin_client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert resp.status_code == 200

    # Create an Agent user for RBAC checks
    create_resp = admin_client.post(
        "/api/users",
        json={"username": "agent1", "password": "AgentPassword123!", "role": "agent"},
    )
    assert create_resp.status_code == 201

    agent_client = TestClient(app)
    login_resp = agent_client.post(
        "/api/auth/login",
        json={"username": "agent1", "password": "AgentPassword123!"},
    )
    assert login_resp.status_code == 200
    return admin_client, agent_client


def test_normalize_endpoint_auto_fixes_common_provider_urls() -> None:
    # Google Gemini native /v1beta or /models/... URLs auto-normalized to OpenAI-compatible path
    assert (
        llm_client._normalize_endpoint("https://generativelanguage.googleapis.com/v1beta")
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        )
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint("https://generativelanguage.googleapis.com/v1beta/openai/")
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    # Groq, OpenAI, OpenRouter, DeepSeek bare domains
    assert (
        llm_client._normalize_endpoint("https://api.groq.com")
        == "https://api.groq.com/openai/v1/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint("https://api.openai.com")
        == "https://api.openai.com/v1/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint("https://openrouter.ai/api")
        == "https://openrouter.ai/api/v1/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint("https://api.deepseek.com")
        == "https://api.deepseek.com/v1/chat/completions"
    )
    # Custom / FreeLLMAPI URLs preserved cleanly
    assert (
        llm_client._normalize_endpoint("http://127.0.0.1:8000/v1")
        == "http://127.0.0.1:8000/v1/chat/completions"
    )
    assert (
        llm_client._normalize_endpoint("https://my-proxy.example.com/v1/chat/completions")
        == "https://my-proxy.example.com/v1/chat/completions"
    )


def test_sanitize_http_error_handles_html_and_json() -> None:
    google_404_html = (
        "<!DOCTYPE html><html lang=en><meta charset=utf-8>"
        "<title>Error 404 (Not Found)!!1</title><style>*{margin:0}</style></html>"
    )
    msg = llm_client._sanitize_http_error(
        404,
        google_404_html,
        "https://generativelanguage.googleapis.com/v1beta/chat/completions",
    )
    assert "<!DOCTYPE" not in msg
    assert "Error 404 (Not Found)!!1" in msg
    assert "v1beta/openai" in msg

    json_err = '{"error": {"message": "Invalid API key provided", "type": "invalid_request_error"}}'
    msg_json = llm_client._sanitize_http_error(401, json_err, "https://api.openai.com/v1/chat/completions")
    assert msg_json == "HTTP 401: Invalid API key provided"


def test_llm_presets_endpoint_and_rbac(tmp_path: Path) -> None:
    admin_client, agent_client = _setup_admin_and_agent(tmp_path)

    resp = admin_client.get("/api/llm/presets")
    assert resp.status_code == 200
    presets = resp.json()["presets"]
    ids = {p["id"] for p in presets}
    assert {"gemini", "groq", "openrouter", "deepseek", "openai", "custom"}.issubset(ids)

    gemini = next(p for p in presets if p["id"] == "gemini")
    assert gemini["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai"

    # Agent must be blocked
    agent_resp = agent_client.get("/api/llm/presets")
    assert agent_resp.status_code == 403


def test_parallel_llm_health_check_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    admin_client, agent_client = _setup_admin_and_agent(tmp_path)

    # Configure primary (will succeed), fallback (will fail with 401), leave vision/video unconfigured
    save_resp = admin_client.put(
        "/api/settings",
        json={
            "llm_base_url": "https://generativelanguage.googleapis.com/v1beta",
            "llm_model": "gemini-2.5-flash",
            "llm_api_key": "fake-primary-key",
            "llm_fallback_enabled": "true",
            "llm_fallback_base_url": "https://api.groq.com",
            "llm_fallback_model": "llama-3.3-70b-versatile",
            "llm_fallback_api_key": "bad-key",
        },
    )
    assert save_resp.status_code == 200

    # Verify /api/model-chat/targets includes normalized resolved_endpoint
    targets_resp = admin_client.get("/api/model-chat/targets")
    assert targets_resp.status_code == 200
    primary_target = next(t for t in targets_resp.json()["targets"] if t["id"] == "primary")
    assert (
        primary_target["resolved_endpoint"]
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )

    async def fake_post(self: httpx.AsyncClient, url: str, **kwargs: Any) -> httpx.Response:
        req = httpx.Request("POST", url)
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "OK"}}],
                    "usage": {"total_tokens": 9},
                },
                request=req,
            )
        return httpx.Response(
            401,
            json={"error": {"message": "Invalid API Key"}},
            request=req,
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # Run full parallel health check
    hc_resp = admin_client.post("/api/llm/health-check", json={})
    assert hc_resp.status_code == 200
    data = hc_resp.json()
    by_id = {r["id"]: r for r in data["results"]}

    assert by_id["primary"]["status"] == "ok"
    assert by_id["primary"]["tokens_used"] == 9
    assert (
        by_id["primary"]["resolved_endpoint"]
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert by_id["fallback"]["status"] == "error"
    assert "Invalid API Key" in by_id["fallback"]["error"]
    assert by_id["vision"]["status"] == "unconfigured"
    assert data["summary"]["configured"] == 2
    assert data["summary"]["healthy"] == 1
    assert data["summary"]["failed"] == 1

    # Filtered target health check
    filtered_resp = admin_client.post("/api/llm/health-check", json={"targets": ["primary"]})
    assert filtered_resp.status_code == 200
    assert len(filtered_resp.json()["results"]) == 1
    assert filtered_resp.json()["results"][0]["id"] == "primary"

    # Agent must be blocked
    agent_hc = agent_client.post("/api/llm/health-check", json={})
    assert agent_hc.status_code == 403
