"""Tests for v2.26.8 — Daily LLM Token & Request Quota Budget Guard."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app import __version__, health_doctor, llm_client, quota_guard, reply_cache
from app.main import create_app


def test_version_bumped_to_2268():
    assert __version__.startswith("2.26.")


def test_quota_guard_tracks_usage_soft_warn_hard_cap_and_utc_rollover():
    guard = quota_guard.DailyQuotaGuard()
    guard.reset(now_date="2026-12-31")
    settings = {
        "llm_daily_token_budget": "1000",
        "llm_daily_request_budget": "5",
        "llm_budget_soft_warn_pct": "80",
    }

    # Initial state: OK
    d0 = guard.check_budget(settings, now_date="2026-12-31")
    assert d0.allowed is True
    assert d0.status == "ok"

    # 850 tokens (85%) -> soft_warn but still allowed
    guard.record_usage(850, provider="primary", model="gemini-3.5-flash-lite", now_date="2026-12-31")
    d1 = guard.check_budget(settings, now_date="2026-12-31")
    assert d1.allowed is True
    assert d1.status == "soft_warn"

    # +200 tokens (1050/1000) -> exceeded & blocked
    guard.record_usage(200, provider="fallback", model="llama-3.1-8b-instant", now_date="2026-12-31")
    d2 = guard.check_budget(settings, now_date="2026-12-31")
    assert d2.allowed is False
    assert d2.status == "exceeded"
    assert "token budget" in d2.reason.lower()

    snap = guard.snapshot(settings, now_date="2026-12-31")
    assert snap["tokens_used"] == 1050
    assert snap["requests_used"] == 2
    assert snap["by_provider"]["primary"]["tokens"] == 850
    assert snap["by_provider"]["fallback"]["tokens"] == 200

    # Midnight UTC rollover resets counters automatically
    d3 = guard.check_budget(settings, now_date="2027-01-01")
    assert d3.allowed is True
    assert d3.status == "ok"
    assert d3.tokens_used == 0
    assert d3.requests_used == 0


def test_llm_client_records_usage_and_enforces_budget_while_serving_faq_cache():
    quota_guard.daily_quota_guard.reset()
    reply_cache.faq_reply_cache.reset()
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "খৎনার খরচ ৫০০০ টাকা।"}}],
                "usage": {"total_tokens": 120},
            },
        )

    transport = httpx.MockTransport(handler)
    settings = {
        "llm_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "llm_model": "gemini-3.5-flash-lite",
        "llm_api_key": "dummy-key",
        "llm_daily_token_budget": "100",
        "llm_daily_request_budget": "10",
        "llm_budget_exceeded_reply": "আজকের লিমিট শেষ, একটু পর প্রতিনিধি কথা বলবেন।",
        "reply_cache_enabled": "true",
    }

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            # 1st call: uses 120 tokens (exceeds 100 token cap after completion) and caches FAQ
            r1 = await llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[{"title": "খরচ", "content": "খৎনার খরচ ৫০০০ টাকা", "enabled": True}],
                history=[],
                user_message="খৎনার খরচ কত?",
                http_client=client,
            )
            assert r1.provider_used == "primary"
            assert r1.tokens_used == 120
            assert calls["count"] == 1

            # 2nd call (exact same FAQ): served FREE from Smart FAQ Cache even though budget is exceeded!
            r2 = await llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[{"title": "খরচ", "content": "খৎনার খরচ ৫০০০ টাকা", "enabled": True}],
                history=[],
                user_message="খৎনার খরচ কত?",
                http_client=client,
            )
            assert r2.cache_hit is True
            assert r2.provider_used == "cache"
            assert calls["count"] == 1

            # 3rd call (new uncached query): blocked by DailyQuotaGuard BEFORE hitting network!
            r3 = await llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=[],
                history=[],
                user_message="আপনাদের ক্লিনিক কয়টা পর্যন্ত খোলা থাকে?",
                http_client=client,
            )
            assert r3.provider_used == "quota_guard"
            assert r3.route_used == "quota_guard"
            assert r3.tokens_used == 0
            assert "আজকের লিমিট শেষ" in r3.reply_text
            assert calls["count"] == 1  # No extra upstream API call!

    asyncio.run(_run())
    snap = quota_guard.daily_quota_guard.snapshot(settings)
    assert snap["tokens_used"] == 120
    assert snap["blocked_requests"] == 1


def test_health_doctor_reports_llm_quota_budget(tmp_path: Path):
    quota_guard.daily_quota_guard.reset()
    app = create_app(db_path=tmp_path / "quota_doctor.db")
    db = app.state.db

    # Default (unlimited / monitor-only) -> OK
    r1 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks1 = {c["id"]: c for c in r1["checks"]}
    assert "llm_quota_budget" in checks1
    assert checks1["llm_quota_budget"]["status"] == "ok"

    # Set budget to 1000 tokens and consume 850 -> WARN
    db.update_settings({"llm_daily_token_budget": "1000", "llm_budget_soft_warn_pct": "80"})
    quota_guard.daily_quota_guard.record_usage(850, provider="primary")
    r2 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks2 = {c["id"]: c for c in r2["checks"]}
    assert checks2["llm_quota_budget"]["status"] == "warn"

    # Consume 200 more (1050/1000) -> FAIL
    quota_guard.daily_quota_guard.record_usage(200, provider="primary")
    r3 = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks3 = {c["id"]: c for c in r3["checks"]}
    assert checks3["llm_quota_budget"]["status"] == "fail"
    quota_guard.daily_quota_guard.reset()
