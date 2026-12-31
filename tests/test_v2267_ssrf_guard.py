"""Tests for v2.26.7 — Outbound SSRF & Cloud-Metadata Protection Guard."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app import __version__, health_doctor, llm_client, security
from app.main import create_app


def test_version_bumped_to_2267():
    assert __version__.startswith("2.26.")


def test_ssrf_guard_blocks_cloud_metadata_and_dangerous_schemes():
    security.ssrf_metrics.reset()
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.170.2/v2/credentials",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://metadata.goog/computeMetadata/v1/",
        "http://[fd00:ec2::254]/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://0.0.0.0:8000/v1",
        "http://10.0.0.5:8080/v1",
        "http://192.168.1.10/v1",
        "http://172.16.0.1/v1",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "https://user:secret@api.openai.com/v1",
    ]
    for url in blocked_urls:
        ok, reason = security.validate_outbound_url(url, allow_loopback=True)
        assert ok is False, f"Expected SSRF block for {url}, got ok=True"
        assert reason

    snap = security.ssrf_metrics.snapshot()
    assert snap["blocked_count"] == len(blocked_urls)


def test_ssrf_guard_allows_public_providers_and_optional_loopback():
    for url in (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "https://api.groq.com/openai/v1/chat/completions",
        "https://api.grok.com/v1/chat/completions",
        "http://127.0.0.1:8000/v1/chat/completions",
        "http://localhost:11434/v1/chat/completions",
    ):
        ok, reason = security.validate_outbound_url(url, allow_loopback=True)
        assert ok is True, f"Expected valid URL for {url}, got blocked: {reason}"

    # When allow_loopback=False, localhost/127.0.0.1 must be blocked
    ok_lb, reason_lb = security.validate_outbound_url("http://127.0.0.1:8000/v1", allow_loopback=False)
    assert ok_lb is False
    assert "loopback" in reason_lb.lower()


def test_llm_client_blocks_ssrf_urls_before_network_call():
    res = asyncio.run(
        llm_client.fetch_available_models(
            base_url="http://169.254.169.254/latest/meta-data",
            api_key="dummy",
        )
    )
    assert res["ok"] is False
    assert "blocked" in res["error"].lower()

    with pytest.raises(RuntimeError, match="Blocked unsafe LLM endpoint URL"):
        asyncio.run(
            llm_client.generate_ai_reply(
                settings={
                    "llm_base_url": "http://metadata.google.internal/v1",
                    "llm_model": "gemini-3.5-flash-lite",
                    "llm_api_key": "dummy",
                    "reply_cache_enabled": "false",
                },
                kb_entries=[],
                history=[],
                user_message="Hello",
            )
        )


def test_health_doctor_audits_ssrf_url_guard(tmp_path: Path):
    app = create_app(db_path=tmp_path / "ssrf_doctor.db")
    db = app.state.db

    r1 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks1 = {c["id"]: c for c in r1["checks"]}
    assert "ssrf_url_guard" in checks1
    assert checks1["ssrf_url_guard"]["status"] == "ok"

    # Inject a cloud-metadata SSRF URL into fallback slot -> Doctor must FAIL it!
    db.update_settings({"llm_fallback_base_url": "http://169.254.169.254/latest/meta-data"})
    r2 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks2 = {c["id"]: c for c in r2["checks"]}
    assert checks2["ssrf_url_guard"]["status"] == "fail"
    assert "llm_fallback_base_url" in checks2["ssrf_url_guard"]["detail"]
