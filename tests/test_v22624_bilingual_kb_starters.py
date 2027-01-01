"""Tests for v2.26.24 — Bilingual Beginner Guide (EN / বাংলা) & 1-Click KB Starter Templates."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22624_version_bump():
    assert __version__.startswith("2.26.")


def test_bilingual_guide_toggle_and_bengali_copy_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "omni_ui_lang" in pjs
    assert "quickstart-lang-btn" in pjs
    assert "toggleGuideLanguage" in pjs
    assert "কুইক স্টার্ট গাইড (সহজ ৪ ধাপ)" in pjs
    assert "Switch Guide Language (বাংলা / English)" in pjs


def test_kb_starter_templates_wire_all_four_starter_presets():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initKbStarterTemplates()" in pjs
    assert "kb-starter-templates-bar" in pjs
    for starter_id in ("pricing", "location", "booking", "contact"):
        assert f'id: "{starter_id}"' in pjs
    for field_id in ("kb-id", "kb-title", "kb-category", "kb-keywords", "kb-content", "kb-enabled"):
        assert f'"{field_id}"' in pjs


def test_v22624_strict_csp_and_fastapi_serving(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "bilingual_kb_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Quick-Add Starter Templates (1-Click Fill)" in resp.text
    assert "১-ক্লিক স্টার্টার টেমপ্লেট" in resp.text
