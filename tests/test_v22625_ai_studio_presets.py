"""Tests for v2.26.25 — Beginner-Friendly AI Studio 1-Click Persona Presets & Simple View."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22625_version_bump():
    assert __version__.startswith("2.26.")


def test_ai_studio_persona_presets_and_simple_view_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initAiStudioPresets()" in pjs
    assert "ai-persona-presets-bar" in pjs
    assert "ai-simple-mode-btn" in pjs
    assert "omni_ai_simple_mode" in pjs
    for persona_id in ("clinic", "shop", "service", "concise"):
        assert f'id: "{persona_id}"' in pjs
    assert 'textarea[name="system_prompt"]' in pjs


def test_v22625_bilingual_copy_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "ai_presets_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "1-Click AI Personality Presets" in resp.text
    assert "১-ক্লিক AI পার্সোনালিটি প্রিসেট" in resp.text
