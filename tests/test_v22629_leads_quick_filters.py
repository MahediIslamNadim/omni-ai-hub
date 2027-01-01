"""Tests for v2.26.29 — Bilingual Orders & Leads Quick-Guide Bar & 1-Click Filter Chips."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22629_version_bump():
    assert __version__.startswith("2.26.")


def test_leads_beginner_bar_and_quick_filters_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initLeadsBeginnerHelpers()" in pjs
    assert "leads-beginner-bar" in pjs
    assert "leads-quick-export-btn" in pjs
    assert '"leads-type-filter"' in pjs
    assert '"leads-status-filter"' in pjs
    for filter_id in ("all", "new", "appointment", "order"):
        assert f'id: "{filter_id}"' in pjs


def test_v22629_bilingual_copy_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "leads_helpers_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Orders & Leads Quick Guide" in resp.text
    assert "অর্ডার ও লিডস কুইক গাইড" in resp.text
