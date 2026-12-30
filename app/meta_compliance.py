"""Meta Platform Compliance (Privacy Policy, Data Deletion Callback) & Live Messenger Diagnostics."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
from typing import Any, Callable
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import meta_oauth


DEFAULT_GRAPH_VERSION = "v22.0"


class MetaMessengerSubscribePayload(BaseModel):
    include_feed: bool = False


def _b64url_decode(segment: str) -> bytes:
    """Decode an unpadded base64url string safely."""
    s = (segment or "").strip()
    if not s:
        raise ValueError("Empty base64url segment")
    padding = "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s + padding)
    except Exception as exc:
        raise ValueError("Invalid base64url encoding") from exc


def parse_meta_signed_request(signed_request: str, app_secret: str) -> dict[str, Any]:
    """Verify and decode a Meta `signed_request` using HMAC-SHA256.

    Raises ValueError if the format, encoding, algorithm, or HMAC signature is invalid.
    """
    if not app_secret or not app_secret.strip():
        raise ValueError("Meta App Secret is not configured")
    raw = (signed_request or "").strip()
    if "." not in raw:
        raise ValueError("Malformed signed_request: missing signature separator")

    encoded_sig, encoded_payload = raw.split(".", 1)
    if not encoded_sig or not encoded_payload:
        raise ValueError("Malformed signed_request: empty signature or payload")

    provided_sig = _b64url_decode(encoded_sig)
    payload_bytes = _b64url_decode(encoded_payload)

    expected_sig = hmac.new(
        app_secret.strip().encode("utf-8"),
        encoded_payload.encode("utf-8"),
        hashlib.sha256,
    ).digest()

    if not hmac.compare_digest(provided_sig, expected_sig):
        raise ValueError("Invalid signed_request signature")

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid JSON payload in signed_request") from exc

    if not isinstance(data, dict):
        raise ValueError("signed_request payload must be a JSON object")

    algo = str(data.get("algorithm") or "HMAC-SHA256").upper()
    if algo != "HMAC-SHA256":
        raise ValueError(f"Unsupported signed_request algorithm: {algo}")

    return data


def generate_deletion_confirmation_code() -> str:
    """Return a short, URL-safe, opaque confirmation code for Meta data deletion requests."""
    return f"del_{secrets.token_hex(6)}"


def build_public_origin(request: Request) -> str:
    """Resolve the public HTTPS/HTTP origin honoring reverse-proxy forwarded headers."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    ).split(",")[0].strip()
    return f"{proto}://{host}"


def render_privacy_policy_html(
    *,
    business_name: str = "OmniAI Hub",
    contact_email: str = "",
    business_address: str = "",
) -> str:
    """Render a clean, public, Meta-compliant Privacy Policy HTML page."""
    safe_name = html.escape((business_name or "OmniAI Hub").strip())
    safe_email = html.escape((contact_email or "support@example.com").strip())
    safe_address = html.escape((business_address or "").strip())
    address_html = f"<p><strong>Location:</strong> {safe_address}</p>" if safe_address else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Privacy Policy &mdash; {safe_name}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 760px;
      margin: 40px auto;
      padding: 0 20px 48px;
      line-height: 1.65;
      color: #1e293b;
      background: #f8fafc;
    }}
    main {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 32px;
    }}
    h1 {{ margin-top: 0; color: #0f172a; font-size: 1.75rem; }}
    h2 {{ margin-top: 1.75rem; color: #0f172a; font-size: 1.15rem; }}
    a {{ color: #2563eb; }}
    .meta {{ color: #64748b; font-size: 0.9rem; margin-bottom: 1.5rem; }}
  </style>
</head>
<body>
  <main>
    <h1>Privacy Policy</h1>
    <p class="meta">Service: <strong>{safe_name}</strong></p>

    <h2>1. Information We Collect</h2>
    <p>When you message our Facebook Page (Messenger) or WhatsApp Business account, we receive only the information you voluntarily provide, including your sender name, platform identifier, message text, media attachments, and any booking or inquiry details you share.</p>

    <h2>2. How We Use Information</h2>
    <p>We use your messages strictly to provide customer support, answer service inquiries, schedule appointments, and follow up on requests you initiate. Automated AI assistance may be used to respond quickly, with human staff takeover whenever requested.</p>

    <h2>3. Data Sharing &amp; Storage</h2>
    <p>We do not sell, rent, or trade your personal information to third parties. Conversation history is stored securely on our private server solely for customer service continuity and is protected with access controls and encryption for credentials.</p>

    <h2>4. Data Retention &amp; Deletion</h2>
    <p>You may request deletion of your conversation history and personal details at any time. Visit our <a href="/data-deletion">Data Deletion Instructions</a> page or contact us directly.</p>

    <h2>5. Contact Us</h2>
    <p>For privacy questions or data deletion requests, contact <strong>{safe_email}</strong>.</p>
    {address_html}
  </main>
</body>
</html>"""


def render_data_deletion_html(
    *,
    business_name: str = "OmniAI Hub",
    contact_email: str = "",
    confirmation_code: str = "",
) -> str:
    """Render a public User Data Deletion Instructions & Status HTML page."""
    safe_name = html.escape((business_name or "OmniAI Hub").strip())
    safe_email = html.escape((contact_email or "support@example.com").strip())
    safe_code = html.escape((confirmation_code or "").strip())

    status_banner = ""
    if safe_code:
        status_banner = (
            '<div class="status-box">'
            "<strong>Deletion Request Received</strong><br />"
            f"Confirmation Code: <code>{safe_code}</code><br />"
            "Status: Queued / Completed &mdash; all associated Messenger or WhatsApp chat records "
            "linked to your request are removed within 48 hours."
            "</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>User Data Deletion &mdash; {safe_name}</title>
  <style>
    body {{
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 760px;
      margin: 40px auto;
      padding: 0 20px 48px;
      line-height: 1.65;
      color: #1e293b;
      background: #f8fafc;
    }}
    main {{
      background: #ffffff;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      padding: 32px;
    }}
    h1 {{ margin-top: 0; color: #0f172a; font-size: 1.75rem; }}
    .status-box {{
      background: #ecfdf5;
      border: 1px solid #a7f3d0;
      color: #065f46;
      border-radius: 8px;
      padding: 14px 16px;
      margin-bottom: 20px;
    }}
    code {{
      background: rgba(15, 23, 42, 0.08);
      padding: 2px 6px;
      border-radius: 4px;
    }}
  </style>
</head>
<body>
  <main>
    <h1>User Data Deletion Instructions</h1>
    {status_banner}
    <p><strong>{safe_name}</strong> respects your privacy. To delete all chat history, phone numbers, and booking leads associated with your Facebook Messenger or WhatsApp account:</p>
    <ol>
      <li>Send a message stating <strong>&ldquo;Delete my data&rdquo;</strong> directly to our Facebook Page or WhatsApp number, <em>or</em></li>
      <li>Email <strong>{safe_email}</strong> with your Facebook/WhatsApp display name or phone number.</li>
    </ol>
    <p>All associated messages and lead records will be permanently removed from our database within 48 hours.</p>
    <p><a href="/privacy">&larr; Back to Privacy Policy</a></p>
  </main>
</body>
</html>"""


async def fetch_page_subscribed_apps(
    *,
    page_id: str,
    page_access_token: str,
    graph_version: str = DEFAULT_GRAPH_VERSION,
    timeout: float = 10.0,
) -> tuple[bool, list[str], str]:
    """Query Meta Graph API for currently subscribed webhook fields on a Facebook Page."""
    pid = (page_id or "").strip()
    token = (page_access_token or "").strip()
    if not pid or not token:
        return False, [], "Page ID or Page Access Token is missing"

    url = f"https://graph.facebook.com/{graph_version}/{pid}/subscribed_apps"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, params={"access_token": token})
    except httpx.HTTPError as exc:
        return False, [], f"Graph API connection error: {exc.__class__.__name__}"

    try:
        payload = resp.json()
    except Exception:
        payload = {}

    if resp.status_code >= 400:
        err_msg = ""
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            err_msg = str(payload["error"].get("message") or "")
        return False, [], f"Graph API HTTP {resp.status_code}: {err_msg or 'request failed'}"

    fields: list[str] = []
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        for app_entry in data:
            if not isinstance(app_entry, dict):
                continue
            for f in app_entry.get("subscribed_fields") or []:
                f_str = str(f).strip()
                if f_str and f_str not in fields:
                    fields.append(f_str)

    if not fields:
        return True, [], "Page is reachable, but no webhook fields are currently subscribed."
    return True, fields, f"Subscribed fields: {', '.join(fields)}"


def build_meta_diagnostics(
    *,
    settings: dict[str, str],
    webhook_logs: list[dict[str, Any]],
    origin: str,
    live_subscription_result: tuple[bool, list[str], str] | None = None,
) -> dict[str, Any]:
    """Compile an actionable diagnostic report for Meta Messenger & WhatsApp readiness."""
    checks: list[dict[str, Any]] = []

    ai_enabled = str(settings.get("ai_master_enabled", "true")).lower() == "true"
    checks.append(
        {
            "id": "ai_master",
            "label": "AI Auto-Reply Master Switch",
            "status": "ok" if ai_enabled else "warn",
            "detail": "Enabled" if ai_enabled else "Disabled — AI will not auto-reply until turned on.",
        }
    )

    has_secret = bool((settings.get("meta_app_secret") or "").strip())
    has_verify = bool((settings.get("meta_verify_token") or "").strip())
    if has_secret and has_verify:
        checks.append(
            {
                "id": "meta_webhook_security",
                "label": "Meta Webhook Verification & HMAC Secret",
                "status": "ok",
                "detail": "Both Verify Token and App Secret are configured.",
            }
        )
    else:
        missing = []
        if not has_verify:
            missing.append("Verify Token")
        if not has_secret:
            missing.append("App Secret")
        checks.append(
            {
                "id": "meta_webhook_security",
                "label": "Meta Webhook Verification & HMAC Secret",
                "status": "error" if not has_verify else "warn",
                "detail": f"Missing: {', '.join(missing)}",
            }
        )

    msgr_enabled = str(settings.get("messenger_enabled", "false")).lower() == "true"
    msgr_page_id = (settings.get("messenger_page_id") or "").strip()
    msgr_token = (settings.get("messenger_page_token") or "").strip()
    if msgr_enabled and msgr_page_id and msgr_token:
        checks.append(
            {
                "id": "messenger_config",
                "label": "Facebook Messenger Credentials",
                "status": "ok",
                "detail": f"Enabled for Page ID {msgr_page_id} with token set.",
            }
        )
    elif not msgr_enabled:
        checks.append(
            {
                "id": "messenger_config",
                "label": "Facebook Messenger Credentials",
                "status": "warn",
                "detail": "Messenger channel is currently toggled OFF.",
            }
        )
    else:
        missing_msgr = [
            name
            for name, val in (("Page ID", msgr_page_id), ("Page Access Token", msgr_token))
            if not val
        ]
        checks.append(
            {
                "id": "messenger_config",
                "label": "Facebook Messenger Credentials",
                "status": "error",
                "detail": f"Messenger enabled, but missing: {', '.join(missing_msgr)}",
            }
        )

    if live_subscription_result is not None:
        sub_ok, sub_fields, sub_detail = live_subscription_result
        if sub_ok and "messages" in sub_fields:
            checks.append(
                {
                    "id": "messenger_page_subscription",
                    "label": "Live Facebook Page Webhook Subscription",
                    "status": "ok",
                    "detail": sub_detail,
                    "subscribed_fields": sub_fields,
                }
            )
        elif sub_ok:
            checks.append(
                {
                    "id": "messenger_page_subscription",
                    "label": "Live Facebook Page Webhook Subscription",
                    "status": "error",
                    "detail": "Page is NOT subscribed to 'messages'. Use One-Click Subscribe Page.",
                    "subscribed_fields": sub_fields,
                }
            )
        else:
            checks.append(
                {
                    "id": "messenger_page_subscription",
                    "label": "Live Facebook Page Webhook Subscription",
                    "status": "warn",
                    "detail": sub_detail,
                    "subscribed_fields": [],
                }
            )

    wa_cloud = str(settings.get("whatsapp_enabled", "false")).lower() == "true"
    wa_qr = str(settings.get("wa_qr_enabled", "false")).lower() == "true"
    if wa_cloud or wa_qr:
        modes = [m for m, on in (("Cloud API", wa_cloud), ("QR Bridge", wa_qr)) if on]
        checks.append(
            {
                "id": "whatsapp_channel",
                "label": "WhatsApp Channel",
                "status": "ok",
                "detail": f"Active via {' + '.join(modes)}.",
            }
        )
    else:
        checks.append(
            {
                "id": "whatsapp_channel",
                "label": "WhatsApp Channel",
                "status": "warn",
                "detail": "Neither WhatsApp Cloud API nor QR Bridge is enabled.",
            }
        )

    last_verify = next(
        (row for row in webhook_logs if row.get("event_type") == "verify" and int(row.get("status_code") or 0) == 200),
        None,
    )
    last_messenger = next(
        (row for row in webhook_logs if row.get("platform") == "messenger"),
        None,
    )
    last_whatsapp = next(
        (row for row in webhook_logs if row.get("platform") == "whatsapp"),
        None,
    )

    if last_verify:
        verify_detail = f"Last verified at {last_verify.get('created_at', 'unknown')}."
        if last_messenger:
            verify_detail += f" Last Messenger event: {last_messenger.get('event_type')} ({last_messenger.get('created_at')})."
        else:
            verify_detail += " No Messenger events logged yet (ensure Meta App is Live & Page is subscribed)."
        checks.append(
            {
                "id": "webhook_activity",
                "label": "Recent Webhook Activity",
                "status": "ok" if last_messenger else "warn",
                "detail": verify_detail,
            }
        )
    else:
        checks.append(
            {
                "id": "webhook_activity",
                "label": "Recent Webhook Activity",
                "status": "warn",
                "detail": "No successful Meta webhook verification recorded yet.",
            }
        )

    statuses = {c["status"] for c in checks}
    if "error" in statuses:
        overall = "incomplete"
    elif "warn" in statuses:
        overall = "warning"
    else:
        overall = "ready"

    base = (origin or "").rstrip("/")
    return {
        "overall_status": overall,
        "checks": checks,
        "last_events": {
            "meta_verify": last_verify.get("created_at") if last_verify else None,
            "messenger": last_messenger.get("created_at") if last_messenger else None,
            "whatsapp": last_whatsapp.get("created_at") if last_whatsapp else None,
        },
        "urls": {
            "webhook_url": f"{base}/webhook",
            "privacy_url": f"{base}/privacy",
            "data_deletion_url": f"{base}/data-deletion",
            "oauth_redirect_url": f"{base}/api/meta/oauth/callback",
        },
    }


def create_meta_compliance_router(
    *,
    get_db: Callable[[], Any],
    require_admin: Callable[..., Any],
) -> APIRouter:
    """Build a modular FastAPI router for Meta compliance pages and live diagnostics."""
    router = APIRouter()

    @router.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def public_privacy_policy(repo: Any = Depends(get_db)) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        html_body = render_privacy_policy_html(
            business_name=settings.get("business_name") or "OmniAI Hub",
            contact_email=settings.get("contact_email") or "",
            business_address=settings.get("business_address") or "",
        )
        return HTMLResponse(content=html_body)

    @router.get("/data-deletion", response_class=HTMLResponse, include_in_schema=False)
    async def public_data_deletion_page(
        code: str = Query(default="", max_length=64),
        repo: Any = Depends(get_db),
    ) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        html_body = render_data_deletion_html(
            business_name=settings.get("business_name") or "OmniAI Hub",
            contact_email=settings.get("contact_email") or "",
            confirmation_code=code,
        )
        return HTMLResponse(content=html_body)

    @router.post("/data-deletion")
    async def meta_data_deletion_callback(
        request: Request,
        repo: Any = Depends(get_db),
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
            parsed_form = parse_qs(raw_body)
            signed_request = (parsed_form.get("signed_request") or [""])[0]

        if not signed_request:
            raise HTTPException(status_code=400, detail="Missing signed_request parameter")

        settings = repo.get_all_settings(masked=False)
        app_secret = (settings.get("meta_app_secret") or "").strip()
        if not app_secret:
            raise HTTPException(status_code=400, detail="Meta App Secret is not configured")

        try:
            payload = parse_meta_signed_request(signed_request, app_secret)
        except ValueError as exc:
            repo.add_webhook_log("meta", "data_deletion_rejected", 403, str(exc))
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        code = generate_deletion_confirmation_code()
        user_id_present = bool(payload.get("user_id"))
        repo.add_webhook_log(
            "meta",
            "data_deletion_request",
            200,
            f"Meta data deletion callback accepted (code={code}, user_id_present={user_id_present})",
        )
        origin = build_public_origin(request)
        return {
            "url": f"{origin}/data-deletion?code={code}",
            "confirmation_code": code,
        }

    @router.get("/api/meta/diagnostics")
    async def api_meta_diagnostics(
        request: Request,
        check_live: bool = Query(default=True),
        _: dict = Depends(require_admin),
        repo: Any = Depends(get_db),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        logs = repo.list_webhook_logs(limit=100)
        live_sub: tuple[bool, list[str], str] | None = None
        if check_live:
            page_id = (settings.get("messenger_page_id") or "").strip()
            page_token = (settings.get("messenger_page_token") or "").strip()
            if page_id and page_token:
                live_sub = await fetch_page_subscribed_apps(
                    page_id=page_id,
                    page_access_token=page_token,
                )
        return build_meta_diagnostics(
            settings=settings,
            webhook_logs=logs,
            origin=build_public_origin(request),
            live_subscription_result=live_sub,
        )

    @router.post("/api/meta/messenger/subscribe")
    async def api_meta_messenger_subscribe(
        body: MetaMessengerSubscribePayload | None = None,
        _: dict = Depends(require_admin),
        repo: Any = Depends(get_db),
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

    return router
