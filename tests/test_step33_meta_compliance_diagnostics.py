"""Step 33 (v1.33.0) tests: Meta Compliance (/privacy, /data-deletion signed_request) & Live Messenger Diagnostics."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app import meta_compliance
from app.database import Database


def _make_router_app(tmp_path: Path) -> tuple[Database, TestClient]:
    db = Database(db_path=tmp_path / "test_step33.db")
    app = FastAPI()

    def _get_db() -> Database:
        return db

    def _require_admin(request: Request) -> dict:
        if request.headers.get("x-test-admin") != "1":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {"username": "admin", "role": "admin"}

    router = meta_compliance.create_meta_compliance_router(
        get_db=_get_db,
        require_admin=_require_admin,
    )
    app.include_router(router)
    return db, TestClient(app)


def _build_signed_request(payload: dict, secret: str) -> str:
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    encoded_payload = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), encoded_payload.encode("utf-8"), hashlib.sha256).digest()
    encoded_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{encoded_sig}.{encoded_payload}"


def test_public_privacy_and_data_deletion_pages_with_xss_escaping(tmp_path: Path) -> None:
    _, client = _make_router_app(tmp_path)
    with client:
        resp_privacy = client.get("/privacy")
        assert resp_privacy.status_code == 200
        assert "text/html" in resp_privacy.headers["content-type"]
        assert "Privacy Policy" in resp_privacy.text
        assert "/data-deletion" in resp_privacy.text

        resp_del = client.get("/data-deletion?code=<script>alert(1)</script>")
        assert resp_del.status_code == 200
        assert "<script>alert(1)</script>" not in resp_del.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp_del.text
        assert "Deletion Request Received" in resp_del.text


def test_meta_data_deletion_signed_request_callback_valid_and_invalid(tmp_path: Path) -> None:
    secret = "meta_super_secret_key_for_hmac"
    db, client = _make_router_app(tmp_path)
    db.update_settings({"meta_app_secret": secret})

    with client:
        sr = _build_signed_request(
            {"user_id": "1234567890", "algorithm": "HMAC-SHA256", "issued_at": 1735540000},
            secret,
        )
        resp = client.post(
            "/data-deletion",
            data={"signed_request": sr},
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["confirmation_code"].startswith("del_")
        assert data["url"].endswith(f"/data-deletion?code={data['confirmation_code']}")

        status_page = client.get(f"/data-deletion?code={data['confirmation_code']}")
        assert status_page.status_code == 200
        assert data["confirmation_code"] in status_page.text

        bad_sr = _build_signed_request({"user_id": "1234567890", "algorithm": "HMAC-SHA256"}, "wrong-secret")
        bad_resp = client.post("/data-deletion", json={"signed_request": bad_sr})
        assert bad_resp.status_code == 403

        missing_resp = client.post("/data-deletion", json={})
        assert missing_resp.status_code == 400


def test_parse_meta_signed_request_edge_cases() -> None:
    secret = "edge_secret"
    sr_bad_algo = _build_signed_request({"user_id": "1", "algorithm": "MD5"}, secret)
    try:
        meta_compliance.parse_meta_signed_request(sr_bad_algo, secret)
        raise AssertionError("Expected ValueError for unsupported algorithm")
    except ValueError as exc:
        assert "Unsupported" in str(exc)

    try:
        meta_compliance.parse_meta_signed_request("not_a_signed_request", secret)
        raise AssertionError("Expected ValueError for missing dot")
    except ValueError as exc:
        assert "Malformed" in str(exc)


def test_meta_diagnostics_and_one_click_messenger_subscribe(tmp_path: Path) -> None:
    db, client = _make_router_app(tmp_path)
    admin_headers = {"x-test-admin": "1"}

    with client:
        assert client.get("/api/meta/diagnostics").status_code == 401
        assert client.post("/api/meta/messenger/subscribe").status_code == 401

        missing_sub = client.post("/api/meta/messenger/subscribe", headers=admin_headers)
        assert missing_sub.status_code == 400

        db.update_settings(
            {
                "ai_master_enabled": "true",
                "messenger_enabled": "true",
                "messenger_page_id": "1527857250391383",
                "messenger_page_token": "EAAG_dummy_page_token",
                "meta_app_secret": "meta_secret_xyz",
                "meta_verify_token": "verify_tok_123",
                "wa_qr_enabled": "true",
            }
        )

        with patch.object(
            meta_compliance,
            "fetch_page_subscribed_apps",
            new=AsyncMock(return_value=(True, [], "Page is reachable, but no webhook fields are currently subscribed.")),
        ):
            diag = client.get("/api/meta/diagnostics?check_live=true", headers=admin_headers)
            assert diag.status_code == 200, diag.text
            body = diag.json()
            assert body["overall_status"] == "incomplete"
            sub_check = next(c for c in body["checks"] if c["id"] == "messenger_page_subscription")
            assert sub_check["status"] == "error"
            assert body["urls"]["privacy_url"].endswith("/privacy")
            assert body["urls"]["data_deletion_url"].endswith("/data-deletion")

        with patch(
            "app.meta_oauth.subscribe_page_webhook",
            new=AsyncMock(return_value=(True, "Subscribed")),
        ) as mock_sub:
            sub_resp = client.post(
                "/api/meta/messenger/subscribe",
                json={"include_feed": True},
                headers=admin_headers,
            )
            assert sub_resp.status_code == 200, sub_resp.text
            sub_data = sub_resp.json()
            assert sub_data["ok"] is True
            assert sub_data["page_id"] == "1527857250391383"
            assert sub_data["subscribed_fields"] == ["messages", "messaging_postbacks", "feed"]
            mock_sub.assert_awaited_once()

        with patch.object(
            meta_compliance,
            "fetch_page_subscribed_apps",
            new=AsyncMock(return_value=(True, ["messages", "messaging_postbacks"], "Subscribed fields: messages, messaging_postbacks")),
        ):
            diag2 = client.get("/api/meta/diagnostics?check_live=true", headers=admin_headers)
            assert diag2.status_code == 200
            body2 = diag2.json()
            sub_check2 = next(c for c in body2["checks"] if c["id"] == "messenger_page_subscription")
            assert sub_check2["status"] == "ok"
            assert "messages" in sub_check2["subscribed_fields"]
