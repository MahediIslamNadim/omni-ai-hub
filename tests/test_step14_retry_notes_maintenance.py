"""Step 14 tests: Failed Message Retry, Internal CRM Notes, Chat Export & DB Maintenance (v1.14.0)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import create_app


def _setup_admin(client: TestClient) -> None:
    res = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert res.status_code == 200, res.text


def test_contact_notes_and_transcript_export_txt_json(tmp_path: Path) -> None:
    db_file = tmp_path / "omni_step14_notes.db"
    app = create_app(db_path=db_file)
    with TestClient(app) as client:
        _setup_admin(client)
        db = app.state.db

        contact = db.upsert_contact("whatsapp", "8801712345678", "Rahim Uddin")
        db.update_contact_tags(contact["id"], "vip, repeat")
        db.record_message(
            contact_id=contact["id"],
            platform="whatsapp",
            direction="inbound",
            sender_type="customer",
            content="ভাই ডেলিভারি চার্জ কত?",
            status="received",
        )
        db.record_message(
            contact_id=contact["id"],
            platform="whatsapp",
            direction="outbound",
            sender_type="ai",
            content="ঢাকার ভেতরে ৬০ টাকা এবং বাইরে ১২০ টাকা।",
            status="sent",
        )

        # Save internal staff note
        res_note = client.patch(
            f"/api/contacts/{contact['id']}/notes",
            json={"notes": "Prefers afternoon delivery after 4 PM. Paid 200 BDT advance."},
        )
        assert res_note.status_code == 200, res_note.text
        assert "Paid 200 BDT advance" in res_note.json()["notes"]

        # 404 on unknown contact
        assert client.patch("/api/contacts/99999/notes", json={"notes": "x"}).status_code == 404
        assert client.get("/api/contacts/99999/export?format=txt").status_code == 404

        # Export TXT transcript
        res_txt = client.get(f"/api/contacts/{contact['id']}/export?format=txt")
        assert res_txt.status_code == 200
        assert "attachment; filename=\"omni-chat-whatsapp-8801712345678.txt\"" in res_txt.headers.get(
            "content-disposition", ""
        )
        body_txt = res_txt.text
        assert "Rahim Uddin" in body_txt
        assert "vip,repeat" in body_txt
        assert "Paid 200 BDT advance" in body_txt
        assert "ভাই ডেলিভারি চার্জ কত?" in body_txt
        assert "ঢাকার ভেতরে ৬০ টাকা" in body_txt

        # Export JSON transcript
        res_json = client.get(f"/api/contacts/{contact['id']}/export?format=json")
        assert res_json.status_code == 200
        assert "attachment; filename=\"omni-chat-whatsapp-8801712345678.json\"" in res_json.headers.get(
            "content-disposition", ""
        )
        data = res_json.json()
        assert data["contact"]["notes"].startswith("Prefers afternoon delivery")
        assert len(data["messages"]) == 2


def test_failed_message_list_and_retry_flow(tmp_path: Path) -> None:
    db_file = tmp_path / "omni_step14_retry.db"
    app = create_app(db_path=db_file)
    with TestClient(app) as client:
        _setup_admin(client)
        db = app.state.db
        db.update_settings(
            {
                "whatsapp_phone_number_id": "100200300",
                "whatsapp_access_token": "wa_test_token",
                "messenger_page_token": "fb_test_token",
            }
        )

        wa_contact = db.upsert_contact("whatsapp", "8801811112222", "Karim")
        fb_contact = db.upsert_contact("messenger", "psid_998877", "Nadia")

        in_msg = db.record_message(
            contact_id=wa_contact["id"],
            platform="whatsapp",
            direction="inbound",
            sender_type="customer",
            content="Hello",
            status="received",
        )
        failed_wa = db.record_message(
            contact_id=wa_contact["id"],
            platform="whatsapp",
            direction="outbound",
            sender_type="ai",
            content="Your order is confirmed!",
            status="failed",
            error_detail="HTTP 503 temporary outage",
        )
        failed_fb = db.record_message(
            contact_id=fb_contact["id"],
            platform="messenger",
            direction="outbound",
            sender_type="human",
            content="Sending tracking ID shortly.",
            status="failed",
            error_detail="Timeout",
        )

        # List failed messages
        res_list = client.get("/api/messages/failed")
        assert res_list.status_code == 200
        failed_items = res_list.json()
        assert len(failed_items) == 2
        assert {item["id"] for item in failed_items} == {failed_wa["id"], failed_fb["id"]}

        # Reject retrying inbound message or unknown ID
        assert client.post(f"/api/messages/{in_msg['id']}/retry").status_code == 400
        assert client.post("/api/messages/999999/retry").status_code == 404

        # First retry fails again -> 502 and updates error_detail
        with patch(
            "app.main.meta_client.send_whatsapp_text",
            new=AsyncMock(side_effect=RuntimeError("Meta rate limit 429")),
        ):
            res_fail = client.post(f"/api/messages/{failed_wa['id']}/retry")
            assert res_fail.status_code == 502
            updated_fail = db.get_message(failed_wa["id"])
            assert updated_fail["status"] == "failed"
            assert "429" in updated_fail["error_detail"]

        # Second retry succeeds -> 200, status='sent', error_detail cleared
        with patch(
            "app.main.meta_client.send_whatsapp_text",
            new=AsyncMock(return_value=["wamid.retry_ok_123"]),
        ) as mock_wa:
            res_ok = client.post(f"/api/messages/{failed_wa['id']}/retry")
            assert res_ok.status_code == 200, res_ok.text
            payload = res_ok.json()
            assert payload["ok"] is True
            assert payload["message"]["status"] == "sent"
            assert payload["message"]["error_detail"] == ""
            assert payload["message"]["external_msg_id"] == "wamid.retry_ok_123"
            mock_wa.assert_awaited_once()

        # Cannot retry an already-sent message
        assert client.post(f"/api/messages/{failed_wa['id']}/retry").status_code == 400

        # Retry Messenger failed message
        with patch(
            "app.main.meta_client.send_messenger_text",
            new=AsyncMock(return_value=["mid.fb_retry_456"]),
        ) as mock_fb:
            res_fb = client.post(f"/api/messages/{failed_fb['id']}/retry")
            assert res_fb.status_code == 200
            assert res_fb.json()["message"]["status"] == "sent"
            mock_fb.assert_awaited_once()

        # Failed queue is now empty
        assert client.get("/api/messages/failed").json() == []


def test_storage_maintenance_status_and_retention_cleanup_rbac(tmp_path: Path) -> None:
    db_file = tmp_path / "omni_step14_maint.db"
    app = create_app(db_path=db_file)
    with TestClient(app) as client:
        _setup_admin(client)
        db = app.state.db

        # Create an Agent user and verify Agent is blocked (403) from maintenance endpoints
        res_u = client.post(
            "/api/users",
            json={
                "username": "agent_maint",
                "password": "AgentPassword123!",
                "role": "agent",
                "display_name": "Support Agent",
            },
        )
        assert res_u.status_code == 201

        # Seed old + recent webhook logs, LLM logs, and expired + active revoked tokens
        now_dt = datetime.now(timezone.utc)
        old_ts = (now_dt - timedelta(days=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent_ts = (now_dt - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        expired_ts = (now_dt - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future_ts = (now_dt + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")

        with db.connect() as conn:
            conn.execute(
                "INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at) VALUES (?, ?, ?, ?, ?)",
                ("whatsapp", "inbound", 200, "old log", old_ts),
            )
            conn.execute(
                "INSERT INTO webhook_logs (platform, event_type, status_code, summary, created_at) VALUES (?, ?, ?, ?, ?)",
                ("whatsapp", "inbound", 200, "recent log", recent_ts),
            )
            conn.execute(
                """
                INSERT INTO llm_usage_logs
                  (platform, route_used, provider_used, model_used, status, tokens_used, latency_ms, fallback_reason, error_detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("whatsapp", "text", "primary", "test-model", "ok", 100, 250, "", "", old_ts),
            )
            conn.execute(
                """
                INSERT INTO llm_usage_logs
                  (platform, route_used, provider_used, model_used, status, tokens_used, latency_ms, fallback_reason, error_detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("whatsapp", "text", "primary", "test-model", "ok", 120, 200, "", "", recent_ts),
            )
            conn.execute(
                "INSERT INTO revoked_tokens (jti, expires_at, revoked_at) VALUES (?, ?, ?)",
                ("jti_expired_1", expired_ts, old_ts),
            )
            conn.execute(
                "INSERT INTO revoked_tokens (jti, expires_at, revoked_at) VALUES (?, ?, ?)",
                ("jti_active_1", future_ts, recent_ts),
            )

        # Admin checks maintenance status
        res_status = client.get("/api/maintenance/status")
        assert res_status.status_code == 200
        st = res_status.json()
        assert st["db_size_bytes"] > 0
        assert st["table_counts"]["webhook_logs"] >= 2
        assert st["table_counts"]["llm_usage_logs"] == 2
        assert st["table_counts"]["revoked_tokens"] == 2

        # Admin runs retention cleanup
        res_clean = client.post(
            "/api/maintenance/cleanup",
            json={
                "webhook_logs_days": 30,
                "llm_logs_days": 90,
                "prune_revoked_tokens": True,
                "wal_checkpoint": True,
            },
        )
        assert res_clean.status_code == 200, res_clean.text
        cl = res_clean.json()
        assert cl["deleted_webhook_logs"] == 1
        assert cl["deleted_llm_logs"] == 1
        assert cl["deleted_revoked_tokens"] == 1
        assert cl["wal_checkpointed"] is True
        assert cl["storage"]["table_counts"]["llm_usage_logs"] == 1
        assert cl["storage"]["table_counts"]["revoked_tokens"] == 1

        # Verify Agent cannot access maintenance endpoints
        with TestClient(app) as agent_client:
            res_login = agent_client.post(
                "/api/auth/login",
                json={"username": "agent_maint", "password": "AgentPassword123!"},
            )
            assert res_login.status_code == 200
            assert agent_client.get("/api/maintenance/status").status_code == 403
            assert (
                agent_client.post(
                    "/api/maintenance/cleanup",
                    json={"webhook_logs_days": 30, "llm_logs_days": 90},
                ).status_code
                == 403
            )
