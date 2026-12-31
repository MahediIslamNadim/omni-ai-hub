"""Tests for v2.27.0 — LLM Provider Circuit-Breaker, Deprecated-Model Guard & 2026 Presets."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import __version__, health_doctor, llm_client, model_registry
from app.database import Database
from app.main import create_app


def _make_app(tmp_path: Path):
    app = create_app(db_path=tmp_path / "test_v227.db")
    db = app.state.db
    client = TestClient(app)
    res = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "strongpassword123"},
    )
    assert res.status_code == 200
    return db, client


def test_version_and_refreshed_2026_presets():
    assert __version__.startswith("2.26.")
    by_id = {p["id"]: p for p in llm_client.LLM_PROVIDER_PRESETS}
    assert "gemini" in by_id
    assert by_id["gemini"]["models"]["primary"] == "gemini-3.5-flash-lite"
    assert "groq" in by_id
    assert by_id["groq"]["models"]["primary"] == "openai/gpt-oss-120b"
    assert by_id["groq"]["models"]["fallback"] == "llama-3.1-8b-instant"
    assert "grok" in by_id
    assert by_id["grok"]["base_url"] == "https://api.grok.com/v1"
    assert by_id["grok"]["models"]["primary"] == "grok-4.7"
    assert by_id["openrouter"]["models"]["primary"] == "openrouter/free"
    for pid in ("gemini", "groq", "grok", "openrouter", "deepseek", "openai"):
        assert by_id[pid].get("api_key_url", "").startswith("https://")


def test_deprecated_model_detection_and_settings_audit():
    d1 = model_registry.check_model_deprecation("models/gemini-2.5-flash")
    assert d1["deprecated"] is True
    assert d1["recommended"] == "gemini-3.5-flash-lite"

    d2 = model_registry.check_model_deprecation("llama-3.3-70b-versatile")
    assert d2["deprecated"] is True
    assert d2["recommended"] == "openai/gpt-oss-120b"

    d3 = model_registry.check_model_deprecation("gemini-1.5-pro")
    assert d3["deprecated"] is True

    ok1 = model_registry.check_model_deprecation("gemini-3.5-flash-lite")
    assert ok1["deprecated"] is False

    ok2 = model_registry.check_model_deprecation("auto")
    assert ok2["deprecated"] is False

    warnings = model_registry.audit_configured_models(
        {
            "llm_model": "gemini-2.5-flash",
            "llm_fallback_enabled": "true",
            "llm_fallback_model": "llama-3.3-70b-versatile",
            "smart_routing_enabled": "false",
            "llm_vision_base_url": "https://example.com",
            "llm_vision_model": "gpt-4-vision-preview",
        }
    )
    slots = {w["slot"] for w in warnings}
    assert slots == {"primary", "fallback"}


def test_circuit_breaker_lifecycle_and_fast_failover():
    cb = model_registry.ProviderCircuitBreaker(failure_threshold=3, cooldown_seconds=60.0)
    url = "https://primary.example/v1"
    model = "gemini-3.5-flash-lite"

    assert cb.record_failure(url, model, "503 unavailable", now=100.0) == "closed"
    assert cb.record_failure(url, model, "503 unavailable", now=101.0) == "closed"
    assert cb.record_failure(url, model, "503 unavailable", now=102.0) == "open"

    # With backup -> short-circuit immediately
    skip, reason = cb.should_skip(url, model, has_backup=True, now=110.0)
    assert skip is True
    assert "fast failover" in reason

    # Without backup -> never refuse to try
    skip_no_backup, _ = cb.should_skip(url, model, has_backup=False, now=110.0)
    assert skip_no_backup is False

    # After cooldown -> half_open allows probe
    skip_after, _ = cb.should_skip(url, model, has_backup=True, now=165.0)
    assert skip_after is False
    snap = cb.snapshot(now=165.0)
    assert snap["half_open_count"] == 1
    assert snap["total_short_circuits"] == 1

    # Success closes circuit
    cb.record_success(url, model, now=166.0)
    snap2 = cb.snapshot(now=166.0)
    assert snap2["open_count"] == 0
    assert snap2["closed_count"] == 1

    assert cb.reset() == 1
    assert cb.snapshot()["targets"] == []


def test_generate_ai_reply_fast_failover_skips_open_primary():
    model_registry.llm_circuit_breaker.reset()
    primary_url = "https://primary-down.example/v1"
    fallback_url = "https://fallback-up.example/v1"

    # Trip primary circuit open
    for _ in range(3):
        model_registry.llm_circuit_breaker.record_failure(
            primary_url, "gemini-3.5-flash-lite", "HTTP 503"
        )

    mock_call = AsyncMock(return_value=("Fallback reply OK", 42))
    settings = {
        "business_name": "Test Clinic",
        "system_prompt": "Be helpful.",
        "llm_base_url": primary_url,
        "llm_model": "gemini-3.5-flash-lite",
        "llm_api_key": "k1",
        "llm_fallback_enabled": "true",
        "llm_fallback_base_url": fallback_url,
        "llm_fallback_model": "openai/gpt-oss-120b",
        "llm_fallback_api_key": "k2",
    }

    with patch.object(llm_client, "_call_openai_compatible", mock_call):
        result = asyncio.run(
            llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[],
                history=[],
                user_message="Assalamu alaikum",
            )
        )

    assert result.reply_text == "Fallback reply OK"
    assert result.provider_used == "fallback"
    assert result.model_used == "openai/gpt-oss-120b"
    assert "fast failover" in result.fallback_reason
    # Primary was skipped in 0ms, so only fallback was called once
    assert mock_call.await_count == 1
    assert mock_call.await_args.kwargs["base_url"] == fallback_url
    model_registry.llm_circuit_breaker.reset()


def test_health_doctor_and_circuit_api_endpoints(tmp_path: Path):
    model_registry.llm_circuit_breaker.reset()
    db, client = _make_app(tmp_path)
    db.update_settings(
        {
            "llm_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "llm_model": "gemini-2.5-flash",
        }
    )

    for _ in range(3):
        model_registry.llm_circuit_breaker.record_failure(
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-2.5-flash",
            "HTTP 404 model deprecated",
        )

    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks_by_id = {c["id"]: c for c in report["checks"]}
    assert checks_by_id["model_freshness"]["status"] == "warn"
    assert "gemini-3.5-flash-lite" in checks_by_id["model_freshness"]["detail"]
    assert checks_by_id["llm_circuit_breaker"]["status"] == "warn"

    res_doc = client.get("/api/intelligence/doctor?probe_bridge=false")
    assert res_doc.status_code == 200
    doc_checks = {c["id"]: c for c in res_doc.json()["checks"]}
    assert doc_checks["model_freshness"]["status"] == "warn"
    assert doc_checks["llm_circuit_breaker"]["status"] == "warn"

    res_presets = client.get("/api/llm/presets")
    assert res_presets.status_code == 200
    preset_ids = {p["id"] for p in res_presets.json()["presets"]}
    assert {"gemini", "groq", "grok", "openrouter"}.issubset(preset_ids)

    assert model_registry.llm_circuit_breaker.reset() == 1
    res_doc2 = client.get("/api/intelligence/doctor?probe_bridge=false")
    doc_checks2 = {c["id"]: c for c in res_doc2.json()["checks"]}
    assert doc_checks2["llm_circuit_breaker"]["status"] == "ok"
