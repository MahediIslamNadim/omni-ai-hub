"""Pytest suite for OmniAI Hub v2.11.0 — Premium SaaS UI, Dark Mode & Command Palette."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_version_is_at_least_2_11_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 11, 0)


def test_premium_ui_assets_served_and_csp_safe(tmp_path: Path) -> None:
    app = create_app(db_path=str(tmp_path / "ui.db"))
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    html = r_html.text
    assert "/static/premium-ui.css" in html
    assert "/static/premium-ui.js" in html
    assert 'id="theme-toggle-btn"' in html
    assert 'id="cmdk-trigger-btn"' in html
    assert 'id="cmdk-backdrop"' in html
    assert 'href="/intelligence"' in html
    assert 'href="/whatsapp-qr"' in html

    r_css = client.get("/static/premium-ui.css")
    assert r_css.status_code == 200
    css = r_css.text
    assert 'html[data-theme="dark"]' in css
    assert ".cmdk-modal" in css
    # Must remain 100% self-hosted (no external CDN URLs that violate CSP default-src 'self')
    assert "fonts.googleapis.com" not in css
    assert "cdn.jsdelivr.net" not in css

    r_js = client.get("/static/premium-ui.js")
    assert r_js.status_code == 200
    js = r_js.text
    assert "omni_ui_theme" in js
    assert "initCommandPalette" in js
