"""Tests for v2.26.26 — Beginner-Friendly Channel Setup Chooser & Guided Cards."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22626_version_bump():
    assert __version__.startswith("2.26.")


def test_channels_beginner_guide_cards_and_quick_copy_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initChannelsBeginnerGuide()" in pjs
    assert "channels-beginner-guide-bar" in pjs
    assert "channels-quick-copy-webhook" in pjs
    assert "channels-step-tip" in pjs
    for guide_id in ("wa-qr", "messenger", "telegram"):
        assert f'id: "{guide_id}"' in pjs
    assert "#wa-qr-box" in pjs


def test_v22626_bilingual_copy_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "channels_guide_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "Choose How You Want to Connect (Beginner Guide)" in resp.text
    assert "সহজে চ্যানেল কানেক্ট করুন (বিগিনার গাইড)" in resp.text
