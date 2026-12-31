"""Tests for Facebook Messenger real customer name resolution & 1-click sync (v2.21.0)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import __version__, contact_profile
from app.database import Database
from app.intelligence_hub import create_intelligence_router


def test_version_at_least_2_21_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 21, 0)


def test_fb_profile_omits_invalid_name_field_and_resolves_first_last(tmp_path: Path):
    contact_profile.clear_profile_cache()
    db = Database(tmp_path / "fb_fields.db")
    db.update_settings({"messenger_page_token": "EAA_VALID_TOKEN", "messenger_page_id": "100200300"})
    settings = db.get_all_settings(masked=False)
    contact = db.upsert_contact("messenger", "9988776655", "FB User 776655")

    seen_fields: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_fields.append(request.url.params.get("fields", ""))
        return httpx.Response(200, json={"first_name": "Ariful", "last_name": "Islam"})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            updated = await contact_profile.enrich_contact_identity(db, contact, settings, http_client=client)
            assert updated["display_name"] == "Ariful Islam"

    asyncio.run(_run())
    assert seen_fields == ["first_name,last_name,profile_pic"]


def test_fb_profile_falls_back_to_page_conversations_participants(tmp_path: Path):
    contact_profile.clear_profile_cache()
    db = Database(tmp_path / "fb_conv_fallback.db")
    db.update_settings({"messenger_page_token": "EAA_VALID_TOKEN", "messenger_page_id": "100200300"})
    settings = db.get_all_settings(masked=False)
    contact = db.upsert_contact("messenger", "7766554433", "FB User 554433")

    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "/100200300/conversations" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "participants": {
                                "data": [
                                    {"id": "100200300", "name": "Katkhal Clinic"},
                                    {"id": "7766554433", "name": "Md Kamrul Hasan"},
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            400,
            json={"error": {"code": 100, "message": "Unsupported get request"}},
        )

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            updated = await contact_profile.enrich_contact_identity(db, contact, settings, http_client=client)
            assert updated["display_name"] == "Md Kamrul Hasan"

    asyncio.run(_run())
    assert len(urls) == 2
    assert "/100200300/conversations" in urls[1]


def test_fb_profile_failure_logs_reason_and_batch_refresh_works(tmp_path: Path):
    contact_profile.clear_profile_cache()
    db = Database(tmp_path / "fb_batch.db")
    db.update_settings({"messenger_page_token": "EAA_VALID_TOKEN", "messenger_page_id": "100200300"})
    settings = db.get_all_settings(masked=False)
    c1 = db.upsert_contact("messenger", "1010101010", "FB User 101010")
    c2 = db.upsert_contact("messenger", "2020202020", "Already Named")

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 200, "message": "Permissions error"}})

    async def _run_fail() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
            res = await contact_profile.enrich_contact_identity(db, c1, settings, http_client=client)
            assert res["display_name"] == "FB User 101010"

    asyncio.run(_run_fail())
    logs = db.list_webhook_logs(limit=10)
    assert any(l["event_type"] == "profile_lookup_failed" and "Permissions error" in l["summary"] for l in logs)

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"first_name": "Sabbir", "last_name": "Hossain"})

    async def _run_batch() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
            stats = await contact_profile.refresh_placeholder_messenger_names(db, settings, http_client=client)
            assert stats == {"checked": 1, "resolved": 1, "failed": 0}

    asyncio.run(_run_batch())
    assert db.get_contact(c1["id"])["display_name"] == "Sabbir Hossain"
    assert db.get_contact(c2["id"])["display_name"] == "Already Named"


def test_intelligence_refresh_fb_names_endpoint_rbac_and_ui(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "fb_api_v221.db")
    state = {"role": "admin"}

    def require_auth():
        return {"username": "staff1", "role": state["role"]}

    def require_admin():
        if state["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return {"username": "admin", "role": "admin"}

    async def fake_refresh(repo, settings, limit=25):
        return {"checked": 3, "resolved": 2, "failed": 1}

    monkeypatch.setattr(contact_profile, "refresh_placeholder_messenger_names", fake_refresh)

    app = FastAPI()
    app.include_router(create_intelligence_router(db, require_auth, require_admin))
    client = TestClient(app)

    r = client.post("/api/intelligence/contacts/refresh-fb-names")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "checked": 3, "resolved": 2, "failed": 1}

    aud = client.get("/api/intelligence/audit-trail").json()["events"]
    assert any(ev["event_type"] == "fb_names_refresh" for ev in aud)

    state["role"] = "agent"
    assert client.post("/api/intelligence/contacts/refresh-fb-names").status_code == 403

    page = client.get("/intelligence")
    assert page.status_code == 200
    assert "refreshFbNames()" in page.text
    assert 'id="refresh-fb-btn"' in page.text
