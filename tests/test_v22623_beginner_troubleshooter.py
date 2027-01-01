"""Tests for v2.26.23 — Beginner-Friendly 1-Click Setup Troubleshooter & Help Modal."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22623_version_bump():
    assert __version__.startswith("2.26.")


def test_premium_ui_js_includes_troubleshooter_modal_and_faq():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initBeginnerTroubleshooter()" in pjs
    assert "beginner-troubleshooter-modal" in pjs
    assert "troubleshooter-open-btn" in pjs
    assert "BEGINNER_FAQS" in pjs
    assert "mapCheckToTab(" in pjs
    assert "/api/intelligence/doctor?probe_bridge=false" in pjs
    assert "Run 1-Click Setup Troubleshooter (Fix Issues)" in pjs


def test_troubleshooter_maps_all_primary_dashboard_tabs():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    for tab in ("ai-studio", "kb", "channels", "inbox", "leads", "team-backups"):
        assert f'tab: "{tab}"' in pjs


def test_premium_ui_js_remains_strict_csp_safe():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs


def test_fastapi_serves_troubleshooter_and_protects_doctor_api(tmp_path: Path):
    app = create_app(db_path=tmp_path / "troubleshooter_test.db")
    client = TestClient(app)

    r_js = client.get("/static/premium-ui.js")
    assert r_js.status_code == 200
    assert "1-Click Setup Troubleshooter & Help" in r_js.text

    r_doc = client.get("/api/intelligence/doctor?probe_bridge=false")
    assert r_doc.status_code == 401
