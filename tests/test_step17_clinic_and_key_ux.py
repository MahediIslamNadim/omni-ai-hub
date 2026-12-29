"""Step 17 (v1.17.0) tests: Medical-urgent handoff, appointment capture, secret sanitization, list-JSON errors & clinic preset."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.handoff import detect_handoff_trigger
from app.lead_extractor import extract_lead_from_chat
from app.llm_client import LLM_PROVIDER_PRESETS, _sanitize_http_error
from app.main import create_app
from app.security import SECRET_MASK


def _setup_admin(client: TestClient) -> None:
    res = client.post("/api/auth/setup", json={"username": "admin", "password": "strongpassword123"})
    assert res.status_code == 200


def test_medical_urgent_handoff_detection() -> None:
    t1 = detect_handoff_trigger("অপারেশনের পর একটু রক্তপাত হচ্ছে, কী করব?")
    assert t1 is not None
    assert t1.category == "medical_urgent"

    t2 = detect_handoff_trigger("Doctor er sathe kotha bolte chai, bacchar fule geche")
    assert t2 is not None
    assert t2.category == "medical_urgent"

    t3 = detect_handoff_trigger("Post-op bleeding issue, please help")
    assert t3 is not None
    assert t3.category == "medical_urgent"

    # Normal inquiry should not trigger handoff
    assert detect_handoff_trigger("ডিভাইস মুসলমানির খরচ কত এবং ঠিকানা কোথায়?") is None


def test_appointment_serial_lead_extraction() -> None:
    lead = extract_lead_from_chat(
        current_message="নাম: করিম উদ্দিন, বাচ্চার বয়স ৫ বছর, শুক্রবার সিরিয়াল নিতে চাই। ফোন ০১৭১১-২২৩৩৪৪, ঠিকানা: কাটখাল বাজার",
        contact_display_name="Karim",
    )
    assert lead is not None
    assert lead.lead_type == "appointment"
    assert lead.phone == "01711223344"
    assert "করিম" in lead.customer_name
    assert "5 বছর" in lead.product
    assert "শুক্রবার" in lead.product

    # Existing e-commerce order extraction stays intact
    order = extract_lead_from_chat(
        current_message="আমি ২টা টি-শার্ট অর্ডার করতে চাই, ফোন 01812345678, ঠিকানা: ধানমন্ডি ঢাকা",
        contact_display_name="Nabil",
    )
    assert order is not None
    assert order.lead_type == "order"
    assert order.phone == "01812345678"


def test_secret_mask_bullet_stripping_and_gemini_preset(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test_step17_secrets.db")
    with TestClient(app) as client:
        _setup_admin(client)

        # Simulate accidental paste onto masked bullets ("••••••••AIzaTestKey999")
        res = client.put("/api/settings", json={"llm_api_key": f"{SECRET_MASK}AIzaTestKey999"})
        assert res.status_code == 200
        assert res.json()["llm_api_key"] == SECRET_MASK

        # Stored decrypted value must be clean without bullet prefix
        decrypted = app.state.db.get_all_settings(masked=False)["llm_api_key"]
        assert decrypted == "AIzaTestKey999"

        # Sending SECRET_MASK alone preserves existing secret
        res2 = client.put("/api/settings", json={"llm_api_key": SECRET_MASK, "business_name": "Clinic Test"})
        assert res2.status_code == 200
        assert app.state.db.get_all_settings(masked=False)["llm_api_key"] == "AIzaTestKey999"

    # Gemini preset uses updated gemini-3.5-flash-lite
    gemini_preset = next(p for p in LLM_PROVIDER_PRESETS if p["id"] == "gemini")
    assert gemini_preset["models"]["primary"] == "gemini-3.5-flash-lite"

    # List-wrapped Google JSON error is cleanly unwrapped
    raw_google_err = '[{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}]'
    sanitized = _sanitize_http_error(400, raw_google_err, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
    assert sanitized == "HTTP 400: Please pass a valid API key"


def test_clinic_preset_endpoint_idempotent_and_rbac(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test_step17_clinic.db")
    with TestClient(app) as client:
        _setup_admin(client)

        # Apply clinic preset first time
        r1 = client.post("/api/templates/clinic-preset")
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["ok"] is True
        assert "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার" in d1["business_name"]
        assert d1["kb_added"] == 4
        assert d1["comment_rules_added"] == 1

        # Second call is idempotent (no duplicate KB or comment rules)
        r2 = client.post("/api/templates/clinic-preset")
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["kb_added"] == 0
        assert d2["comment_rules_added"] == 0

        # Create an agent and confirm admin-only RBAC
        create_agent = client.post(
            "/api/users",
            json={"username": "staff1", "password": "staffpassword123", "role": "agent", "display_name": "Staff"},
        )
        assert create_agent.status_code == 201
        client.post("/api/auth/logout")
        login = client.post("/api/auth/login", json={"username": "staff1", "password": "staffpassword123"})
        assert login.status_code == 200

        r_forbidden = client.post("/api/templates/clinic-preset")
        assert r_forbidden.status_code == 403


def test_appointment_lead_persists_and_filters_in_sqlite(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test_step17_appt_db.db")
    with TestClient(app) as client:
        _setup_admin(client)
        created = client.post(
            "/api/leads",
            json={
                "lead_type": "appointment",
                "customer_name": "Karim Uddin",
                "phone": "01711223344",
                "product": "ডিভাইস কসমেটিক মুসলমানি | বয়স: 5 বছর | তারিখ: শুক্রবার",
                "address": "কাটখাল বাজার",
            },
        )
        assert created.status_code == 201
        assert created.json()["lead_type"] == "appointment"

        listed = client.get("/api/leads", params={"lead_type": "appointment"}).json()
        assert len(listed) == 1
        assert listed[0]["phone"] == "01711223344"
