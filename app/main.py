"""FastAPI application entrypoint for OmniAI Hub."""

from __future__ import annotations

import csv
import io
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import business_hours, kb_importer, llm_client, meta_client, telegram_client
from app.config import COOKIE_SECURE, SESSION_TTL_SECONDS
from app.database import Database
from app.debouncer import MessageDebouncer
from app.realtime import RealtimeHub
from app.comment_automation import extract_facebook_comments, process_facebook_comment
from app.processor import dispatch_ai_reply, enqueue_inbound_message, extract_meta_messages
from app.security import (
    create_session_token,
    hash_password,
    verify_meta_signature,
    verify_password,
    verify_session_token,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("omni_ai_hub")

SESSION_COOKIE_NAME = "omni_ai_session"
STATIC_DIR = Path(__file__).resolve().parent / "static"


class AuthCredentials(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)


class KBPayload(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(default="General", max_length=80)
    keywords: str = Field(default="", max_length=400)
    content: str = Field(..., min_length=2, max_length=8000)
    enabled: bool = True


class ManualSendPayload(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    pause_ai: bool = True


class TestLLMPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class ToggleAIPayload(BaseModel):
    paused: bool


class LeadCreatePayload(BaseModel):
    lead_type: str = Field(default="order")
    platform: str = Field(default="manual")
    customer_name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=240)
    product: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=500)


class LeadUpdatePayload(BaseModel):
    status: str | None = None
    lead_type: str | None = None
    customer_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=240)
    product: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=500)


class CommentRulePayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    post_id: str = Field(default="", max_length=120)
    keywords: str = Field(default="", max_length=400)
    public_reply: str = Field(default="", max_length=2000)
    private_dm: str = Field(default="", max_length=1900)
    enabled: bool = True


def _csv_safe(value: Any) -> str:
    """Prevent spreadsheet formula injection when exporting CSV cells."""
    text = str(value or "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def create_app(db_path: Path | str | None = None) -> FastAPI:
    db = Database(db_path=db_path)
    realtime = RealtimeHub()

    async def _on_debounce_flush(contact_id: int, merged_item: Any, merged_count: int) -> None:
        await dispatch_ai_reply(db, contact_id, merged_item, merged_count=merged_count, realtime=realtime)

    debouncer = MessageDebouncer(on_flush=_on_debounce_flush)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await debouncer.flush_all()

    app = FastAPI(title="OmniAI Hub", version="1.8.0", lifespan=lifespan)
    app.state.db = db
    app.state.debouncer = debouncer
    app.state.realtime = realtime

    def get_db() -> Database:
        return app.state.db

    def require_admin(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        payload = verify_session_token(token or "")
        if not payload:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
        return payload

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "omni-ai-hub"}

    @app.get("/api/auth/status")
    async def auth_status(request: Request, repo: Database = Depends(get_db)) -> dict[str, Any]:
        needs_setup = repo.admin_count() == 0
        token = request.cookies.get(SESSION_COOKIE_NAME)
        session = verify_session_token(token or "")
        return {
            "needs_setup": needs_setup,
            "authenticated": session is not None,
            "username": session["usr"] if session else None,
        }

    @app.post("/api/auth/setup")
    async def auth_setup(body: AuthCredentials, response: Response, repo: Database = Depends(get_db)) -> dict[str, Any]:
        if repo.admin_count() > 0:
            raise HTTPException(status_code=403, detail="Admin account already configured.")
        user = repo.create_admin(body.username, hash_password(body.password))
        token = create_session_token(user["id"], user["username"])
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
        )
        return {"authenticated": True, "username": user["username"]}

    @app.post("/api/auth/login")
    async def auth_login(body: AuthCredentials, response: Response, repo: Database = Depends(get_db)) -> dict[str, Any]:
        user = repo.get_admin_by_username(body.username)
        if not user or not verify_password(body.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        repo.touch_admin_login(user["id"])
        token = create_session_token(user["id"], user["username"])
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
        )
        return {"authenticated": True, "username": user["username"]}

    @app.post("/api/auth/logout")
    async def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(SESSION_COOKIE_NAME)
        return {"ok": True}

    @app.get("/webhook")
    async def meta_webhook_verify(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
        repo: Database = Depends(get_db),
    ) -> PlainTextResponse:
        settings = repo.get_all_settings(masked=False)
        expected = settings.get("meta_verify_token", "")
        if hub_mode == "subscribe" and expected and secrets.compare_digest(hub_verify_token, expected):
            repo.add_webhook_log("meta", "verify", 200, "Webhook verification succeeded")
            return PlainTextResponse(content=hub_challenge, status_code=200)
        repo.add_webhook_log("meta", "verify_failed", 403, "Invalid verify token")
        raise HTTPException(status_code=403, detail="Verification token mismatch.")

    @app.post("/webhook")
    async def meta_webhook_receive(
        request: Request,
        background_tasks: BackgroundTasks,
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        raw_body = await request.body()
        settings = repo.get_all_settings(masked=False)
        sig_header = request.headers.get("X-Hub-Signature-256")
        if not verify_meta_signature(raw_body, sig_header, settings.get("meta_app_secret", "")):
            repo.add_webhook_log("meta", "signature_invalid", 403, "Rejected invalid X-Hub-Signature-256")
            raise HTTPException(status_code=403, detail="Invalid Meta webhook signature.")

        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Malformed JSON payload.")

        messages = extract_meta_messages(payload)
        for item in messages:
            background_tasks.add_task(enqueue_inbound_message, repo, app.state.debouncer, item, app.state.realtime)

        comments = extract_facebook_comments(payload)
        for comment in comments:
            background_tasks.add_task(process_facebook_comment, repo, comment, app.state.realtime)

        if messages:
            repo.add_webhook_log(
                messages[0].platform,
                "webhook_received",
                200,
                f"Queued {len(messages)} inbound message(s)",
            )
        if comments:
            repo.add_webhook_log(
                "messenger",
                "comment_received",
                200,
                f"Queued {len(comments)} Facebook post comment(s)",
            )
        return {"status": "received", "queued": len(messages), "comments_queued": len(comments)}

    @app.get("/api/stats")
    async def api_stats(_: dict = Depends(require_admin), repo: Database = Depends(get_db)) -> dict[str, Any]:
        stats = repo.get_stats()
        stats["schedule_status"] = business_hours.evaluate_business_hours(repo.get_all_settings(masked=False)).to_dict()
        return stats

    @app.get("/api/schedule/status")
    async def api_schedule_status(_: dict = Depends(require_admin), repo: Database = Depends(get_db)) -> dict[str, Any]:
        return business_hours.evaluate_business_hours(repo.get_all_settings(masked=False)).to_dict()

    @app.get("/api/settings")
    async def api_get_settings(_: dict = Depends(require_admin), repo: Database = Depends(get_db)) -> dict[str, str]:
        return repo.get_all_settings(masked=True)

    @app.put("/api/settings")
    async def api_update_settings(
        updates: dict[str, Any],
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        return repo.update_settings(updates)

    @app.post("/api/settings/rotate-verify-token")
    async def api_rotate_verify_token(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        new_token = secrets.token_urlsafe(24)
        repo.update_settings({"meta_verify_token": new_token})
        return {"meta_verify_token": new_token}

    @app.post("/api/test-llm")
    async def api_test_llm(
        body: TestLLMPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        kb_entries = repo.list_kb(only_enabled=True)
        try:
            result = await llm_client.generate_ai_reply(
                settings=settings,
                kb_entries=kb_entries,
                history=[],
                user_message=body.message,
            )
            return {
                "ok": True,
                "reply": result.reply_text,
                "tokens_used": result.tokens_used,
                "latency_ms": result.latency_ms,
                "matched_kb": result.matched_kb_titles,
                "provider_used": result.provider_used,
                "model_used": result.model_used,
                "fallback_reason": result.fallback_reason,
            }
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @app.post("/api/test-telegram")
    async def api_test_telegram(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        bot_token = (settings.get("telegram_bot_token") or "").strip()
        chat_id = (settings.get("telegram_chat_id") or "").strip()
        if not bot_token or not chat_id:
            raise HTTPException(status_code=400, detail="Please save Telegram Bot Token and Chat ID first.")
        biz = settings.get("business_name", "OmniAI Hub")
        msg = f"✅ [TEST ALERT] {biz}\nOmniAI Hub Telegram notifications are connected and working!"
        try:
            await telegram_client.send_telegram_alert(bot_token=bot_token, chat_id=chat_id, text=msg)
            repo.add_webhook_log("telegram", "telegram_test", 200, "Sent test alert to Telegram")
            return {"ok": True, "detail": "Test alert sent to Telegram."}
        except Exception as exc:
            repo.add_webhook_log("telegram", "telegram_alert_error", 502, str(exc))
            raise HTTPException(status_code=502, detail=str(exc))

    @app.get("/api/kb")
    async def api_list_kb(_: dict = Depends(require_admin), repo: Database = Depends(get_db)) -> list[dict[str, Any]]:
        return repo.list_kb(only_enabled=False)

    @app.post("/api/kb", status_code=201)
    async def api_create_kb(
        body: KBPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        return repo.create_kb(body.title, body.category, body.keywords, body.content, body.enabled)

    @app.put("/api/kb/{kb_id}")
    async def api_update_kb(
        kb_id: int,
        body: KBPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.update_kb(kb_id, body.title, body.category, body.keywords, body.content, body.enabled)
        if not updated:
            raise HTTPException(status_code=404, detail="Knowledge base entry not found.")
        return updated

    @app.delete("/api/kb/{kb_id}")
    async def api_delete_kb(
        kb_id: int,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        if not repo.delete_kb(kb_id):
            raise HTTPException(status_code=404, detail="Knowledge base entry not found.")
        return {"deleted": True}

    @app.get("/api/kb/template.csv")
    async def api_kb_csv_template(_: dict = Depends(require_admin)) -> Response:
        return Response(
            content=kb_importer.build_sample_csv_template(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="omni-ai-kb-template.csv"'},
        )

    @app.post("/api/kb/import")
    async def api_import_kb_catalog(
        file: UploadFile = File(...),
        category: str = Form(default="Catalog"),
        skip_duplicates: bool = Form(default=True),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        filename = (file.filename or "").strip()
        lower = filename.lower()
        if not (lower.endswith(".csv") or lower.endswith(".pdf")):
            raise HTTPException(status_code=400, detail="Only .csv and .pdf catalog files are supported.")

        raw = await file.read(kb_importer.MAX_IMPORT_BYTES + 1)
        if len(raw) > kb_importer.MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds the 10 MB upload limit.")

        try:
            if lower.endswith(".csv"):
                parsed = kb_importer.parse_csv_catalog(raw, default_category=category or "Catalog")
            else:
                parsed = kb_importer.parse_pdf_catalog(raw, filename=filename, default_category=category or "PDF Catalog")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        result = repo.bulk_create_kb(
            [
                {
                    "title": e.title,
                    "category": e.category,
                    "keywords": e.keywords,
                    "content": e.content,
                    "enabled": e.enabled,
                }
                for e in parsed
            ],
            skip_duplicates=skip_duplicates,
        )
        repo.add_webhook_log(
            "kb",
            "kb_import",
            200,
            f"Imported {result['imported']} KB entries from {filename} (skipped {result['skipped']})",
        )
        return {
            "ok": True,
            "filename": filename,
            "total_parsed": len(parsed),
            "imported": result["imported"],
            "skipped": result["skipped"],
        }

    @app.get("/api/contacts")
    async def api_list_contacts(
        platform: str | None = Query(default=None),
        search: str | None = Query(default=None),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_contacts(platform=platform, search=search)

    @app.get("/api/contacts/{contact_id}/messages")
    async def api_contact_messages(
        contact_id: int,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        return {
            "contact": contact,
            "messages": repo.get_contact_messages(contact_id, limit=100),
        }

    @app.post("/api/contacts/{contact_id}/toggle-ai")
    async def api_toggle_contact_ai(
        contact_id: int,
        body: ToggleAIPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.set_contact_ai_paused(contact_id, body.paused)
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found.")
        await app.state.realtime.broadcast(
            "handoff_triggered",
            {
                "contact_id": contact_id,
                "display_name": updated.get("display_name", ""),
                "platform": updated.get("platform", ""),
                "ai_paused": updated.get("ai_paused", 0),
                "reason": "Manual dashboard toggle",
            },
        )
        return updated

    @app.post("/api/contacts/{contact_id}/send")
    async def api_manual_send(
        contact_id: int,
        body: ManualSendPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        settings = repo.get_all_settings(masked=False)

        if body.pause_ai and not contact.get("ai_paused"):
            repo.set_contact_ai_paused(contact_id, True)
            await app.state.realtime.broadcast(
                "handoff_triggered",
                {
                    "contact_id": contact_id,
                    "display_name": contact.get("display_name", ""),
                    "platform": contact.get("platform", ""),
                    "ai_paused": 1,
                    "reason": "Manual human reply",
                },
            )

        try:
            if contact["platform"] == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    recipient_phone=contact["external_id"],
                    text=body.text,
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=body.text,
                )
            msg = repo.record_message(
                contact_id=contact_id,
                platform=contact["platform"],
                direction="outbound",
                sender_type="human",
                external_msg_id=sent_ids[0] if sent_ids else None,
                content=body.text,
                status="sent",
            )
            await app.state.realtime.broadcast("message_sent", {"contact_id": contact_id, "message": msg})
            return msg
        except Exception as exc:
            repo.record_message(
                contact_id=contact_id,
                platform=contact["platform"],
                direction="outbound",
                sender_type="human",
                content=body.text,
                status="failed",
                error_detail=str(exc),
            )
            raise HTTPException(status_code=502, detail=str(exc))

    # --- Orders & Leads API ---

    @app.get("/api/leads")
    async def api_list_leads(
        lead_status: str | None = Query(default=None, alias="status"),
        lead_type: str | None = Query(default=None),
        search: str | None = Query(default=None),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_leads(status=lead_status, lead_type=lead_type, search=search)

    @app.post("/api/leads", status_code=201)
    async def api_create_lead(
        body: LeadCreatePayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        saved, _ = repo.upsert_captured_lead(
            contact_id=None,
            platform=body.platform,
            lead_type=body.lead_type,
            customer_name=body.customer_name,
            phone=body.phone,
            address=body.address,
            product=body.product,
            notes=body.notes,
        )
        return saved

    @app.patch("/api/leads/{lead_id}")
    async def api_update_lead(
        lead_id: int,
        body: LeadUpdatePayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.update_lead(
            lead_id,
            status=body.status,
            lead_type=body.lead_type,
            customer_name=body.customer_name,
            phone=body.phone,
            address=body.address,
            product=body.product,
            notes=body.notes,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Lead/Order not found.")
        return updated

    @app.delete("/api/leads/{lead_id}")
    async def api_delete_lead(
        lead_id: int,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        if not repo.delete_lead(lead_id):
            raise HTTPException(status_code=404, detail="Lead/Order not found.")
        return {"deleted": True}

    @app.get("/api/leads/export.csv")
    async def api_export_leads_csv(
        lead_status: str | None = Query(default=None, alias="status"),
        lead_type: str | None = Query(default=None),
        search: str | None = Query(default=None),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> Response:
        rows = repo.list_leads(status=lead_status, lead_type=lead_type, search=search, limit=5000)
        buf = io.StringIO()
        # UTF-8 BOM ensures Excel opens Bengali text cleanly
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow(["ID", "Created At", "Platform", "Type", "Status", "Customer Name", "Phone", "Product", "Address", "Notes"])
        for r in rows:
            writer.writerow(
                [
                    r["id"],
                    r["created_at"],
                    r["platform"],
                    r["lead_type"],
                    r["status"],
                    _csv_safe(r["customer_name"]),
                    _csv_safe(r["phone"]),
                    _csv_safe(r["product"]),
                    _csv_safe(r["address"]),
                    _csv_safe(r["notes"]),
                ]
            )
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="omni-ai-leads.csv"'},
        )

    # --- Facebook Comment-to-DM Rules API ---

    @app.get("/api/comment-rules")
    async def api_list_comment_rules(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_comment_rules(only_enabled=False)

    @app.post("/api/comment-rules", status_code=201)
    async def api_create_comment_rule(
        body: CommentRulePayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        if not body.public_reply.strip() and not body.private_dm.strip():
            raise HTTPException(status_code=400, detail="Provide at least a Public Reply or a Private DM message.")
        return repo.create_comment_rule(
            name=body.name,
            post_id=body.post_id,
            keywords=body.keywords,
            public_reply=body.public_reply,
            private_dm=body.private_dm,
            enabled=body.enabled,
        )

    @app.put("/api/comment-rules/{rule_id}")
    async def api_update_comment_rule(
        rule_id: int,
        body: CommentRulePayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        if not body.public_reply.strip() and not body.private_dm.strip():
            raise HTTPException(status_code=400, detail="Provide at least a Public Reply or a Private DM message.")
        updated = repo.update_comment_rule(
            rule_id,
            name=body.name,
            post_id=body.post_id,
            keywords=body.keywords,
            public_reply=body.public_reply,
            private_dm=body.private_dm,
            enabled=body.enabled,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Comment rule not found.")
        return updated

    @app.delete("/api/comment-rules/{rule_id}")
    async def api_delete_comment_rule(
        rule_id: int,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        if not repo.delete_comment_rule(rule_id):
            raise HTTPException(status_code=404, detail="Comment rule not found.")
        return {"deleted": True}

    @app.get("/api/logs")
    async def api_logs(
        limit: int = Query(default=40, ge=1, le=200),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_webhook_logs(limit=limit)

    @app.websocket("/ws/inbox")
    async def ws_inbox(websocket: WebSocket) -> None:
        token = websocket.cookies.get(SESSION_COOKIE_NAME)
        session = verify_session_token(token or "")
        if not session:
            await websocket.close(code=1008)
            return
        await app.state.realtime.connect(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "connected",
                    "data": {
                        "username": session["usr"],
                        "active_clients": app.state.realtime.active_count,
                    },
                }
            )
            while True:
                raw = await websocket.receive_text()
                if raw.strip() == "ping":
                    await websocket.send_json({"type": "pong", "data": {}})
        except WebSocketDisconnect:
            pass
        finally:
            app.state.realtime.disconnect(websocket)

    return app


app = create_app()
