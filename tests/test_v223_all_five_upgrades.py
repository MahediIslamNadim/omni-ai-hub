"""Comprehensive tests for v2.23.0 — All 5 Production Upgrades."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import (
    __version__,
    clinic_schedule_guard,
    config_portability,
    contact_profile,
    whatsapp_qr_bridge,
)
from app.database import Database
from app.main import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, Database]:
    db_path = tmp_path / "omni_v223.db"
    app = create_app(db_path=db_path)
    client = TestClient(app)
    db: Database = app.state.db
    # Setup initial admin user
    r = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert r.status_code in (200, 201), r.text
    return client, db


def test_v223_version_bump() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 23, 0)


def test_feature1_manual_rename_and_auto_enrich_on_inbox_open(
    tmp_path: Path, monkeypatch
) -> None:
    client, db = _make_client(tmp_path)
    contact = db.upsert_contact("messenger", "998877665544", "FB User 5544")
    db.update_settings({"messenger_page_token": "EAAG_fake_token"})

    async def fake_enrich(*, db, settings, platform, external_id, provided_name=""):
        return "Rafiqul Islam", "profile_api"

    monkeypatch.setattr(contact_profile, "enrich_contact_identity", fake_enrich)

    # Opening thread auto-enriches placeholder Messenger name
    r = client.get(f"/api/contacts/{contact['id']}/messages")
    assert r.status_code == 200, r.text
    assert r.json()["contact"]["display_name"] == "Rafiqul Islam"

    # Manual rename via Inbox endpoint
    r2 = client.patch(
        f"/api/contacts/{contact['id']}/name",
        json={"display_name": "Md. Rafiqul Islam (Katkhal)"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["display_name"] == "Md. Rafiqul Islam (Katkhal)"

    # Manual rename via Intelligence Hub endpoint
    r3 = client.patch(
        f"/api/intelligence/contacts/{contact['id']}/name",
        json={"display_name": "Rafiqul Bhai"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["ok"] is True
    assert r3.json()["contact"]["display_name"] == "Rafiqul Bhai"

    # Verify audit log recorded contact_renamed
    logs = db.list_webhook_logs(limit=20)
    assert any(l["event_type"] == "contact_renamed" for l in logs)


def test_feature2_live_customer_dossier_and_inbox_ui_hooks(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    contact = db.upsert_contact("whatsapp", "8801711000111", "Kamrul Hasan")
    db.record_message(contact_id=contact["id"], platform="whatsapp", direction="inbound", sender_type="customer", external_msg_id="m1", content="আসসালামু আলাইকুম, খরচ কত?")
    db.record_message(contact_id=contact["id"], platform="whatsapp", direction="outbound", sender_type="ai", external_msg_id="m2", content="ওয়ালাইকুমুস সালাম! বিস্তারিত জানাচ্ছি।")
    lead, _ = db.upsert_captured_lead(
        contact_id=contact["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Kamrul Hasan",
        phone="01711000111",
        address="Katkhal, Mithamain",
        product="Cosmetic Device Circumcision",
        notes="Visit on 2026-12-31 morning",
    )
    assert lead["id"] > 0

    r = client.get(f"/api/intelligence/contacts/{contact['id']}/dossier")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["contact"]["display_name"] == "Kamrul Hasan"
    assert data["is_placeholder_name"] is False
    assert len(data["leads"]) == 1
    assert data["leads"][0]["phone"] == "01711000111"
    assert data["message_stats"]["total"] == 2
    assert data["message_stats"]["inbound"] == 1
    assert data["message_stats"]["outbound"] == 1

    # Verify Inbox UI HTML contains Rename & Dossier controls
    index_html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert 'id="thread-rename-btn"' in index_html
    assert 'id="thread-dossier-btn"' in index_html
    assert 'id="thread-dossier-panel"' in index_html


def test_feature3_clinic_holiday_and_daily_slot_limit_guard(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    today = datetime.now(timezone.utc).date()
    tomorrow = (today + timedelta(days=1)).isoformat()
    day2 = (today + timedelta(days=2)).isoformat()
    day3 = (today + timedelta(days=3)).isoformat()

    # Configure closed date on tomorrow and daily limit = 1
    r = client.post(
        "/api/intelligence/clinic-schedule",
        json={
            "closed_dates": [tomorrow],
            "daily_slot_limit": 1,
            "custom_notice": "ঈদের ছুটিতে ক্লিনিক বন্ধ থাকবে।",
        },
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["ok"] is True
    assert tomorrow in payload["closed_dates"]
    assert payload["daily_slot_limit"] == 1

    # Book 1 appointment on day2 -> day2 becomes full
    c = db.upsert_contact("whatsapp", "8801711223344", "Patient One")
    db.upsert_captured_lead(
        contact_id=c["id"],
        platform="whatsapp",
        lead_type="appointment",
        customer_name="Patient One",
        phone="01711223344",
        address="Mithamain",
        product="Circumcision",
        notes=f"Appointment date {day2}",
    )

    settings = db.get_all_settings(masked=False)
    avail_tomorrow = clinic_schedule_guard.check_date_availability(db, settings, tomorrow)
    assert avail_tomorrow["available"] is False
    assert avail_tomorrow["reason"] == "closed_holiday"

    avail_day2 = clinic_schedule_guard.check_date_availability(db, settings, day2)
    assert avail_day2["available"] is False
    assert avail_day2["reason"] == "daily_slot_limit_reached"
    assert avail_day2["remaining_slots"] == 0
    assert avail_day2["next_available_date"] == day3

    prompt_ctx = clinic_schedule_guard.build_schedule_guard_prompt_context(db, settings)
    assert "CLINIC SCHEDULE & SLOT GUARD" in prompt_ctx
    assert tomorrow in prompt_ctx
    assert day2 in prompt_ctx
    assert "ঈদের ছুটিতে" in prompt_ctx

    # GET endpoint works and returns 7-day matrix
    r2 = client.get("/api/intelligence/clinic-schedule?days=7")
    assert r2.status_code == 200, r2.text
    assert len(r2.json()["days"]) == 7


def test_feature4_wa_bridge_live_health_and_queue_monitor(
    tmp_path: Path, monkeypatch
) -> None:
    client, db = _make_client(tmp_path)

    # Unconfigured by default
    r0 = client.get("/api/intelligence/wa-bridge/health?probe_live=false")
    assert r0.status_code == 200, r0.text
    assert r0.json()["health_state"] == "unconfigured"

    # Configure bridge URL and mock live probe
    db.update_settings(
        {
            "whatsapp_provider": "qr_bridge",
            "whatsapp_qr_bridge_url": "http://127.0.0.1:3099",
            "whatsapp_qr_bridge_secret": "bridge-secret-xyz",
        }
    )

    async def fake_bridge_status(*, bridge_url, bridge_secret, timeout=5.0):
        return {
            "ok": True,
            "connected": True,
            "status": "connected",
            "phone": "8801711999888",
        }

    monkeypatch.setattr(whatsapp_qr_bridge, "get_qr_bridge_status", fake_bridge_status)

    r1 = client.get("/api/intelligence/wa-bridge/health?probe_live=true")
    assert r1.status_code == 200, r1.text
    data = r1.json()
    assert data["health_state"] == "healthy"
    assert data["live"]["connected"] is True
    assert data["live"]["phone"] == "8801711999888"
    assert data["queue"]["pending_wa_retries"] == 0


def test_feature5_safe_kb_settings_json_export_import_and_intelligence_ui(
    tmp_path: Path,
) -> None:
    client, db = _make_client(tmp_path)
    db.update_settings(
        {
            "business_name": "Katkhal Device Cosmetic Circumcision Center",
            "llm_api_key": "SUPER_SECRET_API_KEY_999",
            "messenger_page_token": "SUPER_SECRET_FB_TOKEN_999",
            "clinic_daily_slot_limit": "8",
        }
    )
    db.create_kb(
        title="Clinic Location",
        category="Location",
        keywords="location, address, katkhal",
        content="কাটখাল, মিঠামইন, কিশোরগঞ্জ।",
        enabled=True,
    )

    # Export bundle must strip all secrets
    r_exp = client.get("/api/intelligence/export/bundle")
    assert r_exp.status_code == 200, r_exp.text
    bundle = r_exp.json()
    assert bundle["schema_version"] == "1.0"
    assert bundle["redacted_secret_keys_count"] >= 5
    assert "llm_api_key" not in bundle["settings"]
    assert "messenger_page_token" not in bundle["settings"]
    assert "SUPER_SECRET_API_KEY_999" not in str(bundle)
    assert bundle["settings"]["business_name"] == "Katkhal Device Cosmetic Circumcision Center"
    assert len(bundle["knowledge_base"]) >= 1

    # Import bundle with an injected secret key -> secret key MUST be ignored!
    tampered_bundle = {
        "settings": {
            "business_name": "Updated Clinic Name",
            "llm_api_key": "HACKED_KEY",
            "clinic_daily_slot_limit": "12",
        },
        "knowledge_base": [
            {
                "title": "Clinic Location",
                "category": "Location",
                "keywords": "location",
                "content": "কাটখাল, মিঠামইন, কিশোরগঞ্জ।",
                "enabled": True,
            },
            {
                "title": "Aftercare Guide",
                "category": "Medical",
                "keywords": "aftercare, care",
                "content": "অপারেশনের পর ৩ দিন পরিষ্কার ও শুকনো রাখুন।",
                "enabled": True,
            },
        ],
    }

    r_imp = client.post(
        "/api/intelligence/import/bundle",
        json={"bundle": tampered_bundle, "mode": "merge"},
    )
    assert r_imp.status_code == 200, r_imp.text
    res = r_imp.json()
    assert res["ok"] is True
    assert res["settings_updated"] == 2
    assert res["settings_ignored"] == 1
    assert "llm_api_key" in res["ignored_keys"]
    assert res["kb_added"] == 1
    assert res["kb_skipped"] == 1

    # Verify original secret was NOT overwritten
    fresh = db.get_all_settings(masked=False)
    assert fresh["llm_api_key"] == "SUPER_SECRET_API_KEY_999"
    assert fresh["business_name"] == "Updated Clinic Name"
    assert fresh["clinic_daily_slot_limit"] == "12"

    # Verify /intelligence HTML renders new v2.23.0 cards + preserves legacy marker
    r_ui = client.get("/intelligence")
    assert r_ui.status_code == 200
    assert "OmniAI Hub v2.0" in r_ui.text
    assert "Clinic Holiday &amp; Daily Slot Guard" in r_ui.text
    assert "WhatsApp QR Bridge &amp; Queue" in r_ui.text
    assert "KB &amp; Settings Safe JSON Backup" in r_ui.text
