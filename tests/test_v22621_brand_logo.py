"""Tests for v2.26.21 — Professional SVG Brand Logo, Favicon & PWA Icon Integration."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22621_version_bump():
    assert __version__.startswith("2.26.")


def test_brand_svg_assets_are_valid_xml_and_served_by_fastapi(tmp_path: Path):
    logo_path = Path("app/static/logo.svg")
    favicon_path = Path("app/static/favicon.svg")
    assert logo_path.is_file()
    assert favicon_path.is_file()

    logo_root = ET.fromstring(logo_path.read_text(encoding="utf-8"))
    fav_root = ET.fromstring(favicon_path.read_text(encoding="utf-8"))
    assert logo_root.tag.endswith("svg")
    assert fav_root.tag.endswith("svg")

    app = create_app(db_path=tmp_path / "logo_test.db")
    client = TestClient(app)

    r_logo = client.get("/static/logo.svg")
    assert r_logo.status_code == 200
    assert "image/svg+xml" in r_logo.headers.get("content-type", "")
    assert "OmniAI Hub Logo" in r_logo.text

    r_fav = client.get("/static/favicon.svg")
    assert r_fav.status_code == 200
    assert "image/svg+xml" in r_fav.headers.get("content-type", "")
    assert "OmniAI Hub Favicon" in r_fav.text


def test_pwa_manifest_registers_brand_logo_icons():
    manifest = json.loads(Path("app/static/manifest.json").read_text(encoding="utf-8"))
    icons = manifest.get("icons") or []
    srcs = {item.get("src") for item in icons}
    assert "/static/logo.svg" in srcs
    assert "/static/favicon.svg" in srcs


def test_premium_ui_js_mounts_brand_logo_and_favicon():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initBrandLogo()" in pjs
    assert "/static/logo.svg" in pjs
    assert "/static/favicon.svg" in pjs
    assert "brand-logo-img" in pjs
