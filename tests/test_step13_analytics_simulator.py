"""Pytest suite for v1.13.0: LLM Telemetry, Multi-Day Analytics & Full-Pipeline AI Simulator."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.llm_client import LLMResult
from app.main import create_app
from app.processor import InboundMessage, dispatch_ai_reply


def _setup_admin_and_agent(tmp_path):
    app = create_app(db_path=tmp_path / "step13.db")
    admin_client = TestClient(app)
    r = admin_client.post("/api/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r.status_code == 200

    # Create an agent user for RBAC checks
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


def test_llm_telemetry_summary_and_csv_export(tmp_path):
    app, admin_client, agent_client = _setup_admin_and_agent(tmp_path)
    db = app.state.db

    # Seed primary, fallback, and error telemetry entries (including a formula-like error detail)
    db.log_llm_usage(
        platform="whatsapp",
        route_used="text",
        provider_used="primary",
        model_used="freellm-text",
        status="ok",
        tokens_used=120,
        latency_ms=420,
    )
    db.log_llm_usage(
        platform="whatsapp",
        route_used="vision",
        provider_used="fallback",
        model_used="gemini-2.5-flash",
        status="fallback",
        tokens_used=340,
        latency_ms=980,
        fallback_reason="Primary 429 rate limit",
    )
    db.log_llm_usage(
        platform="messenger",
        route_used="text",
        provider_used="error",
        model_used="",
        status="error",
        tokens_used=0,
        latency_ms=0,
        error_detail="=CMD|'/C calc'!A0",
    )

    # Both admin and agent can read analytics summary
    res_agent = agent_client.get("/api/analytics/summary?days=7")
    assert res_agent.status_code == 200
    data = res_agent.json()
    assert data["days"] == 7
    assert len(data["daily"]) == 7

    totals = data["totals"]
    assert totals["llm_calls"] == 3
    assert totals["fallback_calls"] == 1
    assert totals["error_calls"] == 1
    assert totals["total_tokens"] == 460
    assert totals["avg_latency_ms"] == 700
    assert totals["fallback_rate_pct"] == 33.3

    routes = {r["route_used"]: r for r in data["by_route"]}
    assert routes["text"]["calls"] == 2
    assert routes["text"]["error_calls"] == 1
    assert routes["vision"]["calls"] == 1
    assert routes["vision"]["fallback_calls"] == 1
    assert routes["vision"]["total_tokens"] == 340

    # Agent is blocked from CSV export; Admin gets formula-safe CSV
    assert agent_client.get("/api/analytics/export.csv?days=30").status_code == 403
    csv_res = admin_client.get("/api/analytics/export.csv?days=30")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    csv_text = csv_res.text
    assert "freellm-text" in csv_text
    assert "gemini-2.5-flash" in csv_text
    # Formula injection neutralized with leading apostrophe
    assert "'=CMD|'/C calc'!A0" in csv_text


def test_ai_simulator_dry_run_and_live_llm_without_db_pollution(tmp_path):
    app, admin_client, agent_client = _setup_admin_and_agent(tmp_path)
    db = app.state.db

    # Add a KB entry so simulator matches it
    r_kb = admin_client.post(
        "/api/kb",
        json={
            "title": "Cotton T-Shirt",
            "category": "Product",
            "keywords": "t-shirt, shirt, টি-শার্ট, price",
            "content": "Premium Cotton T-Shirt price 550 BDT. Delivery all over Dhaka.",
            "enabled": True,
        },
    )
    assert r_kb.status_code == 201

    # RBAC: Agent cannot run simulator
    assert (
        agent_client.post("/api/ai/simulate", json={"message": "Hello", "run_llm": False}).status_code
        == 403
    )

    # 1. Dry-Run Rules Only (Lead extraction + KB match, zero LLM calls, zero DB contacts/leads created)
    dry_res = admin_client.post(
        "/api/ai/simulate",
        json={
            "message": "আমি ১টা টি-শার্ট অর্ডার করতে চাই, ফোন 01712345678, ঠিকানা ধানমন্ডি ঢাকা",
            "platform": "whatsapp",
            "customer_name": "Rafiq",
            "run_llm": False,
        },
    )
    assert dry_res.status_code == 200
    dry_data = dry_res.json()
    assert dry_data["handoff"]["triggered"] is False
    assert dry_data["lead_extracted"] is not None
    assert dry_data["lead_extracted"]["phone"] == "01712345678"
    assert any(k["title"] == "Cotton T-Shirt" for k in dry_data["matched_kb"])
    assert dry_data["llm"] is None
    # Verify zero pollution in contacts, messages, and leads tables
    assert db.list_contacts() == []
    assert db.list_leads() == []

    # 2. Handoff trigger dry-run skips LLM even when run_llm=True
    handoff_res = admin_client.post(
        "/api/ai/simulate",
        json={
            "message": "আমি রিফান্ড চাই, মানুষের সাথে কথা বলবো!",
            "run_llm": True,
        },
    )
    assert handoff_res.status_code == 200
    ho_data = handoff_res.json()
    assert ho_data["handoff"]["triggered"] is True
    assert ho_data["llm"]["skipped"] is True

    # 3. Full Simulation with mocked LLM records simulator telemetry
    mock_result = LLMResult(
        reply_text="টি-শার্টের দাম ৫৫০ টাকা। আপনার অর্ডার কনফার্ম করতে সাহায্য করছি!",
        tokens_used=88,
        latency_ms=310,
        matched_kb_titles=["Cotton T-Shirt"],
        provider_used="primary",
        model_used="freellm-text",
        route_used="text",
    )
    with patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=mock_result)):
        live_res = admin_client.post(
            "/api/ai/simulate",
            json={"message": "টি-শার্টের দাম কত?", "run_llm": True},
        )
    assert live_res.status_code == 200
    live_data = live_res.json()
    assert live_data["llm"]["ok"] is True
    assert live_data["llm"]["model_used"] == "freellm-text"
    assert live_data["llm"]["tokens_used"] == 88

    logs = db.list_llm_usage_logs(days=7)
    assert len(logs) == 1
    assert logs[0]["platform"] == "simulator"
    assert logs[0]["model_used"] == "freellm-text"
    assert db.list_contacts() == []


def test_processor_logs_llm_telemetry_on_primary_fallback_and_error(tmp_path):
    import asyncio

    app, admin_client, _ = _setup_admin_and_agent(tmp_path)
    db = app.state.db
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "whatsapp_phone_number_id": "12345",
            "whatsapp_access_token": "tok_test",
            "fallback_message": "Sorry, please wait a moment.",
        }
    )

    contact = db.upsert_contact("whatsapp", "8801700000001", "Nadim")
    item = InboundMessage(
        platform="whatsapp",
        sender_id="8801700000001",
        sender_name="Nadim",
        external_msg_id="wamid.tel1",
        text="দাম কত?",
    )

    fallback_res = LLMResult(
        reply_text="দাম ৫০০ টাকা।",
        tokens_used=95,
        latency_ms=610,
        matched_kb_titles=[],
        provider_used="fallback",
        model_used="gemini-2.5-flash",
        fallback_reason="Primary timeout",
        route_used="text",
    )

    with (
        patch("app.llm_client.generate_ai_reply", new=AsyncMock(return_value=fallback_res)),
        patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out1"])),
    ):
        asyncio.run(dispatch_ai_reply(db, contact["id"], item))

    # Also trigger an LLM error
    with (
        patch("app.llm_client.generate_ai_reply", new=AsyncMock(side_effect=RuntimeError("Upstream 503"))),
        patch("app.meta_client.send_whatsapp_text", new=AsyncMock(return_value=["wamid.out2"])),
    ):
        asyncio.run(dispatch_ai_reply(db, contact["id"], item))

    summary = db.get_analytics_summary(days=7)
    assert summary["totals"]["llm_calls"] == 2
    assert summary["totals"]["fallback_calls"] == 1
    assert summary["totals"]["error_calls"] == 1
    assert summary["totals"]["total_tokens"] == 95
    assert summary["totals"]["fallback_rate_pct"] == 50.0
