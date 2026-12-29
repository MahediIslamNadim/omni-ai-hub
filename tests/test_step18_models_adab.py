"""Step 18 tests: Custom preset 'auto' default, /models discovery helper, and Muslim Adab etiquette."""

import asyncio

import httpx

from app.etiquette import (
    MUSLIM_ADAB_SYSTEM_NOTE,
    contains_salam,
    ensure_salam_prefix,
    has_islamic_greeting,
    is_salam_only,
)
from app.llm_client import (
    LLM_PROVIDER_PRESETS,
    _normalize_models_endpoint,
    fetch_available_models,
)


def _make_mock_client(handler):
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport)


def test_custom_preset_defaults_to_auto():
    custom = next(p for p in LLM_PROVIDER_PRESETS if p["id"] == "custom")
    assert custom["models"]["primary"] == "auto"
    assert custom["models"]["fallback"] == "auto"


def test_normalize_models_endpoint_variants():
    assert _normalize_models_endpoint("") == ""
    assert (
        _normalize_models_endpoint("https://3001-demo.instabox.tech/v1/")
        == "https://3001-demo.instabox.tech/v1/models"
    )
    assert (
        _normalize_models_endpoint("https://generativelanguage.googleapis.com/v1beta")
        == "https://generativelanguage.googleapis.com/v1beta/openai/models"
    )
    assert (
        _normalize_models_endpoint("https://api.groq.com")
        == "https://api.groq.com/openai/v1/models"
    )
    assert (
        _normalize_models_endpoint("https://api.openai.com/v1/chat/completions")
        == "https://api.openai.com/v1/models"
    )


def test_fetch_available_models_openai_format_sorted_dedup():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "gemini-3.5-flash-lite"},
                    {"id": "auto"},
                    {"id": "gemini-3.5-flash-lite"},
                    {"id": ""},
                    {"name": "claude-haiku"},
                ]
            },
        )

    async def run():
        async with _make_mock_client(handler) as client:
            return await fetch_available_models(
                "https://3001-demo.instabox.tech/v1",
                api_key="test-secret-key",
                http_client=client,
            )

    res = asyncio.run(run())
    assert res["ok"] is True
    assert captured["url"] == "https://3001-demo.instabox.tech/v1/models"
    assert captured["auth"] == "Bearer test-secret-key"
    assert res["models"] == ["auto", "claude-haiku", "gemini-3.5-flash-lite"]


def test_fetch_available_models_list_payload():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["z-model", "a-model", "z-model"])

    async def run():
        async with _make_mock_client(handler) as client:
            return await fetch_available_models(
                "http://127.0.0.1:8000/v1",
                http_client=client,
            )

    res = asyncio.run(run())
    assert res["ok"] is True
    assert res["models"] == ["a-model", "z-model"]


def test_fetch_available_models_error_cases():
    async def run_empty():
        return await fetch_available_models("   ")

    empty_res = asyncio.run(run_empty())
    assert empty_res["ok"] is False
    assert empty_res["error"] == "Base URL is empty."

    def html_404(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            text="<!DOCTYPE html><html><head><title>Error 404 (Not Found)</title></head><body>404</body></html>",
        )

    async def run_404():
        async with _make_mock_client(html_404) as client:
            return await fetch_available_models("https://example.com/v1", http_client=client)

    res_404 = asyncio.run(run_404())
    assert res_404["ok"] is False
    assert "404" in res_404["error"]
    assert "<html>" not in res_404["error"].lower()

    def bad_json(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json-body")

    async def run_bad_json():
        async with _make_mock_client(bad_json) as client:
            return await fetch_available_models("https://example.com/v1", http_client=client)

    res_bad = asyncio.run(run_bad_json())
    assert res_bad["ok"] is False
    assert res_bad["models"] == []

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async def run_conn():
        async with _make_mock_client(boom) as client:
            return await fetch_available_models("https://example.com/v1", http_client=client)

    res_conn = asyncio.run(run_conn())
    assert res_conn["ok"] is False
    assert "Connection failed" in res_conn["error"]


def test_muslim_etiquette_helpers():
    assert "আসসালামু আলাইকুম" in MUSLIM_ADAB_SYSTEM_NOTE
    assert "ওয়ালাইকুমুস সালাম" in MUSLIM_ADAB_SYSTEM_NOTE

    # Salam detection
    assert contains_salam("আসসালামু আলাইকুম ভাই")
    assert contains_salam("Assalamu Alaikum, serial lagbe")
    assert contains_salam("salam")
    assert not contains_salam("খরচ কত টাকা?")

    # Pure Salam vs Salam + question
    assert is_salam_only("আসসালামু আলাইকুম ভাই")
    assert is_salam_only("Assalamu Alaikum")
    assert not is_salam_only("আসসালামু আলাইকুম, মুসলমানির খরচ কত?")
    assert not is_salam_only("hello price please")

    # Greeting detection
    assert has_islamic_greeting("ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ! কীভাবে সাহায্য করতে পারি?")
    assert has_islamic_greeting("Assalamu Alaikum, welcome!")
    assert not has_islamic_greeting("ধন্যবাদ আপনার মেসেজের জন্য।")

    # Safe prefixing (no duplication)
    assert ensure_salam_prefix("সালাম ভাই", "আপনার বাচ্চার বয়স কত?").startswith(
        "ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ!"
    )
    assert ensure_salam_prefix("খরচ কত?", "বিস্তারিত নিচে দেওয়া হলো।").startswith(
        "আসসালামু আলাইকুম!"
    )
    already = "আসসালামু আলাইকুম! বিস্তারিত নিচে দেওয়া হলো।"
    assert ensure_salam_prefix("সালাম", already) == already
