"""Tests for v2.26.28 — Bilingual AI Test Lab Helper & 1-Click Sample Customer Prompts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22628_version_bump():
    assert __version__.startswith("2.26.")


def test_model_chat_beginner_bar_and_sample_prompts_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initModelChatBeginnerPrompts()" in pjs
    assert "model-chat-beginner-bar" in pjs
    assert "model-chat-sample-prompts" in pjs
    assert "model-chat-quick-health-btn" in pjs
    for sample_id in ("price", "location", "booking", "handoff"):
        assert f'id: "{sample_id}"' in pjs
    assert '"model-chat-input"' in pjs


def test_v22628_bilingual_copy_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "model_chat_samples_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "1-Click Test Questions:" in resp.text
    assert "১-ক্লিক টেস্ট প্রশ্ন:" in resp.text
