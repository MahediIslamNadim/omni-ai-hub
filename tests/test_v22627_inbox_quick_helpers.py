"""Tests for v2.26.27 — Bilingual Live Inbox Helper Banner & 1-Click Starter Replies."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app


def test_v22627_version_bump():
    assert __version__.startswith("2.26.")


def test_inbox_beginner_banner_and_starter_replies_present():
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "initInboxBeginnerHelpers()" in pjs
    assert "inbox-beginner-banner" in pjs
    assert "inbox-starter-replies" in pjs
    assert "omni_inbox_tip_dismissed" in pjs
    for reply_id in ("greet", "ask-booking", "confirm", "call-us"):
        assert f'id: "{reply_id}"' in pjs
    assert '"manual-reply-input"' in pjs


def test_v22627_bilingual_copy_and_strict_csp(tmp_path: Path):
    pjs = Path("app/static/premium-ui.js").read_text(encoding="utf-8")
    assert "onclick=" not in pjs.lower()
    assert "<style" not in pjs.lower()
    assert "eval(" not in pjs

    app = create_app(db_path=tmp_path / "inbox_helpers_test.db")
    client = TestClient(app)
    resp = client.get("/static/premium-ui.js")
    assert resp.status_code == 200
    assert "1-Click Starter Replies:" in resp.text
    assert "১-ক্লিক স্টার্টার রিপ্লাই:" in resp.text
