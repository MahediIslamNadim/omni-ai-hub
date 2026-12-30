"""Tests for v2.13.0 Intelligence Hub Knowledge-Gap APIs, Ops Summary & Premium UI."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def _build_test_app(tmp_path):
    db = Database(tmp_path / "test_v213.db")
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


def test_version_at_least_2_13_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 13, 0)


def test_knowledge_gap_scan_list_and_promote_to_kb(tmp_path):
    app, db, _state = _build_test_app(tmp_path)
    contact = db.upsert_contact("whatsapp", "8801711000213", "Rahim Uddin")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content="শুক্রবার বিকেলে কি ক্লিনিক খোলা থাকে?",
    )
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content="দুঃখিত, এই বিষয়ে আমার সঠিক তথ্য জানা নেই। অনুগ্রহ করে অ্যাডমিনের সাথে যোগাযোগ করুন।",
    )

    client = TestClient(app)

    scan_res = client.post("/api/intelligence/knowledge-gaps/scan")
    assert scan_res.status_code == 200
    scan_data = scan_res.json()
    assert scan_data["ok"] is True
    assert scan_data["gaps_recorded"] == 1

    list_res = client.get("/api/intelligence/knowledge-gaps")
    assert list_res.status_code == 200
    gaps = list_res.json()["gaps"]
    assert len(gaps) == 1
    gap_id = gaps[0]["id"]

    # Reject add_to_kb=True without answer text
    bad_res = client.post(
        f"/api/intelligence/knowledge-gaps/{gap_id}/resolve",
        json={"add_to_kb": True, "title": "শুক্রবার সময়সূচী", "answer": "   "},
    )
    assert bad_res.status_code == 400

    # Promote directly into Knowledge Base
    ok_res = client.post(
        f"/api/intelligence/knowledge-gaps/{gap_id}/resolve",
        json={
            "add_to_kb": True,
            "title": "শুক্রবার ক্লিনিক সময়সূচী",
            "category": "Clinic Hours",
            "answer": "হ্যাঁ, শুক্রবার বিকাল ৩টা থেকে রাত ৮টা পর্যন্ত আমাদের কাটখাল সেন্টার খোলা থাকে।",
        },
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["ok"] is True
    assert body["gap"]["status"] == "resolved"
    assert body["kb_entry"] is not None
    assert "কাটখাল সেন্টার" in body["kb_entry"]["content"]

    # Open queue is now empty and KB entry is persisted
    after_gaps = client.get("/api/intelligence/knowledge-gaps").json()["gaps"]
    assert after_gaps == []
    kb_items = db.list_kb(only_enabled=True)
    assert any("শুক্রবার ক্লিনিক সময়সূচী" in item["title"] for item in kb_items)


def test_knowledge_gap_dismiss_and_404(tmp_path):
    app, db, _state = _build_test_app(tmp_path)
    contact = db.upsert_contact("messenger", "fb-21300", "Karim Mia")
    db.record_message(
        contact_id=contact["id"],
        platform="messenger",
        direction="inbound",
        sender_type="customer",
        content="বাসায় গিয়ে কি ড্রেসিং সার্ভিস দেওয়া হয়?",
    )
    db.record_message(
        contact_id=contact["id"],
        platform="messenger",
        direction="outbound",
        sender_type="ai",
        content="এই তথ্যটি আমার জানা নেই, সরাসরি কল করুন।",
    )

    client = TestClient(app)
    client.post("/api/intelligence/knowledge-gaps/scan")
    gap_id = client.get("/api/intelligence/knowledge-gaps").json()["gaps"][0]["id"]

    res = client.post(
        f"/api/intelligence/knowledge-gaps/{gap_id}/resolve",
        json={"add_to_kb": False, "status": "dismissed"},
    )
    assert res.status_code == 200
    assert res.json()["gap"]["status"] == "dismissed"
    assert res.json()["kb_entry"] is None

    missing = client.post(
        "/api/intelligence/knowledge-gaps/999999/resolve",
        json={"add_to_kb": False, "status": "dismissed"},
    )
    assert missing.status_code == 404


def test_ops_summary_and_auth_guards(tmp_path):
    app, db, state = _build_test_app(tmp_path)
    c1 = db.upsert_contact("whatsapp", "8801711000999", "Paused Patient")
    db.set_contact_ai_paused(c1["id"], True)
    db.create_kb(
        title="Clinic Address",
        category="Location",
        keywords="address, katkhal",
        content="কাটখাল, মিঠামইন, কিশোরগঞ্জ",
        enabled=True,
    )
    db.upsert_captured_lead(
        contact_id=c1["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Paused Patient",
        phone="01711000999",
        address="মিঠামইন",
        product="কসমেটিক মুসলমানি",
        notes="test appointment",
    )

    client = TestClient(app)
    res = client.get("/api/intelligence/ops-summary")
    assert res.status_code == 200
    data = res.json()
    assert data["ai_master_enabled"] is True
    assert data["paused_contacts"] == 1
    assert data["open_leads"] == 1
    assert data["kb_enabled_count"] >= 1
    assert data["open_knowledge_gaps"] == 0

    state["authed"] = False
    assert client.get("/api/intelligence/ops-summary").status_code == 401
    assert client.get("/api/intelligence/knowledge-gaps").status_code == 401


def test_intelligence_page_premium_theme_and_csp_self(tmp_path):
    app, _db, _state = _build_test_app(tmp_path)
    client = TestClient(app)

    res = client.get("/intelligence")
    assert res.status_code == 200
    html = res.text
    assert "omni_ui_theme" in html
    assert 'data-theme="light"' in html
    assert "Knowledge-Gap Remediation Queue" in html
    assert "/api/intelligence/knowledge-gaps" in html
    assert "/api/intelligence/ops-summary" in html
    # Strict CSP 'self' compliance: no external CDN links
    assert "fonts.googleapis.com" not in html
    assert "cdn.jsdelivr.net" not in html
    assert "unpkg.com" not in html
