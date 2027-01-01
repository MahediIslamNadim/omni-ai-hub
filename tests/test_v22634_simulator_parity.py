"""Tests for v2.26.34 — Full-Pipeline Message Simulator Parity & 1-Click Quick Scenarios."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import __version__, llm_client
from app.main import create_app


def _make_admin_client(tmp_path: Path, name: str = "sim_parity.db") -> tuple[TestClient, object]:
    app = create_app(db_path=tmp_path / name)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "StrongPassword123!"})
    assert resp.status_code == 200
    return client, app.state.db


def test_v22634_version_and_price_redirect_simulation(tmp_path: Path):
    assert __version__.startswith("2.26.")
    client, db = _make_admin_client(tmp_path, "sim_price.db")
    db.update_settings(
        {
            "price_call_redirect_enabled": "true",
            "price_call_redirect_phone": "01743-945926",
            "reply_language": "bn",
            "auto_resume_enabled": "true",
            "auto_resume_minutes": "30",
        }
    )

    mock_llm = AsyncMock(
        return_value=llm_client.LLMResult(
            reply_text="আমাদের ঠিকানা কাটখাল নতুন বাজার। ফি জানতে সরাসরি ০১৭৪৩-৯৪৫৯২৬ নম্বরে কল করুন।",
            tokens_used=24,
            latency_ms=35,
            matched_kb_titles=[],
            model_used="test-model",
        )
    )

    with patch("app.main.llm_client.generate_ai_reply", new=mock_llm):
        # 1. Pure price inquiry -> 0-token instant direct-call redirect
        r_pure = client.post("/api/ai/simulate", json={"message": "ভাই টাকা কত লাগবে?", "run_llm": True})
        assert r_pure.status_code == 200
        d_pure = r_pure.json()
        assert d_pure["price_call_redirect"]["triggered"] is True
        assert d_pure["price_call_redirect"]["mode"] == "instant_redirect"
        assert d_pure["reply_language"] == "bn"
        assert d_pure["auto_resume"] == {"enabled": True, "minutes": 30}
        assert d_pure["llm"]["skipped"] is True
        assert "01743-945926" in d_pure["llm"]["reply"]
        assert mock_llm.await_count == 0

        # 2. Dry-run (run_llm=False) still exposes predicted_reply for deterministic rules
        r_dry = client.post("/api/ai/simulate", json={"message": "দাম কত?", "run_llm": False})
        assert r_dry.status_code == 200
        d_dry = r_dry.json()
        assert d_dry["llm"] is None
        assert "01743-945926" in d_dry["predicted_reply"]
        assert "Direct-Call Redirect" in d_dry["predicted_reason"]

        # 3. Mixed inquiry (address + price) -> routes to LLM with llm_guardrail mode
        r_mixed = client.post(
            "/api/ai/simulate",
            json={"message": "আপনাদের ঠিকানা কোথায় আর খরচ কত?", "run_llm": True},
        )
        assert r_mixed.status_code == 200
        d_mixed = r_mixed.json()
        assert d_mixed["price_call_redirect"]["triggered"] is False
        assert d_mixed["price_call_redirect"]["mode"] == "llm_guardrail"
        assert d_mixed["llm"]["ok"] is True
        assert mock_llm.await_count == 1


def test_simulator_first_sms_welcome_and_custom_handoff_fix(tmp_path: Path):
    client, db = _make_admin_client(tmp_path, "sim_welcome_handoff.db")
    db.update_settings(
        {
            "welcome_message_enabled": "true",
            "welcome_message_text": "আসসালামু আলাইকুম! আমাদের ক্লিনিকে স্বাগতম।",
            "auto_handoff_enabled": "true",
            "handoff_custom_keywords": "সুপারভাইজার, জরুরি কল",
            "handoff_ack_message": "একটু অপেক্ষা করুন, আমাদের প্রতিনিধি কথা বলবেন।",
        }
    )

    mock_llm = AsyncMock()
    with patch("app.main.llm_client.generate_ai_reply", new=mock_llm):
        # First SMS triggers verbatim Welcome Message with 0 LLM tokens
        r_welcome = client.post(
            "/api/ai/simulate",
            json={"message": "হ্যালো", "run_llm": True, "is_first_message": True},
        )
        assert r_welcome.status_code == 200
        d_welcome = r_welcome.json()
        assert d_welcome["welcome_message"]["triggered"] is True
        assert d_welcome["llm"]["skipped"] is True
        assert d_welcome["llm"]["reply"] == "আসসালামু আলাইকুম! আমাদের ক্লিনিকে স্বাগতম।"
        assert mock_llm.await_count == 0

        # Custom handoff keyword + handoff_ack_message (bugfix parity with processor.py)
        r_handoff = client.post(
            "/api/ai/simulate",
            json={"message": "আমি সুপারভাইজার এর সাথে কথা বলব", "run_llm": True, "is_first_message": False},
        )
        assert r_handoff.status_code == 200
        d_handoff = r_handoff.json()
        assert d_handoff["handoff"]["triggered"] is True
        assert d_handoff["llm"]["skipped"] is True
        assert d_handoff["llm"]["reply"] == "একটু অপেক্ষা করুন, আমাদের প্রতিনিধি কথা বলবেন।"
        assert mock_llm.await_count == 0


def test_simulator_quick_tests_ui_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    appjs = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "initSimulatorQuickTests()" in pjs
    assert "simulate-first-sms-checkbox" in pjs
    assert "simulator-quick-tests" in pjs
    assert "দাম কত? (সরাসরি কল)" in pjs
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    assert "is_first_message: isFirstMessage" in appjs
    assert "Price Redirect: Direct Call (0 tok)" in appjs
    assert "Welcome SMS: Instant (0 tok)" in appjs

    app = create_app(db_path=tmp_path / "sim_ui.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "1-Click Quick Scenarios:" in resp.text
    assert "১-ক্লিক টেস্ট সিনারিও:" in resp.text
