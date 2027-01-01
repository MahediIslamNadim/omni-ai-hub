"""Tests for v2.26.22 — Beginner-Friendly Interactive Quick-Start Onboarding Guide."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22622_version_bump():
    assert __version__.startswith("2.26.")


def test_premium_ui_js_includes_beginner_quick_start_steps_and_tabs():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initBeginnerQuickStart()" in pjs
    assert "beginner-quickstart-card" in pjs
    assert "omni_quickstart_collapsed" in pjs
    for target_tab in ("ai-studio", "kb", "channels", "inbox"):
        assert f'tab: "{target_tab}"' in pjs
    assert "TAB_FRIENDLY_HINTS" in pjs
    assert "Show Quick Start Guide" in pjs


def test_premium_ui_js_is_strict_csp_compatible():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs


def test_premium_ui_js_served_by_fastapi_with_quickstart(tmp_path: Path):
    app = create_app(db_path=tmp_path / "onboarding_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Quick Start Guide (4 Easy Steps)" in resp.text
    assert "beginner-quickstart-card" in resp.text
