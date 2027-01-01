"""FastAPI application entrypoint for OmniAI Hub."""

from __future__ import annotations

import csv
import io
import json
import logging
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import automation_status, backup_manager, business_hours, handoff, kb_importer, lead_extractor, llm_client, meta_client, meta_compliance, meta_oauth, price_redirect, processor, telegram_client, telegram_commands, whatsapp_qr_bridge
from app.config import (
    COOKIE_SECURE,
    LOGIN_LOCKOUT_SECONDS,
    LOGIN_MAX_FAILURES,
    LOGIN_WINDOW_SECONDS,
    MAX_WEBHOOK_BODY_BYTES,
    SESSION_TTL_SECONDS,
    WEBHOOK_RATE_LIMIT_PER_MIN,
)
from app.database import Database
from app import contact_profile
from app import prompt_versions
from app.intelligence_hub import create_intelligence_router
from app.debouncer import MessageDebouncer
from app.rate_limiter import LoginGuard, SlidingWindowRateLimiter, get_client_ip
from app.realtime import RealtimeHub
from app.comment_automation import extract_facebook_comments, process_facebook_comment
from app.processor import InboundMessage, dispatch_ai_reply, enqueue_inbound_message, extract_meta_messages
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


class MetaMessengerSubscribePayload(BaseModel):
    include_feed: bool = False


class MetaOAuthConnectPayload(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=128)
    page_id: str = Field(default="", max_length=64)
    whatsapp_phone_number_id: str = Field(default="", max_length=64)
    subscribe_webhooks: bool = True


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


class StaffCreatePayload(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="agent")
    display_name: str = Field(default="", max_length=120)


class StaffUpdatePayload(BaseModel):
    role: str | None = None
    display_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


class BackupCreatePayload(BaseModel):
    label: str = Field(default="manual", max_length=24)
    compress: bool = True


class CannedReplyPayload(BaseModel):
    shortcut: str = Field(..., min_length=1, max_length=40)
    title: str = Field(..., min_length=2, max_length=120)
    category: str = Field(default="General", max_length=60)
    content: str = Field(..., min_length=1, max_length=2000)


class ContactTagsPayload(BaseModel):
    tags: str = Field(default="", max_length=320)


class ContactNamePayload(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


class ContactNotesPayload(BaseModel):
    notes: str = Field(default="", max_length=2000)


class MaintenanceCleanupPayload(BaseModel):
    webhook_logs_days: int = Field(default=30, ge=1, le=3650)
    llm_logs_days: int = Field(default=90, ge=1, le=3650)
    prune_revoked_tokens: bool = True
    wal_checkpoint: bool = True


class SimulateAIPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    platform: str = Field(default="whatsapp")
    customer_name: str = Field(default="Test Customer", max_length=120)
    run_llm: bool = True
    is_first_message: bool = False


class ModelChatMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=4000)


class ModelChatPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[ModelChatMessage] = Field(default_factory=list, max_length=30)
    target: str = Field(default="auto")
    use_kb: bool = True
    use_system_prompt: bool = True


class GuardrailTogglePayload(BaseModel):
    key: str = Field(..., min_length=2, max_length=64)
    value: str | bool | int


class LLMHealthCheckPayload(BaseModel):
    targets: list[str] | None = Field(default=None, max_length=10)


class RetryAllFailedPayload(BaseModel):
    platform: str | None = Field(default=None, max_length=32)
    limit: int = Field(default=20, ge=1, le=50)


def _csv_safe(value: Any) -> str:
    """Prevent spreadsheet formula injection when exporting CSV cells."""
    text = str(value or "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def create_app(db_path: Path | str | None = None) -> FastAPI:
    db = Database(db_path=db_path)
    realtime = RealtimeHub()
    oauth_state_store = meta_oauth.OAuthStateStore()
    oauth_discovery_store = meta_oauth.OAuthDiscoveryStore()

    async def _on_debounce_flush(contact_id: int, merged_item: Any, merged_count: int) -> None:
        await dispatch_ai_reply(db, contact_id, merged_item, merged_count=merged_count, realtime=realtime)

    debouncer = MessageDebouncer(on_flush=_on_debounce_flush)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await debouncer.flush_all()

    login_guard = LoginGuard(
        max_failures=LOGIN_MAX_FAILURES,
        window_seconds=LOGIN_WINDOW_SECONDS,
        lockout_seconds=LOGIN_LOCKOUT_SECONDS,
    )
    webhook_limiter = SlidingWindowRateLimiter()

    app = FastAPI(title="OmniAI Hub", version="1.33.0", lifespan=lifespan)
    app.state.db = db
    app.state.debouncer = debouncer
    app.state.realtime = realtime
    app.state.login_guard = login_guard
    app.state.webhook_limiter = webhook_limiter

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'",
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if COOKIE_SECURE:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    def get_db() -> Database:
        return app.state.db

    def _resolve_active_session(token: str | None, repo: Database) -> dict[str, Any] | None:
        payload = verify_session_token(token or "")
        if not payload:
            return None
        jti = str(payload.get("jti", ""))
        if jti and repo.is_token_revoked(jti):
            return None
        user = repo.get_user_by_id(int(payload.get("uid", 0)))
        if not user or not user["is_active"]:
            return None
        if int(payload.get("ver", 1)) != int(user.get("session_version", 1)):
            return None
        return {
            "uid": user["id"],
            "usr": user["username"],
            "role": user["role"],
            "display_name": user["display_name"],
            "jti": jti,
            "exp": int(payload.get("exp", 0)),
        }

    def require_user(request: Request, repo: Database = Depends(get_db)) -> dict[str, Any]:
        session = _resolve_active_session(request.cookies.get(SESSION_COOKIE_NAME), repo)
        if not session:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
        return session

    def require_admin(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required.")
        return user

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
        session = _resolve_active_session(request.cookies.get(SESSION_COOKIE_NAME), repo)
        return {
            "needs_setup": needs_setup,
            "authenticated": session is not None,
            "username": session["usr"] if session else None,
            "role": session["role"] if session else None,
            "display_name": session["display_name"] if session else None,
        }

    @app.post("/api/auth/setup")
    async def auth_setup(body: AuthCredentials, response: Response, repo: Database = Depends(get_db)) -> dict[str, Any]:
        if repo.admin_count() > 0:
            raise HTTPException(status_code=403, detail="Admin account already configured.")
        user = repo.create_admin(body.username, hash_password(body.password))
        token = create_session_token(
            user["id"],
            user["username"],
            role="admin",
            session_version=int(user.get("session_version", 1)),
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
        )
        return {"authenticated": True, "username": user["username"], "role": "admin"}

    @app.post("/api/auth/login")
    async def auth_login(
        body: AuthCredentials,
        request: Request,
        response: Response,
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        client_ip = get_client_ip(request)
        locked, retry_after = app.state.login_guard.is_locked(client_ip, body.username)
        if locked:
            repo.add_webhook_log(
                "system",
                "auth_lockout",
                429,
                f"Blocked login attempt for '{body.username}' from {client_ip} (retry in {retry_after}s)",
            )
            raise HTTPException(
                status_code=429,
                detail=f"Too many failed login attempts. Try again in {retry_after} seconds.",
                headers={"Retry-After": str(retry_after)},
            )

        user = repo.get_admin_by_username(body.username)
        if not user or not verify_password(body.password, user["password_hash"]):
            now_locked, lock_retry = app.state.login_guard.record_failure(client_ip, body.username)
            if now_locked:
                repo.add_webhook_log(
                    "system",
                    "auth_lockout",
                    429,
                    f"Locked out '{body.username}' from {client_ip} after repeated failures ({lock_retry}s)",
                )
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many failed login attempts. Try again in {lock_retry} seconds.",
                    headers={"Retry-After": str(lock_retry)},
                )
            repo.add_webhook_log(
                "system",
                "auth_failed",
                401,
                f"Failed login attempt for '{body.username}' from {client_ip}",
            )
            raise HTTPException(status_code=401, detail="Invalid username or password.")

        if not user.get("is_active", 1):
            raise HTTPException(status_code=403, detail="Account is disabled. Contact an administrator.")

        app.state.login_guard.record_success(client_ip, body.username)
        role = user.get("role", "admin")
        repo.touch_admin_login(user["id"])
        token = create_session_token(
            user["id"],
            user["username"],
            role=role,
            session_version=int(user.get("session_version", 1)),
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
        )
        return {"authenticated": True, "username": user["username"], "role": role}

    @app.post("/api/auth/logout")
    async def auth_logout(
        request: Request,
        response: Response,
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        payload = verify_session_token(token or "")
        if payload and payload.get("jti"):
            repo.revoke_token(str(payload["jti"]), int(payload.get("exp", 0)))
            repo.add_webhook_log(
                "system",
                "auth_logout",
                200,
                f"User '{payload.get('usr', 'unknown')}' signed out (session revoked)",
            )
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
        client_ip = get_client_ip(request)
        allowed, retry_after = app.state.webhook_limiter.check_and_record(
            f"webhook:{client_ip}",
            max_requests=WEBHOOK_RATE_LIMIT_PER_MIN,
            window_seconds=60,
        )
        if not allowed:
            repo.add_webhook_log(
                "meta",
                "rate_limited",
                429,
                f"Webhook rate limit exceeded from {client_ip}",
            )
            raise HTTPException(
                status_code=429,
                detail="Webhook rate limit exceeded.",
                headers={"Retry-After": str(retry_after)},
            )

        content_length = request.headers.get("Content-Length")
        if content_length:
            try:
                if int(content_length) > MAX_WEBHOOK_BODY_BYTES:
                    repo.add_webhook_log(
                        "meta",
                        "payload_too_large",
                        413,
                        f"Rejected oversized webhook ({content_length} bytes) from {client_ip}",
                    )
                    raise HTTPException(status_code=413, detail="Webhook payload too large.")
            except ValueError:
                pass

        raw_body = await request.body()
        if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
            repo.add_webhook_log(
                "meta",
                "payload_too_large",
                413,
                f"Rejected oversized webhook ({len(raw_body)} bytes) from {client_ip}",
            )
            raise HTTPException(status_code=413, detail="Webhook payload too large.")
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
    async def api_stats(_: dict = Depends(require_user), repo: Database = Depends(get_db)) -> dict[str, Any]:
        stats = repo.get_stats()
        stats["schedule_status"] = business_hours.evaluate_business_hours(repo.get_all_settings(masked=False)).to_dict()
        return stats

    @app.get("/api/schedule/status")
    async def api_schedule_status(_: dict = Depends(require_user), repo: Database = Depends(get_db)) -> dict[str, Any]:
        return business_hours.evaluate_business_hours(repo.get_all_settings(masked=False)).to_dict()

    @app.get("/api/settings")
    async def api_get_settings(_: dict = Depends(require_admin), repo: Database = Depends(get_db)) -> dict[str, str]:
        return repo.get_all_settings(masked=True)

    @app.put("/api/settings")
    async def api_update_settings(
        updates: dict[str, Any],
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        track_prompt = "system_prompt" in updates or "ai_fallback_message" in updates
        prev = repo.get_all_settings(masked=False) if track_prompt else None
        result = repo.update_settings(updates)
        if track_prompt and prev is not None:
            prompt_versions.capture_if_changed(
                repo,
                prev,
                repo.get_all_settings(masked=False),
                source="settings_save",
                actor=str(admin.get("username") or "admin"),
            )
        return result

    @app.post("/api/settings/rotate-verify-token")
    async def api_rotate_verify_token(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        new_token = secrets.token_urlsafe(24)
        repo.update_settings({"meta_verify_token": new_token})
        return {"meta_verify_token": new_token}

    def _build_oauth_redirect_uri(request: Request) -> str:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
        return f"{proto}://{host}/api/meta/oauth/callback"

    def _oauth_popup_html(*, ok: bool, session_id: str = "", error: str = "") -> HTMLResponse:
        payload = json.dumps(
            {
                "type": "meta_oauth_complete" if ok else "meta_oauth_error",
                "session_id": session_id,
                "error": error,
            }
        )
        safe_msg = "Meta account connected! Returning to OmniAI Hub..." if ok else f"Meta OAuth failed: {error}"
        fallback_url = f"/?meta_oauth_session={session_id}" if ok else "/"
        html = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Meta OAuth — OmniAI Hub</title></head>
<body style="font-family:system-ui,sans-serif;padding:24px;text-align:center;">
  <p>{safe_msg}</p>
  <script>
    (function() {{
      var data = {payload};
      if (window.opener && !window.opener.closed) {{
        try {{
          window.opener.postMessage(data, window.location.origin);
          window.close();
          return;
        }} catch (e) {{}}
      }}
      window.location.href = {json.dumps(fallback_url)};
    }})();
  </script>
</body>
</html>"""
        return HTMLResponse(content=html, status_code=200)

    @app.get("/api/meta/oauth/start")
    async def api_meta_oauth_start(
        request: Request,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        settings = repo.get_all_settings(masked=False)
        app_id = (settings.get("meta_app_id") or "").strip()
        app_secret = (settings.get("meta_app_secret") or "").strip()
        if not app_id or not app_secret:
            raise HTTPException(
                status_code=400,
                detail="Please save your Meta App ID and Meta App Secret first before using One-Click Connect.",
            )
        redirect_uri = _build_oauth_redirect_uri(request)
        state_token = oauth_state_store.create(
            redirect_uri=redirect_uri,
            username=str(admin.get("username") or "admin"),
        )
        auth_url = meta_oauth.build_meta_oauth_url(
            app_id=app_id,
            redirect_uri=redirect_uri,
            state=state_token,
        )
        return {
            "auth_url": auth_url,
            "redirect_uri": redirect_uri,
            "state": state_token,
        }

    @app.get("/api/meta/oauth/callback")
    async def api_meta_oauth_callback(
        code: str = Query(default=""),
        state: str = Query(default=""),
        error: str = Query(default=""),
        error_description: str = Query(default=""),
        repo: Database = Depends(get_db),
    ) -> HTMLResponse:
        if error:
            return _oauth_popup_html(ok=False, error=error_description or error)
        rec = oauth_state_store.consume(state)
        if rec is None:
            return _oauth_popup_html(ok=False, error="Invalid or expired OAuth state. Please try again.")
        if not code:
            return _oauth_popup_html(ok=False, error="Missing authorization code from Meta.")

        settings = repo.get_all_settings(masked=False)
        app_id = (settings.get("meta_app_id") or "").strip()
        app_secret = (settings.get("meta_app_secret") or "").strip()
        try:
            long_token = await meta_oauth.exchange_code_for_long_lived_token(
                app_id=app_id,
                app_secret=app_secret,
                redirect_uri=rec.redirect_uri,
                code=code,
            )
            pages, wa_numbers = await meta_oauth.discover_meta_assets(user_access_token=long_token)
        except meta_oauth.MetaOAuthError as exc:
            return _oauth_popup_html(ok=False, error=str(exc))

        sess = oauth_discovery_store.save(
            username=rec.username,
            user_access_token=long_token,
            pages=pages,
            whatsapp_numbers=wa_numbers,
        )
        return _oauth_popup_html(ok=True, session_id=sess.session_id)

    @app.get("/api/meta/oauth/session/{session_id}")
    async def api_meta_oauth_session(
        session_id: str,
        _: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        sess = oauth_discovery_store.get(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="OAuth session expired or not found. Please reconnect.")
        return sess.public_dict()

    @app.post("/api/meta/oauth/connect")
    async def api_meta_oauth_connect(
        body: MetaOAuthConnectPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        sess = oauth_discovery_store.get(body.session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="OAuth session expired or not found. Please reconnect.")

        updates: dict[str, Any] = {}
        connected_page: dict[str, str] | None = None
        connected_whatsapp: dict[str, str] | None = None
        webhook_results: dict[str, dict[str, Any]] = {}

        if body.page_id:
            matched_page = next((p for p in sess.pages if p.id == body.page_id), None)
            if matched_page is None:
                raise HTTPException(status_code=400, detail="Selected Facebook Page was not found in this OAuth session.")
            updates["messenger_page_id"] = matched_page.id
            updates["messenger_page_token"] = matched_page.access_token
            connected_page = matched_page.public_dict()
            if body.subscribe_webhooks:
                ok, detail = await meta_oauth.subscribe_page_webhook(
                    page_id=matched_page.id,
                    page_access_token=matched_page.access_token,
                )
                webhook_results["messenger"] = {"ok": ok, "detail": detail}

        if body.whatsapp_phone_number_id:
            matched_wa = next(
                (w for w in sess.whatsapp_numbers if w.phone_number_id == body.whatsapp_phone_number_id),
                None,
            )
            if matched_wa is None:
                raise HTTPException(
                    status_code=400,
                    detail="Selected WhatsApp phone number was not found in this OAuth session.",
                )
            updates["whatsapp_phone_number_id"] = matched_wa.phone_number_id
            updates["whatsapp_access_token"] = sess.user_access_token
            connected_whatsapp = matched_wa.public_dict()
            if body.subscribe_webhooks and matched_wa.waba_id:
                ok, detail = await meta_oauth.subscribe_waba_webhook(
                    waba_id=matched_wa.waba_id,
                    access_token=sess.user_access_token,
                )
                webhook_results["whatsapp"] = {"ok": ok, "detail": detail}

        if not updates:
            raise HTTPException(
                status_code=400,
                detail="Please select at least one Facebook Page or WhatsApp number to connect.",
            )

        repo.update_settings(updates)
        oauth_discovery_store.delete(body.session_id)
        return {
            "ok": True,
            "connected_page": connected_page,
            "connected_whatsapp": connected_whatsapp,
            "webhook_results": webhook_results,
        }

    def _build_public_origin(request: Request) -> str:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
        host = (
            request.headers.get("x-forwarded-host")
            or request.headers.get("host")
            or request.url.netloc
        ).split(",")[0].strip()
        return f"{proto}://{host}"

    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def public_privacy_policy(repo: Database = Depends(get_db)) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        html_body = meta_compliance.render_privacy_policy_html(
            business_name=settings.get("business_name") or "OmniAI Hub",
            contact_email=settings.get("contact_email") or "",
            business_address=settings.get("business_address") or "",
        )
        return HTMLResponse(content=html_body)

    @app.get("/data-deletion", response_class=HTMLResponse, include_in_schema=False)
    async def public_data_deletion_page(
        code: str = Query(default="", max_length=64),
        repo: Database = Depends(get_db),
    ) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        html_body = meta_compliance.render_data_deletion_html(
            business_name=settings.get("business_name") or "OmniAI Hub",
            contact_email=settings.get("contact_email") or "",
            confirmation_code=code,
        )
        return HTMLResponse(content=html_body)

    @app.post("/data-deletion")
    async def meta_data_deletion_callback(
        request: Request,
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        signed_request = ""
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            try:
                body_json = await request.json()
                if isinstance(body_json, dict):
                    signed_request = str(body_json.get("signed_request") or "")
            except Exception:
                signed_request = ""
        else:
            raw_body = (await request.body()).decode("utf-8", errors="ignore")
            from urllib.parse import parse_qs

            parsed_form = parse_qs(raw_body)
            signed_request = (parsed_form.get("signed_request") or [""])[0]

        if not signed_request:
            raise HTTPException(status_code=400, detail="Missing signed_request parameter")

        settings = repo.get_all_settings(masked=False)
        app_secret = (settings.get("meta_app_secret") or "").strip()
        if not app_secret:
            raise HTTPException(status_code=400, detail="Meta App Secret is not configured")

        try:
            payload = meta_compliance.parse_meta_signed_request(signed_request, app_secret)
        except ValueError as exc:
            repo.add_webhook_log("meta", "data_deletion_rejected", 403, str(exc))
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        code = meta_compliance.generate_deletion_confirmation_code()
        user_id_present = bool(payload.get("user_id"))
        repo.add_webhook_log(
            "meta",
            "data_deletion_request",
            200,
            f"Meta data deletion callback accepted (code={code}, user_id_present={user_id_present})",
        )
        origin = _build_public_origin(request)
        return {
            "url": f"{origin}/data-deletion?code={code}",
            "confirmation_code": code,
        }

    @app.get("/api/meta/diagnostics")
    async def api_meta_diagnostics(
        request: Request,
        check_live: bool = Query(default=True),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        logs = repo.list_webhook_logs(limit=100)
        live_sub: tuple[bool, list[str], str] | None = None
        if check_live:
            page_id = (settings.get("messenger_page_id") or "").strip()
            page_token = (settings.get("messenger_page_token") or "").strip()
            if page_id and page_token:
                live_sub = await meta_compliance.fetch_page_subscribed_apps(
                    page_id=page_id,
                    page_access_token=page_token,
                )
        return meta_compliance.build_meta_diagnostics(
            settings=settings,
            webhook_logs=logs,
            origin=_build_public_origin(request),
            live_subscription_result=live_sub,
        )

    @app.post("/api/meta/messenger/subscribe")
    async def api_meta_messenger_subscribe(
        body: MetaMessengerSubscribePayload | None = None,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        page_id = (settings.get("messenger_page_id") or "").strip()
        page_token = (settings.get("messenger_page_token") or "").strip()
        if not page_id or not page_token:
            raise HTTPException(
                status_code=400,
                detail="Save both Messenger Page ID and Page Access Token before subscribing.",
            )

        fields = ["messages", "messaging_postbacks"]
        if body and body.include_feed:
            fields.append("feed")

        ok, detail = await meta_oauth.subscribe_page_webhook(
            page_id=page_id,
            page_access_token=page_token,
            fields=fields,
        )
        repo.add_webhook_log(
            "messenger",
            "page_subscribe_ok" if ok else "page_subscribe_failed",
            200 if ok else 502,
            f"Page {page_id} subscribe ({','.join(fields)}): {detail}",
        )
        return {
            "ok": ok,
            "page_id": page_id,
            "subscribed_fields": fields if ok else [],
            "detail": detail,
        }

    # WA_QR_ROUTES_START
    @app.get("/api/whatsapp-qr/status")
    async def api_whatsapp_qr_status(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        bridge_url = settings.get("whatsapp_qr_bridge_url", "") or whatsapp_qr_bridge.DEFAULT_QR_BRIDGE_URL
        bridge_secret = settings.get("whatsapp_qr_bridge_secret", "")
        status = await whatsapp_qr_bridge.get_qr_bridge_status(
            bridge_url=bridge_url,
            bridge_secret=bridge_secret,
        )
        provider = settings.get("whatsapp_provider", "cloud_api")
        # Easy Zero-Config: auto-enable QR bridge once phone is linked if Cloud API is empty
        if status.get("connected") and provider != "qr_bridge" and not settings.get("whatsapp_phone_number_id"):
            repo.update_settings({"whatsapp_provider": "qr_bridge"})
            provider = "qr_bridge"
            status["auto_enabled"] = True
        status["provider"] = provider
        status["bridge_url"] = bridge_url
        return status

    @app.post("/api/whatsapp-qr/logout")
    async def api_whatsapp_qr_logout(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        bridge_url = settings.get("whatsapp_qr_bridge_url", "") or whatsapp_qr_bridge.DEFAULT_QR_BRIDGE_URL
        bridge_secret = settings.get("whatsapp_qr_bridge_secret", "")
        ok, detail = await whatsapp_qr_bridge.logout_qr_bridge(
            bridge_url=bridge_url,
            bridge_secret=bridge_secret,
        )
        if not ok:
            raise HTTPException(status_code=502, detail=detail)
        return {"ok": True, "detail": detail}

    @app.post("/api/whatsapp-qr/webhook")
    async def api_whatsapp_qr_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        expected_secret = settings.get("whatsapp_qr_bridge_secret", "")
        provided_secret = request.headers.get("X-Bridge-Secret", "")
        if not whatsapp_qr_bridge.verify_bridge_secret(provided_secret, expected_secret):
            raise HTTPException(status_code=403, detail="Invalid bridge secret.")

        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

        event = whatsapp_qr_bridge.parse_qr_webhook_payload(payload)
        if event is None:
            return {"ok": True, "ignored": True}

        # Easy Zero-Config: if a live QR bridge message arrives and Cloud API is not configured,
        # automatically route outbound replies back through the QR bridge.
        if settings.get("whatsapp_provider", "cloud_api") != "qr_bridge" and not settings.get("whatsapp_phone_number_id"):
            repo.update_settings({"whatsapp_provider": "qr_bridge"})

        if event.from_me:
            contact = repo.upsert_contact("whatsapp", event.contact_id, event.contact_name)
            msg = repo.record_message(
                contact_id=contact["id"],
                platform="whatsapp",
                direction="outbound",
                sender_type="human",
                external_msg_id=event.message_id or None,
                content=event.text,
                status="sent",
            )
            if not contact.get("ai_paused"):
                repo.set_contact_ai_paused(contact["id"], True)
                await app.state.realtime.broadcast(
                    "contact_updated",
                    {
                        "contact_id": contact["id"],
                        "ai_paused": 1,
                        "reason": "Owner replied from mobile WhatsApp",
                    },
                )
            await app.state.realtime.broadcast(
                "message_sent",
                {"contact_id": contact["id"], "message": msg},
            )
            return {"ok": True, "from_me": True, "ai_paused": True, "contact_id": contact["id"]}

        item = InboundMessage(
            platform="whatsapp",
            sender_id=event.contact_id,
            sender_name=event.contact_name,
            external_msg_id=event.message_id,
            text=event.text,
        )
        background_tasks.add_task(enqueue_inbound_message, repo, app.state.debouncer, item, app.state.realtime)
        return {"ok": True, "queued": True, "contact_id": event.contact_id}

    @app.get("/whatsapp-qr", response_class=HTMLResponse)
    async def whatsapp_qr_web_page() -> HTMLResponse:
        html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>WhatsApp QR Link — OmniAI Hub</title>
  <style>
    body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0b141a; color:#e9edef; display:flex; align-items:center; justify-content:center; min-height:100vh; padding:16px; }
    .card { background:#111b21; border:1px solid #222e35; border-radius:16px; padding:28px; max-width:440px; width:100%; text-align:center; box-shadow:0 12px 32px rgba(0,0,0,.45); }
    h1 { margin:0 0 8px; font-size:1.35rem; color:#25d366; }
    .badge { display:inline-block; padding:6px 14px; border-radius:999px; font-size:.85rem; font-weight:600; background:#1f2c34; color:#25d366; margin-bottom:10px; }
    .status { font-size:.95rem; margin:8px 0 16px; color:#aebac1; }
    .qr-box { background:#fff; padding:14px; border-radius:12px; display:inline-block; margin:6px 0 14px; }
    .qr-box img { width:260px; height:260px; display:block; }
    .hidden { display:none; }
    .actions { display:flex; gap:10px; justify-content:center; margin-top:12px; flex-wrap:wrap; }
    button, a.btn { padding:8px 14px; border-radius:8px; border:1px solid #2a3942; background:#202c33; color:#e9edef; cursor:pointer; font-size:.85rem; text-decoration:none; }
    button.primary { background:#00a884; border-color:#00a884; color:#0b141a; font-weight:600; }
    .hint { font-size:.82rem; color:#8696a0; line-height:1.5; margin-top:14px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>WhatsApp QR Link</h1>
    <div id="wa-qr-badge" class="badge">Checking...</div>
    <div id="wa-qr-status" class="status">Loading live WhatsApp QR code...</div>
    <div id="wa-qr-wrap" class="qr-box hidden"><img id="wa-qr-image" alt="WhatsApp QR Code" /></div>
    <div class="actions">
      <button type="button" class="primary" onclick="pollQR()">Refresh Now</button>
      <button type="button" onclick="logoutQR()">Disconnect Phone</button>
      <a class="btn" href="/">Back to Dashboard</a>
    </div>
    <div class="hint">Open WhatsApp on your phone &rarr; <b>Linked Devices</b> &rarr; <b>Link a Device</b> &rarr; Scan QR.<br/>Auto-refreshes every 4 seconds &amp; auto-activates AI replies.</div>
  </div>
  <script>
    function authHeaders() {
      const token = localStorage.getItem("omni_ai_token") || localStorage.getItem("token") || "";
      const h = { "Content-Type": "application/json" };
      if (token) h["Authorization"] = "Bearer " + token;
      return h;
    }
    async function pollQR() {
      const badge = document.getElementById("wa-qr-badge");
      const status = document.getElementById("wa-qr-status");
      const wrap = document.getElementById("wa-qr-wrap");
      const img = document.getElementById("wa-qr-image");
      try {
        const resp = await fetch("/api/whatsapp-qr/status", { headers: authHeaders(), credentials: "include" });
        if (resp.status === 401 || resp.status === 403) {
          badge.textContent = "Login Required";
          status.textContent = "Please log in to OmniAI Hub Dashboard first, then reopen this page.";
          wrap.classList.add("hidden");
          return;
        }
        const d = await resp.json();
        if (!d.reachable) {
          badge.textContent = "Bridge Offline";
          status.textContent = d.error || "Run bash scripts/setup_wa_qr.sh on your server.";
          wrap.classList.add("hidden");
        } else if (d.connected) {
          badge.textContent = "Connected";
          status.textContent = "Linked phone: " + (d.phone || "Active") + " (AI + Direct Calls Active)";
          wrap.classList.add("hidden");
        } else if (d.qr_data_url) {
          badge.textContent = "Scan QR Code";
          status.textContent = "Scan this QR code from WhatsApp -> Linked Devices";
          img.src = d.qr_data_url;
          wrap.classList.remove("hidden");
        } else {
          badge.textContent = d.status || "Initializing";
          status.textContent = "Generating QR code... refreshing automatically.";
          wrap.classList.add("hidden");
        }
      } catch (err) {
        badge.textContent = "Error";
        status.textContent = err.message || "Failed to contact OmniAI Hub.";
      }
    }
    async function logoutQR() {
      await fetch("/api/whatsapp-qr/logout", { method: "POST", headers: authHeaders(), credentials: "include" });
      pollQR();
    }
    pollQR();
    setInterval(pollQR, 4000);
  </script>
</body>
</html>"""
        return HTMLResponse(content=html)
    # WA_QR_ROUTES_END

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
            repo.log_llm_usage(
                platform="test_llm",
                route_used=result.route_used or "text",
                provider_used=result.provider_used or "primary",
                model_used=result.model_used or "",
                status="fallback" if result.provider_used == "fallback" else "ok",
                tokens_used=result.tokens_used,
                latency_ms=result.latency_ms,
                fallback_reason=result.fallback_reason or "",
            )
            return {
                "ok": True,
                "reply": result.reply_text,
                "tokens_used": result.tokens_used,
                "latency_ms": result.latency_ms,
                "matched_kb": result.matched_kb_titles,
                "provider_used": result.provider_used,
                "model_used": result.model_used,
                "route_used": result.route_used,
                "fallback_reason": result.fallback_reason,
            }
        except Exception as exc:
            repo.log_llm_usage(
                platform="test_llm",
                route_used="text",
                provider_used="error",
                model_used="",
                status="error",
                error_detail=str(exc),
            )
            raise HTTPException(status_code=502, detail=str(exc))

    @app.post("/api/ai/simulate")
    async def api_ai_simulate(
        body: SimulateAIPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        """Full-pipeline dry-run simulator (Business Hours, Welcome SMS, Handoff, Price Redirect, Lead Capture, KB, optional LLM) with zero Meta/DB side effects."""
        settings = repo.get_all_settings(masked=False)
        kb_entries = repo.list_kb(only_enabled=True)
        platform = body.platform if body.platform in ("whatsapp", "messenger") else "whatsapp"

        schedule = business_hours.evaluate_business_hours(settings)
        welcome_enabled = settings.get("welcome_message_enabled", "false") == "true"
        welcome_text = (settings.get("welcome_message_text") or "").strip()
        welcome_triggered = bool(body.is_first_message and welcome_enabled and welcome_text)

        handoff_enabled = settings.get("auto_handoff_enabled", "true") == "true"
        handoff_keywords = settings.get("handoff_custom_keywords") or settings.get("handoff_keywords") or ""
        handoff_trigger = (
            handoff.detect_handoff_trigger(body.message, custom_keywords=handoff_keywords)
            if handoff_enabled
            else None
        )
        handoff_ack = (settings.get("handoff_ack_message") or settings.get("handoff_reply_message") or "").strip()

        price_enabled = settings.get("price_call_redirect_enabled", "false") == "true"
        price_inquiry = price_redirect.is_price_inquiry(body.message)
        price_pure = price_redirect.is_pure_price_inquiry(body.message)
        price_instant_triggered = bool(price_enabled and price_pure)
        price_mode = (
            "instant_redirect"
            if price_instant_triggered
            else ("llm_guardrail" if (price_enabled and price_inquiry) else "none")
        )
        price_reply_text = price_redirect.format_price_call_reply(settings) if price_enabled else ""

        reply_lang = (settings.get("reply_language") or "auto").strip().lower()
        if reply_lang not in ("auto", "bn", "en"):
            reply_lang = "auto"

        auto_resume_enabled = settings.get("auto_resume_enabled", "true") == "true"
        try:
            auto_resume_minutes = max(5, min(1440, int(settings.get("auto_resume_minutes") or "30")))
        except ValueError:
            auto_resume_minutes = 30

        lead_enabled = settings.get("lead_capture_enabled", "true") == "true"
        extracted = (
            lead_extractor.extract_lead_from_chat(
                current_message=body.message,
                recent_customer_messages=[],
                contact_display_name=body.customer_name,
                kb_entries=kb_entries,
            )
            if lead_enabled
            else None
        )
        matched_kb = llm_client.retrieve_relevant_kb(body.message, kb_entries, top_k=5)

        deterministic_reason = ""
        deterministic_reply = ""
        if schedule.action == "pause_silent":
            deterministic_reason = f"Outside business hours ({schedule.reason}) — AI silent pause"
            deterministic_reply = ""
        elif schedule.action == "send_away_message":
            deterministic_reason = f"Outside business hours ({schedule.reason}) — away message would be sent"
            deterministic_reply = schedule.away_message
        elif welcome_triggered:
            deterministic_reason = "Auto Welcome Message (First SMS) — 0 LLM tokens"
            deterministic_reply = welcome_text
        elif handoff_trigger is not None:
            deterministic_reason = f"Auto-handoff would pause AI ({handoff_trigger.reason})"
            deterministic_reply = handoff_ack
        elif price_instant_triggered:
            deterministic_reason = "Price/Fee Direct-Call Redirect — 0 LLM tokens"
            deterministic_reply = price_reply_text

        llm_block: dict[str, Any] | None = None
        if body.run_llm:
            if deterministic_reason:
                llm_block = {
                    "ok": False,
                    "skipped": True,
                    "skipped_reason": deterministic_reason,
                    "reply": deterministic_reply,
                }
            else:
                llm_settings = dict(settings)
                if schedule.prompt_note:
                    base_prompt = (llm_settings.get("system_prompt") or "").strip()
                    llm_settings["system_prompt"] = f"{base_prompt}\n\n{schedule.prompt_note}".strip()
                try:
                    res = await llm_client.generate_ai_reply(
                        settings=llm_settings,
                        kb_entries=kb_entries,
                        history=[],
                        user_message=body.message,
                    )
                    repo.log_llm_usage(
                        platform="simulator",
                        route_used=res.route_used or "text",
                        provider_used=res.provider_used or "primary",
                        model_used=res.model_used or "",
                        status="fallback" if res.provider_used == "fallback" else "ok",
                        tokens_used=res.tokens_used,
                        latency_ms=res.latency_ms,
                        fallback_reason=res.fallback_reason or "",
                    )
                    llm_block = {
                        "ok": True,
                        "skipped": False,
                        "reply": res.reply_text,
                        "tokens_used": res.tokens_used,
                        "latency_ms": res.latency_ms,
                        "provider_used": res.provider_used,
                        "model_used": res.model_used,
                        "route_used": res.route_used,
                        "fallback_reason": res.fallback_reason,
                    }
                except Exception as exc:
                    repo.log_llm_usage(
                        platform="simulator",
                        route_used="text",
                        provider_used="error",
                        model_used="",
                        status="error",
                        error_detail=str(exc),
                    )
                    llm_block = {
                        "ok": False,
                        "skipped": False,
                        "error": str(exc),
                        "reply": (settings.get("fallback_message") or "").strip(),
                    }

        return {
            "platform": platform,
            "business_hours": schedule.to_dict(),
            "welcome_message": {
                "enabled": welcome_enabled,
                "is_first_message": body.is_first_message,
                "triggered": welcome_triggered,
            },
            "price_call_redirect": {
                "enabled": price_enabled,
                "detected": price_inquiry,
                "triggered": price_instant_triggered,
                "mode": price_mode,
                "phone": (settings.get("price_call_redirect_phone") or "").strip(),
            },
            "reply_language": reply_lang,
            "auto_resume": {
                "enabled": auto_resume_enabled,
                "minutes": auto_resume_minutes,
            },
            "predicted_reply": deterministic_reply,
            "predicted_reason": deterministic_reason,
            "handoff": {
                "enabled": handoff_enabled,
                "triggered": handoff_trigger is not None,
                "category": handoff_trigger.category if handoff_trigger else "",
                "matched_keyword": handoff_trigger.matched_keyword if handoff_trigger else "",
                "reason": handoff_trigger.reason if handoff_trigger else "",
            },
            "lead_extracted": (
                {
                    "lead_type": extracted.lead_type,
                    "customer_name": extracted.customer_name,
                    "phone": extracted.phone,
                    "address": extracted.address,
                    "product": extracted.product,
                    "notes": extracted.notes,
                }
                if extracted is not None
                else None
            ),
            "matched_kb": [
                {"id": item["id"], "title": item["title"], "category": item.get("category", "General")}
                for item in matched_kb
            ],
            "llm": llm_block,
        }

    @app.get("/api/model-chat/targets")
    async def api_model_chat_targets(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        primary_url = (settings.get("llm_base_url") or "").strip()
        primary_model = (settings.get("llm_model") or "").strip() or "gemini-3.5-flash-lite"
        fallback_url = (settings.get("llm_fallback_base_url") or "").strip()
        fallback_model = (settings.get("llm_fallback_model") or "").strip() or primary_model
        fallback_enabled = settings.get("llm_fallback_enabled") == "true"
        vision_url = (settings.get("llm_vision_base_url") or "").strip()
        vision_model = (settings.get("llm_vision_model") or "").strip() or primary_model
        video_url = (settings.get("llm_video_base_url") or "").strip()
        video_model = (settings.get("llm_video_model") or "").strip() or primary_model
        audio_url = (settings.get("llm_audio_base_url") or "").strip()
        audio_model = (settings.get("llm_audio_model") or "").strip() or "whisper-large-v3-turbo"
        audio_mode = (settings.get("llm_audio_mode") or "stt_to_text").strip().lower()

        targets = [
            {
                "id": "auto",
                "label": "Auto (Primary + Fallback)",
                "model": primary_model,
                "configured": bool(primary_url),
                "resolved_endpoint": llm_client._normalize_endpoint(primary_url),
            },
            {
                "id": "primary",
                "label": "Primary (Text Model)",
                "model": primary_model,
                "configured": bool(primary_url),
                "resolved_endpoint": llm_client._normalize_endpoint(primary_url),
            },
            {
                "id": "fallback",
                "label": "Fallback Model" + ("" if fallback_enabled else " (Disabled)"),
                "model": fallback_model,
                "configured": bool(fallback_url),
                "resolved_endpoint": llm_client._normalize_endpoint(fallback_url),
            },
            {
                "id": "vision",
                "label": "Vision / Image Model",
                "model": vision_model,
                "configured": bool(vision_url),
                "resolved_endpoint": llm_client._normalize_endpoint(vision_url),
            },
            {
                "id": "video",
                "label": "Video Model",
                "model": video_model,
                "configured": bool(video_url),
                "resolved_endpoint": llm_client._normalize_endpoint(video_url),
            },
        ]
        if audio_mode == "direct_audio":
            targets.append(
                {
                    "id": "audio_direct",
                    "label": "Audio Direct Model",
                    "model": audio_model,
                    "configured": bool(audio_url),
                    "resolved_endpoint": llm_client._normalize_endpoint(audio_url),
                }
            )
        return {"targets": targets}

    @app.get("/api/llm/presets")
    async def api_llm_presets(_: dict = Depends(require_admin)) -> dict[str, Any]:
        """Return verified OpenAI-compatible provider presets for quick one-click setup."""
        return {"presets": llm_client.LLM_PROVIDER_PRESETS}

    @app.post("/api/templates/clinic-preset")
    async def api_apply_clinic_preset(
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        """One-click idempotent starter setup for Katkhal Device Cosmetic Circumcision Center."""
        clinic_name = "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার"
        clinic_prompt = (
            "আপনি 'কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার'-এর একজন বিনয়ী, আন্তরিক, শালীন ও ইসলামিক আদবসম্পন্ন কাস্টমার সাপোর্ট প্রতিনিধি। "
            "ইসলামিক শিষ্টাচার (মুসলিম আচরণ) মেনে কথোপকথন শুরু করুন: সালাম দিলে 'ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ' বলে উত্তর দিন, আর সালাম না থাকলেও শুরুতে 'আসসালামু আলাইকুম ওয়া রহমাতুল্লাহ' জানিয়ে আন্তরিকভাবে কথা বলুন। "
            "প্রসঙ্গ অনুযায়ী সুন্দর ও স্বাভাবিক ইসলামিক শব্দাবলি ব্যবহার করুন—যেমন ভবিষ্যৎ/বুকিং বা দ্রুত যোগাযোগের ক্ষেত্রে 'ইনশাআল্লাহ', বাচ্চার কথায় 'মাশাআল্লাহ', সুস্থতা বা ভালো খবরে 'আলহামদুলিল্লাহ', কৃতজ্ঞতা প্রকাশে 'জাযাকাল্লাহু খাইরান' এবং কথোপকথন শেষে সন্তানের সুস্থতার জন্য ছোট দোয়া ও 'ফি আমানিল্লাহ' (তবে অতিরিক্ত পুনরাবৃত্তি করবেন না)। "
            "সর্বদা সত্যবাদী, ধৈর্যশীল ও শালীন থাকুন—কখনো তর্ক করবেন না, কর্কশ ভাষা ব্যবহার করবেন না। "
            "কাস্টমার যে ভাষায় (বাংলা, বাংলিশ বা ইংরেজি) মেসেজ দেবেন, সেই ভাষাতেই সংক্ষিপ্ত, স্পষ্ট ও আশ্বস্তকারী উত্তর দিন। "
            "খরচ, ঠিকানা, সময়সূচি ও সার্ভিসের জন্য শুধুমাত্র Knowledge Base-এর ভেরিফায়েড তথ্য ব্যবহার করুন — নিজে থেকে কোনো দাম বা তথ্য বানাবেন না। "
            "অভিভাবক সুন্নতে খতনা/সিরিয়াল বা বুকিং করতে চাইলে ভদ্রভাবে (১) অভিভাবকের নাম, (২) বাচ্চার বয়স, (৩) মোবাইল নম্বর এবং (৪) পছন্দের দিন/তারিখ জেনে নিন। "
            "অপারেশন-পরবর্তী কোনো জটিলতা, রক্তপাত, ব্যথা, জ্বর বা ওষুধের ডোজ নিয়ে প্রশ্ন এলে নিজে কোনো চিকিৎসা পরামর্শ দেবেন না; "
            "বিনয়ের সাথে জানান যে আমাদের ডাক্তার/প্রতিনিধি ইনশাআল্লাহ দ্রুত সরাসরি যোগাযোগ করবেন।"
        )
        handoff_ack = (
            "আসসালামু আলাইকুম! জাযাকাল্লাহু খাইরান আপনার মেসেজের জন্য। বিষয়টি গুরুত্বের সাথে আমাদের ডাক্তার ও প্রতিনিধির কাছে পাঠানো হয়েছে — "
            "ইনশাআল্লাহ খুব দ্রুত সরাসরি আপনার সাথে যোগাযোগ করা হবে।"
        )
        prev_settings = repo.get_all_settings(masked=False)
        repo.update_settings(
            {
                "business_name": clinic_name,
                "system_prompt": clinic_prompt,
                "handoff_ack_message": handoff_ack,
                "auto_handoff_enabled": "true",
                "lead_capture_enabled": "true",
            }
        )
        prompt_versions.capture_if_changed(
            repo,
            prev_settings,
            repo.get_all_settings(masked=False),
            source="clinic_preset",
            actor=str(admin.get("username") or "admin"),
            label="Clinic Starter Preset",
        )

        starter_kb = [
            {
                "title": "ডিভাইস কসমেটিক মুসলমানি সার্ভিস ও পদ্ধতি",
                "category": "Service",
                "keywords": "ডিভাইস, কসমেটিক, মুসলমানি, খতনা, সুন্নতে খতনা, পদ্ধতি, ব্যথা, device, cosmetic, circumcision",
                "content": (
                    "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টারে আধুনিক ও নিরাপদ ডিভাইস পদ্ধতিতে সেলাইবিহীন কসমেটিক মুসলমানি করা হয়। "
                    "প্রক্রিয়াটি দ্রুত সম্পন্ন হয়, রক্তপাত প্রায় হয় না বললেই চলে এবং শিশু দ্রুত স্বাভাবিক চলাফেরা করতে পারে। "
                    "(আপনার সেন্টারের নির্দিষ্ট প্যাকেজ ও ফি এখানে আপডেট করুন।)"
                ),
            },
            {
                "title": "সিরিয়াল ও অ্যাপয়েন্টমেন্ট বুকিং নিয়ম",
                "category": "Appointment",
                "keywords": "সিরিয়াল, সিরিয়াল, বুকিং, অ্যাপয়েন্টমেন্ট, serial, booking, appointment, সময়, তারিখ",
                "content": (
                    "সিরিয়াল বুক করতে অভিভাবকের নাম, বাচ্চার বয়স, মোবাইল নম্বর এবং পছন্দের দিন ইনবক্সে পাঠান। "
                    "আমাদের প্রতিনিধি দ্রুত কনফার্মেশন কল বা মেসেজ দিয়ে সময় জানিয়ে দেবেন।"
                ),
            },
            {
                "title": "বয়স, প্রস্তুতি ও সেন্টারের সময়সূচি",
                "category": "FAQ",
                "keywords": "বয়স, বয়স, প্রস্তুতি, সময়, খোলা, ঠিকানা, লোকেশন, age, timing, address, location",
                "content": (
                    "নবজাতক থেকে শুরু করে বিভিন্ন বয়সের শিশুদের জন্য নিরাপদ ডিভাইস মুসলমানি করা হয়। "
                    "(আপনার সেন্টারের সঠিক ঠিকানা, হেল্পলাইন নম্বর এবং প্রতিদিন খোলার সময় এখানে যুক্ত করুন।)"
                ),
            },
            {
                "title": "অপারেশন-পরবর্তী যত্ন ও ডাক্তার পরামর্শ",
                "category": "Post-Care",
                "keywords": "যত্ন, গোসল, রিং, ব্যথা, ওষুধ, ফলোআপ, post care, ring, medicine",
                "content": (
                    "মুসলমানির পর চিকিৎসকের দেওয়া সাধারণ নির্দেশনা মেনে পরিষ্কার-পরিচ্ছন্ন রাখতে হয়। "
                    "কোনো অস্বাভাবিক ব্যথা, ফোলা, জ্বর বা রক্তপাত মনে হলে সরাসরি আমাদের ডাক্তার/হেল্পলাইনে যোগাযোগ করুন।"
                ),
            },
        ]
        existing_titles = {item["title"].strip() for item in repo.list_kb(only_enabled=False)}
        kb_added = 0
        for entry in starter_kb:
            if entry["title"] not in existing_titles:
                repo.create_kb(
                    title=entry["title"],
                    category=entry["category"],
                    keywords=entry["keywords"],
                    content=entry["content"],
                    enabled=True,
                )
                kb_added += 1

        rule_name = "Clinic Price & Serial Comment-to-DM"
        existing_rules = {r["name"].strip() for r in repo.list_comment_rules(only_enabled=False)}
        rule_added = 0
        if rule_name not in existing_rules:
            repo.create_comment_rule(
                name=rule_name,
                post_id="",
                keywords="খরচ, দাম, কত টাকা, ঠিকানা, লোকেশন, সিরিয়াল, সিরিয়াল, নম্বর, ইনবক্স, price, address, serial",
                public_reply="আসসালামু আলাইকুম {name}, আপনার ইনবক্স চেক করুন — বিস্তারিত তথ্য পাঠিয়ে দেওয়া হয়েছে।",
                private_dm=(
                    "আসসালামু আলাইকুম {name}, কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টারে যোগাযোগ করার জন্য ধন্যবাদ। "
                    "সিরিয়াল বা বিস্তারিত জানতে বাচ্চার বয়স ও আপনার মোবাইল নম্বরটি জানাতে পারেন।"
                ),
                enabled=True,
            )
            rule_added = 1

        repo.add_webhook_log(
            "system",
            "clinic_preset_applied",
            200,
            f"Admin {admin['usr']} applied clinic preset ({kb_added} KB added, {rule_added} comment rule added)",
        )
        return {
            "ok": True,
            "business_name": clinic_name,
            "kb_added": kb_added,
            "comment_rules_added": rule_added,
        }

    @app.post("/api/llm/health-check")
    async def api_llm_health_check(
        body: LLMHealthCheckPayload | None = None,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        """Run parallel connectivity diagnostics across all configured LLM slots."""
        settings = repo.get_all_settings(masked=False)
        wanted = body.targets if body else None
        return await llm_client.check_all_llm_targets_health(settings, targets=wanted)

    @app.post("/api/model-chat")
    async def api_model_chat(
        body: ModelChatPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        """Interactive multi-turn test chat for verifying configured LLM endpoints without Meta/CRM side effects."""
        settings = repo.get_all_settings(masked=False)
        target = (body.target or "auto").strip().lower()
        valid_targets = {"auto", "primary", "fallback", "vision", "video", "audio_direct"}
        if target not in valid_targets:
            raise HTTPException(status_code=400, detail=f"Invalid model target: {target}")

        llm_settings = dict(settings)
        if not body.use_system_prompt:
            llm_settings["system_prompt"] = (
                "You are a helpful, concise assistant. Reply directly in the user's language."
            )

        if target != "auto":
            default_model = (settings.get("llm_model") or "").strip() or "gemini-3.5-flash-lite"
            target_map = {
                "primary": (
                    (settings.get("llm_base_url") or "").strip(),
                    default_model,
                    settings.get("llm_api_key") or "",
                    "Primary LLM",
                ),
                "fallback": (
                    (settings.get("llm_fallback_base_url") or "").strip(),
                    (settings.get("llm_fallback_model") or "").strip() or default_model,
                    settings.get("llm_fallback_api_key") or "",
                    "Fallback LLM",
                ),
                "vision": (
                    (settings.get("llm_vision_base_url") or "").strip(),
                    (settings.get("llm_vision_model") or "").strip() or default_model,
                    settings.get("llm_vision_api_key") or "",
                    "Vision LLM",
                ),
                "video": (
                    (settings.get("llm_video_base_url") or "").strip(),
                    (settings.get("llm_video_model") or "").strip() or default_model,
                    settings.get("llm_video_api_key") or "",
                    "Video LLM",
                ),
                "audio_direct": (
                    (settings.get("llm_audio_base_url") or "").strip(),
                    (settings.get("llm_audio_model") or "").strip() or default_model,
                    settings.get("llm_audio_api_key") or "",
                    "Audio Direct LLM",
                ),
            }
            t_url, t_model, t_key, t_label = target_map[target]
            if not t_url:
                raise HTTPException(
                    status_code=400,
                    detail=f"{t_label} Base URL is not configured in Automation & Models.",
                )
            llm_settings["llm_base_url"] = t_url
            llm_settings["llm_model"] = t_model
            llm_settings["llm_api_key"] = t_key
            llm_settings["llm_fallback_enabled"] = "false"
            llm_settings["smart_routing_enabled"] = "false"

        kb_entries = repo.list_kb(only_enabled=True) if body.use_kb else []
        history_rows = [
            {
                "direction": "inbound" if item.role == "user" else "outbound",
                "content": item.content,
            }
            for item in body.history
        ]

        try:
            result = await llm_client.generate_ai_reply(
                settings=llm_settings,
                kb_entries=kb_entries,
                history=history_rows,
                user_message=body.message,
            )
            repo.log_llm_usage(
                platform="model_chat",
                route_used=target if target != "auto" else (result.route_used or "text"),
                provider_used=result.provider_used or "primary",
                model_used=result.model_used or "",
                status="fallback" if result.provider_used == "fallback" else "ok",
                tokens_used=result.tokens_used,
                latency_ms=result.latency_ms,
                fallback_reason=result.fallback_reason or "",
            )
            return {
                "ok": True,
                "target": target,
                "reply": result.reply_text,
                "tokens_used": result.tokens_used,
                "latency_ms": result.latency_ms,
                "matched_kb": result.matched_kb_titles,
                "provider_used": result.provider_used,
                "model_used": result.model_used,
                "route_used": result.route_used,
                "fallback_reason": result.fallback_reason,
            }
        except Exception as exc:
            repo.log_llm_usage(
                platform="model_chat",
                route_used=target,
                provider_used="error",
                model_used=llm_settings.get("llm_model") or "",
                status="error",
                error_detail=str(exc),
            )
            raise HTTPException(status_code=502, detail=str(exc))

    @app.get("/api/analytics/summary")
    async def api_analytics_summary(
        days: int = Query(default=7, ge=1, le=90),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        return repo.get_analytics_summary(days=days)

    @app.get("/api/analytics/export.csv")
    async def api_analytics_export_csv(
        days: int = Query(default=30, ge=1, le=90),
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> Response:
        rows = repo.list_llm_usage_logs(days=days)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "ID", "Timestamp (UTC)", "Platform", "Contact ID", "Route",
            "Provider", "Model", "Status", "Tokens", "Latency (ms)",
            "Fallback Reason", "Error Detail",
        ])
        for row in rows:
            writer.writerow([
                row["id"],
                _csv_safe(row["created_at"]),
                _csv_safe(row["platform"]),
                row["contact_id"] if row["contact_id"] is not None else "",
                _csv_safe(row["route_used"]),
                _csv_safe(row["provider_used"]),
                _csv_safe(row["model_used"]),
                _csv_safe(row["status"]),
                row["tokens_used"],
                row["latency_ms"],
                _csv_safe(row["fallback_reason"]),
                _csv_safe(row["error_detail"]),
            ])
        return Response(
            content=buf.getvalue().encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="omni-ai-llm-telemetry-{days}d.csv"'},
        )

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

    @app.get("/api/telegram/commands")
    async def api_telegram_commands(
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        enabled = str(settings.get("telegram_commands_enabled", "true")).lower() != "false"
        configured = bool((settings.get("telegram_bot_token") or "").strip() and (settings.get("telegram_chat_id") or "").strip())
        return {
            "enabled": enabled,
            "configured": configured,
            "commands": telegram_commands.get_command_catalog(),
        }

    @app.get("/api/guardrails/status")
    async def api_guardrails_status(
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        return automation_status.collect_guardrails_status(repo)

    @app.post("/api/guardrails/toggle")
    async def api_guardrails_toggle(
        body: GuardrailTogglePayload,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            return automation_status.apply_guardrail_toggle(
                repo,
                body.key,
                body.value,
                actor=str(admin.get("username") or "admin"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/kb")
    async def api_list_kb(_: dict = Depends(require_user), repo: Database = Depends(get_db)) -> list[dict[str, Any]]:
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
        tag: str | None = Query(default=None),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        contacts = repo.list_contacts(platform=platform, search=search, tag=tag)
        settings = repo.get_all_settings(masked=False)
        for c in contacts:
            c["auto_resume_status"] = processor.compute_auto_resume_status(c, settings)
        return contacts

    @app.post("/api/contacts/resume-all-paused")
    async def api_resume_all_paused_contacts(
        platform: str | None = Query(default=None),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        plat = platform if platform in ("whatsapp", "messenger") else None
        resumed = repo.resume_all_paused_contacts(platform=plat)
        if resumed > 0:
            repo.add_webhook_log(
                plat or "all",
                "bulk_resumed_ai",
                200,
                f"Bulk resumed AI for {resumed} paused contact(s)",
            )
            await app.state.realtime.broadcast(
                "contact_updated",
                {
                    "bulk_resumed": resumed,
                    "platform": plat or "all",
                    "reason": "Manual bulk resume from Inbox",
                },
            )
        return {"ok": True, "resumed": resumed, "platform": plat or "all"}

    @app.patch("/api/contacts/{contact_id}/tags")
    async def api_update_contact_tags(
        contact_id: int,
        body: ContactTagsPayload,
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.update_contact_tags(contact_id, body.tags)
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found.")
        return updated

    @app.patch("/api/contacts/{contact_id}/name")
    async def api_update_contact_name(
        contact_id: int,
        body: ContactNamePayload,
        user: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.update_contact_display_name(contact_id, body.display_name)
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found or invalid name.")
        repo.add_webhook_log(
            platform=updated.get("platform") or "system",
            event_type="contact_renamed",
            status_code=200,
            summary=f"Contact #{contact_id} renamed to '{updated['display_name']}' by {user.get('username', 'staff')}",
        )
        return updated

    # --- Saved Quick Replies (Canned Responses) ---

    @app.get("/api/canned-replies")
    async def api_list_canned_replies(
        search: str | None = Query(default=None),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_canned_replies(search=search)

    @app.post("/api/canned-replies", status_code=201)
    async def api_create_canned_reply(
        body: CannedReplyPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            return repo.create_canned_reply(
                shortcut=body.shortcut,
                title=body.title,
                category=body.category,
                content=body.content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="Shortcut already exists.")

    @app.put("/api/canned-replies/{reply_id}")
    async def api_update_canned_reply(
        reply_id: int,
        body: CannedReplyPayload,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            updated = repo.update_canned_reply(
                reply_id,
                shortcut=body.shortcut,
                title=body.title,
                category=body.category,
                content=body.content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="Shortcut already exists.")
        if not updated:
            raise HTTPException(status_code=404, detail="Quick reply not found.")
        return updated

    @app.delete("/api/canned-replies/{reply_id}")
    async def api_delete_canned_reply(
        reply_id: int,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        if not repo.delete_canned_reply(reply_id):
            raise HTTPException(status_code=404, detail="Quick reply not found.")
        return {"deleted": True}

    @app.post("/api/canned-replies/{reply_id}/use")
    async def api_use_canned_reply(
        reply_id: int,
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.increment_canned_reply_usage(reply_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Quick reply not found.")
        return updated

    @app.get("/api/contacts/{contact_id}/messages")
    async def api_contact_messages(
        contact_id: int,
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        # v2.23.0: Auto-enrich placeholder Messenger names on Inbox open (TTL-cached)
        if (
            (contact.get("platform") or "").lower() == "messenger"
            and contact_profile.is_placeholder_name(
                contact.get("display_name") or "",
                contact.get("external_id") or "",
                "messenger",
            )
        ):
            try:
                settings = repo.get_all_settings(masked=False)
                if (settings.get("messenger_page_token") or "").strip():
                    resolved_name, _ = await contact_profile.enrich_contact_identity(
                        db=repo,
                        settings=settings,
                        platform="messenger",
                        external_id=str(contact.get("external_id") or ""),
                        provided_name="",
                    )
                    if resolved_name and not contact_profile.is_placeholder_name(
                        resolved_name, str(contact.get("external_id") or ""), "messenger"
                    ):
                        refreshed = repo.update_contact_display_name(contact_id, resolved_name)
                        if refreshed:
                            contact = refreshed
            except Exception as exc:
                logger.debug("Auto-enrich on inbox open skipped for contact %s: %s", contact_id, exc)
        settings_for_resume = repo.get_all_settings(masked=False)
        contact["auto_resume_status"] = processor.compute_auto_resume_status(contact, settings_for_resume)
        return {
            "contact": contact,
            "messages": repo.get_contact_messages(contact_id, limit=100),
        }

    @app.post("/api/contacts/{contact_id}/toggle-ai")
    async def api_toggle_contact_ai(
        contact_id: int,
        body: ToggleAIPayload,
        _: dict = Depends(require_user),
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
        _: dict = Depends(require_user),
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
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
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
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_leads(status=lead_status, lead_type=lead_type, search=search)

    @app.post("/api/leads", status_code=201)
    async def api_create_lead(
        body: LeadCreatePayload,
        _: dict = Depends(require_user),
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
        _: dict = Depends(require_user),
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
        _: dict = Depends(require_user),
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

    # --- Staff Accounts (RBAC) API (Admin Only) ---

    @app.get("/api/users")
    async def api_list_users(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_users()

    @app.post("/api/users", status_code=201)
    async def api_create_user(
        body: StaffCreatePayload,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        role = body.role.strip().lower()
        if role not in ("admin", "agent"):
            raise HTTPException(status_code=400, detail="Role must be 'admin' or 'agent'.")
        try:
            created = repo.create_user(
                body.username,
                hash_password(body.password),
                role=role,
                display_name=body.display_name,
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="Username already exists.")
        repo.add_webhook_log(
            "system",
            "staff_created",
            200,
            f"Admin {admin['usr']} created {role} account '{created['username']}'",
        )
        return created

    @app.patch("/api/users/{user_id}")
    async def api_update_user(
        user_id: int,
        body: StaffUpdatePayload,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        target = repo.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")

        if body.role is not None and body.role.strip().lower() not in ("admin", "agent"):
            raise HTTPException(status_code=400, detail="Role must be 'admin' or 'agent'.")

        if user_id == admin["uid"]:
            if body.is_active is False:
                raise HTTPException(status_code=400, detail="You cannot disable your own account.")
            if body.role is not None and body.role.strip().lower() != "admin":
                raise HTTPException(status_code=400, detail="You cannot demote your own admin role.")

        will_lose_admin = (
            target["role"] == "admin"
            and target["is_active"]
            and (
                (body.role is not None and body.role.strip().lower() != "admin")
                or body.is_active is False
            )
        )
        if will_lose_admin and repo.active_admin_count() <= 1:
            raise HTTPException(status_code=400, detail="Cannot remove or disable the last active admin.")

        pw_hash = hash_password(body.password) if body.password else None
        updated = repo.update_user(
            user_id,
            role=body.role,
            display_name=body.display_name,
            is_active=body.is_active,
            password_hash=pw_hash,
        )
        repo.add_webhook_log(
            "system",
            "staff_updated",
            200,
            f"Admin {admin['usr']} updated user '{target['username']}'",
        )
        return updated

    @app.delete("/api/users/{user_id}")
    async def api_delete_user(
        user_id: int,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        target = repo.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        if user_id == admin["uid"]:
            raise HTTPException(status_code=400, detail="You cannot delete your own account.")
        if target["role"] == "admin" and target["is_active"] and repo.active_admin_count() <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last active admin.")
        repo.delete_user(user_id)
        repo.add_webhook_log(
            "system",
            "staff_deleted",
            200,
            f"Admin {admin['usr']} deleted user '{target['username']}'",
        )
        return {"deleted": True}

    @app.post("/api/users/{user_id}/revoke-sessions")
    async def api_revoke_user_sessions(
        user_id: int,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        target = repo.get_user_by_id(user_id)
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        new_version = repo.bump_user_session_version(user_id)
        repo.add_webhook_log(
            "system",
            "sessions_revoked",
            200,
            f"Admin {admin['usr']} revoked all active sessions for '{target['username']}'",
        )
        return {"ok": True, "user_id": user_id, "session_version": new_version}

    @app.get("/api/security/status")
    async def api_security_status(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        return {
            "cookie_secure": COOKIE_SECURE,
            "meta_signature_enforced": bool(settings.get("meta_app_secret", "").strip()),
            "login_max_failures": app.state.login_guard.max_failures,
            "login_lockout_seconds": app.state.login_guard.lockout_seconds,
            "active_lockouts": app.state.login_guard.active_lockout_count(),
            "revoked_sessions_count": repo.revoked_token_count(),
            "webhook_rate_limit_per_min": WEBHOOK_RATE_LIMIT_PER_MIN,
            "webhook_max_body_bytes": MAX_WEBHOOK_BODY_BYTES,
            "recent_security_events": repo.list_security_events(limit=20),
        }

    # --- SQLite Database Backups API (Admin Only) ---

    @app.get("/api/backups")
    async def api_list_backups(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        backup_dir = backup_manager.get_backup_dir(repo.db_path)
        settings = repo.get_all_settings(masked=False)
        retention = int(settings.get("backup_retention_count", "14") or "14")
        db_size = repo.db_path.stat().st_size if repo.db_path.is_file() else 0
        return {
            "db_size_bytes": db_size,
            "retention_count": retention,
            "backups": backup_manager.list_backups(backup_dir),
        }

    @app.post("/api/backups/create", status_code=201)
    async def api_create_backup(
        body: BackupCreatePayload | None = None,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        payload = body or BackupCreatePayload()
        backup_dir = backup_manager.get_backup_dir(repo.db_path)
        settings = repo.get_all_settings(masked=False)
        retention = int(settings.get("backup_retention_count", "14") or "14")
        created = backup_manager.create_sqlite_backup(
            db_path=repo.db_path,
            backup_dir=backup_dir,
            label=payload.label,
            compress=payload.compress,
            max_backups=retention,
        )
        repo.add_webhook_log(
            "system",
            "backup_created",
            200,
            f"Admin {admin['usr']} created SQLite backup {created['filename']} ({created['size_bytes']} bytes)",
        )
        return {
            "ok": True,
            "filename": created["filename"],
            "size_bytes": created["size_bytes"],
            "compressed": created["compressed"],
            "created_at": created["created_at"],
            "pruned_count": created["pruned_count"],
        }

    @app.get("/api/backups/{filename}/download")
    async def api_download_backup(
        filename: str,
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> FileResponse:
        backup_dir = backup_manager.get_backup_dir(repo.db_path)
        target = backup_manager.resolve_backup_file(backup_dir, filename)
        if not target:
            raise HTTPException(status_code=404, detail="Backup file not found.")
        media = "application/gzip" if target.name.endswith(".gz") else "application/octet-stream"
        return FileResponse(path=target, media_type=media, filename=target.name)

    @app.delete("/api/backups/{filename}")
    async def api_delete_backup(
        filename: str,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, bool]:
        backup_dir = backup_manager.get_backup_dir(repo.db_path)
        if not backup_manager.delete_backup(backup_dir, filename):
            raise HTTPException(status_code=404, detail="Backup file not found.")
        repo.add_webhook_log(
            "system",
            "backup_deleted",
            200,
            f"Admin {admin['usr']} deleted backup {filename}",
        )
        return {"deleted": True}

    # --- Internal Contact Notes, Chat Transcript Export, Failed Retry & DB Maintenance (v1.14.0) ---

    @app.patch("/api/contacts/{contact_id}/notes")
    async def api_update_contact_notes(
        contact_id: int,
        body: ContactNotesPayload,
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        updated = repo.update_contact_notes(contact_id, body.notes)
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found.")
        return updated

    @app.get("/api/contacts/{contact_id}/export")
    async def api_export_contact_transcript(
        contact_id: int,
        format: str = Query(default="txt", pattern="^(txt|json)$"),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> Response:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")
        messages = repo.get_contact_messages(contact_id, limit=5000)
        safe_id = "".join(ch for ch in str(contact.get("external_id", contact_id)) if ch.isalnum() or ch in ("-", "_"))[:40] or str(contact_id)

        if format == "json":
            payload = {
                "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "contact": contact,
                "messages": messages,
            }
            return Response(
                content=json.dumps(payload, ensure_ascii=False, indent=2),
                media_type="application/json; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="omni-chat-{contact["platform"]}-{safe_id}.json"'
                },
            )

        lines = [
            f"OmniAI Hub Conversation Transcript",
            f"Customer: {contact.get('display_name') or contact.get('external_id')}",
            f"Platform: {contact.get('platform', '').upper()} | External ID: {contact.get('external_id', '')}",
            f"CRM Tags: {contact.get('tags') or '-'}",
            f"Internal Notes: {contact.get('notes') or '-'}",
            f"AI Paused (Human Takeover): {'Yes' if contact.get('ai_paused') else 'No'}",
            f"Exported (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "=" * 64,
            "",
        ]
        for m in messages:
            sender = (
                "Customer"
                if m.get("direction") == "inbound"
                else "Human Agent"
                if m.get("sender_type") == "human"
                else "AI"
            )
            status_suffix = f" [FAILED: {m.get('error_detail')}]" if m.get("status") == "failed" else ""
            lines.append(f"[{m.get('created_at', '')}] {sender}{status_suffix}:")
            lines.append(str(m.get("content", "")))
            lines.append("")

        return Response(
            content="\n".join(lines),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="omni-chat-{contact["platform"]}-{safe_id}.txt"'
            },
        )

    @app.post("/api/messages/retry-all")
    async def api_retry_all_failed_messages(
        body: RetryAllFailedPayload,
        user: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        platform_filter = (body.platform or "").strip().lower() or None
        if platform_filter is not None and platform_filter not in ("whatsapp", "messenger"):
            raise HTTPException(
                status_code=400,
                detail="Platform must be 'whatsapp', 'messenger', or omitted.",
            )

        all_failed = repo.list_failed_messages(limit=200)
        if platform_filter:
            matching = [
                m for m in all_failed if (m.get("platform") or "").lower() == platform_filter
            ]
        else:
            matching = list(all_failed)

        targets = matching[: body.limit]
        settings = repo.get_all_settings(masked=False)
        succeeded = 0
        failed_count = 0
        results: list[dict[str, Any]] = []

        for msg in targets:
            mid = int(msg["id"])
            cid = int(msg["contact_id"])
            contact = repo.get_contact(cid)
            if not contact:
                failed_count += 1
                results.append(
                    {
                        "message_id": mid,
                        "contact_id": cid,
                        "platform": msg.get("platform", ""),
                        "ok": False,
                        "error": "Contact not found.",
                    }
                )
                continue

            plat = contact["platform"]
            try:
                if plat == "whatsapp":
                    sent_ids = await meta_client.send_whatsapp_text(
                        phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                        access_token=settings.get("whatsapp_access_token", ""),
                        provider=settings.get("whatsapp_provider", "cloud_api"),
                        qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                        qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                        recipient_phone=contact["external_id"],
                        text=msg["content"],
                    )
                else:
                    sent_ids = await meta_client.send_messenger_text(
                        page_access_token=settings.get("messenger_page_token", ""),
                        recipient_psid=contact["external_id"],
                        text=msg["content"],
                    )
                ext_id = sent_ids[0] if sent_ids else None
                updated = repo.mark_message_retry_result(
                    mid, success=True, external_msg_id=ext_id
                )
                succeeded += 1
                results.append(
                    {
                        "message_id": mid,
                        "contact_id": cid,
                        "platform": plat,
                        "ok": True,
                        "error": None,
                    }
                )
                await app.state.realtime.broadcast(
                    "message_updated",
                    {"contact_id": cid, "message": updated},
                )
            except Exception as exc:
                updated = repo.mark_message_retry_result(
                    mid, success=False, error_detail=str(exc)
                )
                failed_count += 1
                results.append(
                    {
                        "message_id": mid,
                        "contact_id": cid,
                        "platform": plat,
                        "ok": False,
                        "error": str(exc),
                    }
                )
                await app.state.realtime.broadcast(
                    "message_updated",
                    {"contact_id": cid, "message": updated},
                )

        remaining = len(repo.list_failed_messages(limit=200))
        scope = platform_filter or "all"
        repo.add_webhook_log(
            "system",
            "message_retry_all",
            200,
            f"Bulk retry ({scope}) by {user['usr']}: attempted={len(targets)} succeeded={succeeded} failed={failed_count} remaining={remaining}",
        )
        return {
            "ok": True,
            "platform": platform_filter,
            "attempted": len(targets),
            "succeeded": succeeded,
            "failed": failed_count,
            "remaining": remaining,
            "results": results,
        }

    @app.get("/api/messages/failed")
    async def api_list_failed_messages(
        limit: int = Query(default=50, ge=1, le=200),
        _: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> list[dict[str, Any]]:
        return repo.list_failed_messages(limit=limit)

    @app.post("/api/messages/{message_id}/retry")
    async def api_retry_failed_message(
        message_id: int,
        user: dict = Depends(require_user),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        msg = repo.get_message(message_id)
        if not msg:
            raise HTTPException(status_code=404, detail="Message not found.")
        if msg.get("direction") != "outbound" or msg.get("status") != "failed":
            raise HTTPException(
                status_code=400,
                detail="Only failed outbound messages can be retried.",
            )
        contact = repo.get_contact(int(msg["contact_id"]))
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")

        settings = repo.get_all_settings(masked=False)
        try:
            if contact["platform"] == "whatsapp":
                sent_ids = await meta_client.send_whatsapp_text(
                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),
                    access_token=settings.get("whatsapp_access_token", ""),
                    provider=settings.get("whatsapp_provider", "cloud_api"),
                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),
                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),
                    recipient_phone=contact["external_id"],
                    text=msg["content"],
                )
            else:
                sent_ids = await meta_client.send_messenger_text(
                    page_access_token=settings.get("messenger_page_token", ""),
                    recipient_psid=contact["external_id"],
                    text=msg["content"],
                )
            ext_id = sent_ids[0] if sent_ids else None
            updated = repo.mark_message_retry_result(
                message_id, success=True, external_msg_id=ext_id
            )
            repo.add_webhook_log(
                contact["platform"],
                "message_retry_ok",
                200,
                f"Retried failed message #{message_id} by {user['usr']}",
            )
            await app.state.realtime.broadcast(
                "message_updated",
                {"contact_id": contact["id"], "message": updated},
            )
            return {"ok": True, "message": updated}
        except Exception as exc:
            updated = repo.mark_message_retry_result(
                message_id, success=False, error_detail=str(exc)
            )
            repo.add_webhook_log(
                contact["platform"],
                "message_retry_failed",
                502,
                f"Retry failed for message #{message_id}: {exc}",
            )
            await app.state.realtime.broadcast(
                "message_updated",
                {"contact_id": contact["id"], "message": updated},
            )
            raise HTTPException(status_code=502, detail=f"Meta API retry failed: {exc}")

    @app.get("/api/maintenance/status")
    async def api_maintenance_status(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        return repo.get_storage_maintenance_status()

    @app.post("/api/maintenance/cleanup")
    async def api_maintenance_cleanup(
        body: MaintenanceCleanupPayload,
        admin: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, Any]:
        result = repo.run_retention_cleanup(
            webhook_logs_days=body.webhook_logs_days,
            llm_logs_days=body.llm_logs_days,
            prune_revoked_tokens=body.prune_revoked_tokens,
            wal_checkpoint=body.wal_checkpoint,
        )
        repo.add_webhook_log(
            "system",
            "db_maintenance",
            200,
            (
                f"Cleanup by {admin['usr']}: pruned {result['deleted_webhook_logs']} webhook logs, "
                f"{result['deleted_llm_logs']} LLM logs, {result['deleted_revoked_tokens']} expired tokens"
            ),
        )
        return result

    @app.websocket("/ws/inbox")
    async def ws_inbox(websocket: WebSocket) -> None:
        token = websocket.cookies.get(SESSION_COOKIE_NAME)
        session = _resolve_active_session(token, app.state.db)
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
                        "role": session["role"],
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

    app.include_router(create_intelligence_router(app.state.db, require_user, require_admin))

    return app


app = create_app()
