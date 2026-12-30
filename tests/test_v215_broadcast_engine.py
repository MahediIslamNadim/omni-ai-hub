"""Tests for v2.15.0 Safe Segmented Broadcast & Announcement Engine."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__, broadcast_engine, meta_client
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v215.db")
    state = {"authed": True, "is_admin": True}

    def require_auth():
        if not state["authed"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Not authenticated")
        return {"username": "admin", "role": "admin" if state["is_admin"] else "agent"}

    def require_admin():
        if not state["authed"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Not authenticated")
        if not state["is_admin"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail="Admin only")
        return {"username": "admin", "role": "admin"}

    app = FastAPI()
    app.include_router(create_intelligence_router(db, require_auth, require_admin))
    return app, db, state


def test_version_at_least_2_15_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 15, 0)


def test_audience_segmentation_optout_pause_and_safe_render(tmp_path):
    db = Database(tmp_path / "test_seg.db")
    c_vip = db.upsert_contact("whatsapp", "8801700000001", "Kamrul Hasan")
    db.update_contact_tags(c_vip["id"], "vip, confirmed")

    c_optout = db.upsert_contact("whatsapp", "8801700000002", "Opted Out")
    db.update_contact_tags(c_optout["id"], "vip, opt-out")

    c_paused = db.upsert_contact("messenger", "fb-paused-1", "Paused User")
    db.update_contact_tags(c_paused["id"], "vip")
    db.set_contact_ai_paused(c_paused["id"], True)

    db.upsert_captured_lead(
        contact_id=c_vip["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Kamrul Hasan",
        phone="01700000001",
        address="মিঠামইন",
        product="কসমেটিক মুসলমানি",
        notes="confirmed visit",
    )
    leads = db.list_leads(limit=5)
    db.update_lead(leads[0]["id"], status="confirmed")

    # tag:vip skips opt-out and paused by default
    aud_vip = broadcast_engine.select_audience(db, segment="tag:vip")
    assert aud_vip["matched_count"] == 1
    assert aud_vip["recipients"][0]["id"] == c_vip["id"]
    assert aud_vip["skipped_opt_out"] == 1
    assert aud_vip["skipped_paused"] == 1

    # confirmed_leads matches c_vip
    aud_conf = broadcast_engine.select_audience(db, segment="confirmed_leads")
    assert aud_conf["matched_count"] == 1
    assert aud_conf["recipients"][0]["id"] == c_vip["id"]

    # Safe rendering handles stray braces without crashing
    rendered = broadcast_engine.render_broadcast_message(
        "আসসালামু আলাইকুম {name}, {unmatched} শুক্রবার ক্লিনিক খোলা থাকবে।",
        c_vip,
    )
    assert "Kamrul Hasan" in rendered
    assert "{unmatched}" in rendered


def test_quiet_hours_defers_broadcast(tmp_path):
    db = Database(tmp_path / "test_quiet.db")
    db.upsert_contact("whatsapp", "8801700000010", "Night User")

    # 2026-12-30 20:00 UTC == 2026-12-31 02:00 Asia/Dhaka (quiet night hours)
    night_utc = datetime(2026, 12, 30, 20, 0, 0, tzinfo=timezone.utc)
    res = asyncio.run(
        broadcast_engine.dispatch_broadcast_campaign(
            db,
            title="ঈদের সময়সূচী",
            segment="all_active",
            message_template="আসসালামু আলাইকুম {name}, ঈদে ক্লিনিক বন্ধ থাকবে।",
            ignore_quiet_hours=False,
            now_utc=night_utc,
        )
    )
    assert res["status"] == "deferred_quiet_hours"
    assert res["sent_count"] == 0
    assert res["total_matched"] == 1


def test_broadcast_dispatch_and_partial_failure(tmp_path, monkeypatch):
    db = Database(tmp_path / "test_dispatch.db")
    c_wa = db.upsert_contact("whatsapp", "8801700000021", "Tariqul Islam")
    c_fb = db.upsert_contact("messenger", "fb-21501", "Nusrat Jahan")

    sent_wa = []

    async def fake_wa(**kwargs):
        sent_wa.append(kwargs)
        return ["wamid.broadcast.1"]

    async def fake_fb(**kwargs):
        raise RuntimeError("Meta OAuth token expired")

    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_wa)
    monkeypatch.setattr(meta_client, "send_messenger_text", fake_fb)

    # 2026-12-30 06:00 UTC == 12:00 Asia/Dhaka (daytime)
    day_utc = datetime(2026, 12, 30, 6, 0, 0, tzinfo=timezone.utc)
    res = asyncio.run(
        broadcast_engine.dispatch_broadcast_campaign(
            db,
            title="কাটখাল ক্যাম্প আপডেট",
            segment="all_active",
            message_template="প্রিয় {name}, শুক্রবার বিকাল ৩টায় কাটখাল সেন্টার খোলা থাকবে।",
            now_utc=day_utc,
        )
    )
    assert res["status"] == "partial"
    assert res["sent_count"] == 1
    assert res["failed_count"] == 1
    assert len(sent_wa) == 1
    assert "Tariqul Islam" in sent_wa[0]["text"]

    # Sent message logged in contact conversation history
    msgs = db.get_contact_messages(c_wa["id"], limit=5)
    assert len(msgs) == 1
    assert msgs[0]["sender_type"] == "human"
    assert "কাটখাল সেন্টার" in msgs[0]["content"]

    # Campaign history persisted
    campaigns = broadcast_engine.list_broadcast_campaigns(db)
    assert len(campaigns) == 1
    assert campaigns[0]["title"] == "কাটখাল ক্যাম্প আপডেট"
    assert campaigns[0]["sent_count"] == 1
    assert campaigns[0]["failed_count"] == 1
    assert c_fb["id"] > 0


def test_broadcast_router_endpoints_and_rbac(tmp_path, monkeypatch):
    app, db, state = _build_test_app(tmp_path)
    db.upsert_contact("whatsapp", "8801700000099", "Mizanur Rahman")

    async def fake_wa(**kwargs):
        return ["wamid.api.1"]

    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_wa)
    client = TestClient(app)

    prev = client.post(
        "/api/intelligence/broadcasts/preview",
        json={
            "segment": "whatsapp",
            "message_template": "হ্যালো {name}, নতুন সময়সূচী।",
        },
    )
    assert prev.status_code == 200
    assert prev.json()["matched_count"] == 1
    assert "Mizanur Rahman" in prev.json()["samples"][0]["rendered_message"]

    send = client.post(
        "/api/intelligence/broadcasts",
        json={
            "title": "নতুন সময়সূচী",
            "segment": "whatsapp",
            "message_template": "হ্যালো {name}, শুক্রবার বিকাল ৩টা থেকে খোলা।",
            "ignore_quiet_hours": True,
        },
    )
    assert send.status_code == 200
    assert send.json()["ok"] is True
    assert send.json()["sent_count"] == 1

    hist = client.get("/api/intelligence/broadcasts")
    assert hist.status_code == 200
    assert len(hist.json()["campaigns"]) == 1

    # Agent cannot preview or send broadcasts, but can view history
    state["is_admin"] = False
    assert client.post("/api/intelligence/broadcasts/preview", json={"segment": "whatsapp", "message_template": "test"}).status_code == 403
    assert client.get("/api/intelligence/broadcasts").status_code == 200
