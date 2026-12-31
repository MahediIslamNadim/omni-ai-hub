"""Tests for v2.24.0 — UI Design, Adaptive Colour Engine & Mobile-First UX Overhaul."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v224_version_bump() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 24, 0)


def test_v224_dashboard_html_css_js_ui_overhaul() -> None:
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    css = Path("app/static/premium-ui.css").read_text(encoding="utf-8")
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    ajs = Path("app/static/app.js").read_text(encoding="utf-8")

    # Accent picker, quick filter pills, mobile bottom nav & back button
    assert 'id="accent-picker"' in html
    assert 'data-accent="emerald"' in html
    assert 'data-accent="ocean"' in html
    assert 'data-accent="indigo"' in html
    assert 'data-accent="graphite"' in html
    assert 'id="inbox-quick-filters"' in html
    assert 'id="mobile-bottom-nav"' in html
    assert 'id="mobile-thread-back-btn"' in html
    assert "v2.24" in html

    # Adaptive Light Sidebar, Warm Pearl palette, 4-accent CSS & animations
    assert 'html:not([data-theme="dark"]) .sidebar' in css
    assert 'html[data-accent="emerald"]' in css
    assert 'html[data-accent="indigo"]' in css
    assert "@keyframes statusPulse" in css
    assert ".mobile-bottom-nav" in css
    assert ".contact-avatar" in css
    assert ".sender-chip-ai" in css

    # Accent engine & mobile nav wiring in premium-ui.js
    assert "omni_ui_accent" in pjs
    assert "applyAccent(" in pjs
    assert "initMobileBottomNav(" in pjs

    # Contact initial avatars, quick filters & sender chips in app.js
    assert "contactInitials(" in ajs
    assert "inboxQuickFilter" in ajs
    assert "sender-chip" in ajs
    assert "mobile-thread-open" in ajs


def test_v224_intelligence_hub_tabs_and_accent_sync(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "omni_v224.db")
    client = TestClient(app)
    r = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert r.status_code in (200, 201), r.text

    res = client.get("/intelligence")
    assert res.status_code == 200
    body = res.text
    assert 'id="intel-tabs"' in body
    assert 'id="intel-accent-picker"' in body
    assert "Overview &amp; Health" in body
    assert "Clinic &amp; Slots" in body
    assert "Queues &amp; Feedback" in body
    assert "Broadcast &amp; Backup" in body
    assert "setIntelTab(" in body
    assert "omni_ui_accent" in body
    assert f"v{__version__.rsplit('.', 1)[0]}" in body
