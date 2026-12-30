"""Step 28 tests: Meta One-Click OAuth Connect (Facebook Page + WhatsApp Business Cloud API)."""

from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from app import meta_oauth
from app.main import create_app


def _setup_admin_client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "oauth_test.db")
    client = TestClient(app)
    resp = client.post(
        "/api/auth/setup",
        json={"username": "nadim", "password": "StrongPassword123!"},
    )
    assert resp.status_code == 200
    return client


def test_meta_oauth_state_store_is_single_use_and_discovery_masks_tokens():
    state_store = meta_oauth.OAuthStateStore(ttl_seconds=300)
    token = state_store.create(redirect_uri="https://clinic.example.com/api/meta/oauth/callback", username="nadim")
    rec = state_store.consume(token)
    assert rec is not None
    assert rec.username == "nadim"
    assert state_store.consume(token) is None

    disc_store = meta_oauth.OAuthDiscoveryStore(ttl_seconds=300)
    sess = disc_store.save(
        username="nadim",
        user_access_token="SECRET_USER_TOKEN",
        pages=[
            meta_oauth.DiscoveredPage(
                id="p1",
                name="Katkhal Clinic",
                category="Medical",
                access_token="SECRET_PAGE_TOKEN",
            )
        ],
        whatsapp_numbers=[
            meta_oauth.DiscoveredWhatsAppNumber(
                waba_id="waba1",
                waba_name="Katkhal WABA",
                phone_number_id="ph1",
                display_phone_number="+880 1711-000000",
                verified_name="Katkhal Clinic",
            )
        ],
    )
    pub = sess.public_dict()
    assert "SECRET_USER_TOKEN" not in str(pub)
    assert "SECRET_PAGE_TOKEN" not in str(pub)
    assert pub["pages"][0]["id"] == "p1"
    assert pub["whatsapp_numbers"][0]["phone_number_id"] == "ph1"


def test_meta_oauth_url_builder_includes_required_scopes():
    url = meta_oauth.build_meta_oauth_url(
        app_id="123456789",
        redirect_uri="https://clinic.example.com/api/meta/oauth/callback",
        state="state_abc",
    )
    assert url.startswith("https://www.facebook.com/v21.0/dialog/oauth?")
    assert "client_id=123456789" in url
    assert "whatsapp_business_messaging" in url
    assert "pages_messaging" in url
    assert "state=state_abc" in url


def _require_oauth_routes(client: TestClient) -> None:
    paths = {getattr(r, "path", "") for r in client.app.routes}
    if "/api/meta/oauth/start" not in paths:
        pytest.skip("Run `python3 scripts/apply_meta_oauth_patch.py` to wire Meta OAuth routes into app/main.py")


def test_meta_oauth_start_requires_app_id_and_secret(tmp_path: Path):
    client = _setup_admin_client(tmp_path)
    _require_oauth_routes(client)

    res_missing = client.get("/api/meta/oauth/start")
    assert res_missing.status_code == 400
    assert "Meta App ID" in res_missing.json()["detail"]

    client.put(
        "/api/settings",
        json={"meta_app_id": "9988776655", "meta_app_secret": "super_secret_abc"},
    )
    res_ok = client.get(
        "/api/meta/oauth/start",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "clinic.example.com"},
    )
    assert res_ok.status_code == 200
    data = res_ok.json()
    assert data["redirect_uri"] == "https://clinic.example.com/api/meta/oauth/callback"
    assert "https://www.facebook.com/v21.0/dialog/oauth?" in data["auth_url"]
    assert "client_id=9988776655" in data["auth_url"]
    assert len(data["state"]) >= 20


def test_meta_oauth_end_to_end_connect_saves_tokens_and_subscribes_webhooks(tmp_path: Path, monkeypatch):
    client = _setup_admin_client(tmp_path)
    _require_oauth_routes(client)
    client.put(
        "/api/settings",
        json={"meta_app_id": "1122334455", "meta_app_secret": "secret_xyz"},
    )

    async def fake_exchange(**kwargs):
        assert kwargs["code"] == "auth_code_123"
        return "LONG_LIVED_USER_TOKEN_999"

    async def fake_discover(**kwargs):
        assert kwargs["user_access_token"] == "LONG_LIVED_USER_TOKEN_999"
        return (
            [
                meta_oauth.DiscoveredPage(
                    id="page_katkhal_01",
                    name="কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
                    category="Medical Center",
                    access_token="NEVER_EXPIRING_PAGE_TOKEN_777",
                )
            ],
            [
                meta_oauth.DiscoveredWhatsAppNumber(
                    waba_id="waba_888",
                    waba_name="Katkhal Clinic WABA",
                    phone_number_id="wa_phone_555",
                    display_phone_number="+880 1711-000000",
                    verified_name="Katkhal Clinic",
                )
            ],
        )

    subscribed_calls = []

    async def fake_sub_page(**kwargs):
        subscribed_calls.append(("page", kwargs["page_id"]))
        return True, "Page webhook subscribed"

    async def fake_sub_waba(**kwargs):
        subscribed_calls.append(("waba", kwargs["waba_id"]))
        return True, "WhatsApp webhook subscribed"

    monkeypatch.setattr(meta_oauth, "exchange_code_for_long_lived_token", fake_exchange)
    monkeypatch.setattr(meta_oauth, "discover_meta_assets", fake_discover)
    monkeypatch.setattr(meta_oauth, "subscribe_page_webhook", fake_sub_page)
    monkeypatch.setattr(meta_oauth, "subscribe_waba_webhook", fake_sub_waba)

    start = client.get("/api/meta/oauth/start").json()
    state_token = start["state"]

    cb = client.get(f"/api/meta/oauth/callback?code=auth_code_123&state={state_token}")
    assert cb.status_code == 200
    assert "meta_oauth_complete" in cb.text

    cb_replay = client.get(f"/api/meta/oauth/callback?code=auth_code_123&state={state_token}")
    assert "meta_oauth_error" in cb_replay.text

    m = re.search(r'"session_id":\s*"([^"]+)"', cb.text)
    assert m is not None
    session_id = m.group(1)

    sess_res = client.get(f"/api/meta/oauth/session/{session_id}")
    assert sess_res.status_code == 200
    sess_body = sess_res.json()
    assert "NEVER_EXPIRING_PAGE_TOKEN_777" not in sess_res.text
    assert "LONG_LIVED_USER_TOKEN_999" not in sess_res.text
    assert sess_body["pages"][0]["id"] == "page_katkhal_01"
    assert sess_body["whatsapp_numbers"][0]["phone_number_id"] == "wa_phone_555"

    conn_res = client.post(
        "/api/meta/oauth/connect",
        json={
            "session_id": session_id,
            "page_id": "page_katkhal_01",
            "whatsapp_phone_number_id": "wa_phone_555",
            "subscribe_webhooks": True,
        },
    )
    assert conn_res.status_code == 200
    conn_data = conn_res.json()
    assert conn_data["ok"] is True
    assert conn_data["webhook_results"]["messenger"]["ok"] is True
    assert conn_data["webhook_results"]["whatsapp"]["ok"] is True
    assert ("page", "page_katkhal_01") in subscribed_calls
    assert ("waba", "waba_888") in subscribed_calls

    settings_masked = client.get("/api/settings").json()
    assert settings_masked["messenger_page_id"] == "page_katkhal_01"
    assert settings_masked["messenger_page_token"] == "••••••••"
    assert settings_masked["whatsapp_phone_number_id"] == "wa_phone_555"
    assert settings_masked["whatsapp_access_token"] == "••••••••"

    assert client.get(f"/api/meta/oauth/session/{session_id}").status_code == 404


def test_meta_oauth_callback_handles_user_cancellation(tmp_path: Path):
    client = _setup_admin_client(tmp_path)
    _require_oauth_routes(client)
    cb = client.get("/api/meta/oauth/callback?error=access_denied&error_description=User+cancelled")
    assert cb.status_code == 200
    assert "meta_oauth_error" in cb.text
    assert "User cancelled" in cb.text
