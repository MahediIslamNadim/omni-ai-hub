"""Meta One-Click OAuth (Facebook Page Messenger + WhatsApp Business Cloud API) helper.

Handles:
- Cryptographic CSRF state generation & single-use verification
- Meta Graph API v21.0 OAuth code -> short-lived -> long-lived token exchange
- Automatic discovery of Facebook Pages (with never-expiring Page Access Tokens)
  and WhatsApp Business Accounts / Phone Numbers
- Automatic Webhook subscription for Pages and WhatsApp Business Accounts
- Short-lived server-side discovery session store so raw tokens never touch browser DOM
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

GRAPH_API_VERSION = "v21.0"
GRAPH_BASE_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
OAUTH_DIALOG_URL = f"https://www.facebook.com/{GRAPH_API_VERSION}/dialog/oauth"

DEFAULT_META_OAUTH_SCOPES = (
    "pages_show_list",
    "pages_messaging",
    "pages_manage_metadata",
    "pages_read_engagement",
    "pages_manage_engagement",
    "whatsapp_business_management",
    "whatsapp_business_messaging",
    "business_management",
)

DEFAULT_PAGE_WEBHOOK_FIELDS = "messages,messaging_postbacks,feed"


class MetaOAuthError(RuntimeError):
    """Raised when a Meta OAuth or Graph API step fails."""


@dataclass
class OAuthStateRecord:
    redirect_uri: str
    username: str
    created_at: float


@dataclass
class DiscoveredPage:
    id: str
    name: str
    category: str
    access_token: str

    def public_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "category": self.category}


@dataclass
class DiscoveredWhatsAppNumber:
    waba_id: str
    waba_name: str
    phone_number_id: str
    display_phone_number: str
    verified_name: str

    def public_dict(self) -> dict[str, str]:
        return {
            "waba_id": self.waba_id,
            "waba_name": self.waba_name,
            "phone_number_id": self.phone_number_id,
            "display_phone_number": self.display_phone_number,
            "verified_name": self.verified_name,
        }


@dataclass
class DiscoverySession:
    session_id: str
    username: str
    user_access_token: str
    pages: list[DiscoveredPage] = field(default_factory=list)
    whatsapp_numbers: list[DiscoveredWhatsAppNumber] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)

    def public_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "pages": [p.public_dict() for p in self.pages],
            "whatsapp_numbers": [w.public_dict() for w in self.whatsapp_numbers],
        }


class OAuthStateStore:
    """Thread-safe, TTL-bounded, single-use CSRF state store for OAuth flows."""

    def __init__(self, *, ttl_seconds: int = 600, max_items: int = 500) -> None:
        self._ttl = max(60, int(ttl_seconds))
        self._max_items = max(10, int(max_items))
        self._items: dict[str, OAuthStateRecord] = {}
        self._lock = threading.Lock()

    def create(self, *, redirect_uri: str, username: str) -> str:
        now = time.monotonic()
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune(now)
            if len(self._items) >= self._max_items:
                oldest = next(iter(self._items))
                del self._items[oldest]
            self._items[token] = OAuthStateRecord(
                redirect_uri=redirect_uri,
                username=username,
                created_at=now,
            )
        return token

    def consume(self, token: str) -> OAuthStateRecord | None:
        if not token:
            return None
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            rec = self._items.pop(token, None)
            if rec is None or (now - rec.created_at) > self._ttl:
                return None
            return rec

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._items.items() if (now - v.created_at) > self._ttl]
        for k in expired:
            del self._items[k]


class OAuthDiscoveryStore:
    """Thread-safe, TTL-bounded server-side store holding discovered Meta assets before save."""

    def __init__(self, *, ttl_seconds: int = 600, max_items: int = 200) -> None:
        self._ttl = max(60, int(ttl_seconds))
        self._max_items = max(10, int(max_items))
        self._sessions: dict[str, DiscoverySession] = {}
        self._lock = threading.Lock()

    def save(
        self,
        *,
        username: str,
        user_access_token: str,
        pages: list[DiscoveredPage],
        whatsapp_numbers: list[DiscoveredWhatsAppNumber],
    ) -> DiscoverySession:
        now = time.monotonic()
        sid = secrets.token_urlsafe(24)
        sess = DiscoverySession(
            session_id=sid,
            username=username,
            user_access_token=user_access_token,
            pages=pages,
            whatsapp_numbers=whatsapp_numbers,
            created_at=now,
        )
        with self._lock:
            self._prune(now)
            if len(self._sessions) >= self._max_items:
                oldest = next(iter(self._sessions))
                del self._sessions[oldest]
            self._sessions[sid] = sess
        return sess

    def get(self, session_id: str) -> DiscoverySession | None:
        if not session_id:
            return None
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            sess = self._sessions.get(session_id)
            if sess is None or (now - sess.created_at) > self._ttl:
                self._sessions.pop(session_id, None)
                return None
            return sess

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._sessions.items() if (now - v.created_at) > self._ttl]
        for k in expired:
            del self._sessions[k]


def build_meta_oauth_url(
    *,
    app_id: str,
    redirect_uri: str,
    state: str,
    scopes: tuple[str, ...] = DEFAULT_META_OAUTH_SCOPES,
) -> str:
    """Build the Meta OAuth authorization dialog URL."""
    clean_app_id = (app_id or "").strip()
    if not clean_app_id:
        raise MetaOAuthError("Meta App ID is required.")
    params = {
        "client_id": clean_app_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "response_type": "code",
        "scope": ",".join(scopes),
    }
    return f"{OAUTH_DIALOG_URL}?{urlencode(params)}"


async def _graph_get(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, str],
) -> dict[str, Any]:
    url = f"{GRAPH_BASE_URL}/{path.lstrip('/')}"
    resp = await client.get(url, params=params)
    try:
        data = resp.json()
    except Exception as exc:
        raise MetaOAuthError(f"Meta Graph API returned non-JSON response (HTTP {resp.status_code}).") from exc
    if resp.status_code >= 400 or "error" in data:
        err = data.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise MetaOAuthError(msg or f"Meta Graph API error (HTTP {resp.status_code}).")
    return data


async def exchange_code_for_long_lived_token(
    *,
    app_id: str,
    app_secret: str,
    redirect_uri: str,
    code: str,
    timeout: float = 20.0,
) -> str:
    """Exchange OAuth authorization code for a 60-day long-lived Meta User Access Token."""
    clean_app_id = (app_id or "").strip()
    clean_secret = (app_secret or "").strip()
    if not clean_app_id or not clean_secret:
        raise MetaOAuthError("Meta App ID and Meta App Secret must be configured first.")

    async with httpx.AsyncClient(timeout=timeout) as client:
        short_data = await _graph_get(
            client,
            "oauth/access_token",
            {
                "client_id": clean_app_id,
                "client_secret": clean_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        short_token = str(short_data.get("access_token") or "").strip()
        if not short_token:
            raise MetaOAuthError("Meta did not return an access_token for the authorization code.")

        try:
            long_data = await _graph_get(
                client,
                "oauth/access_token",
                {
                    "grant_type": "fb_exchange_token",
                    "client_id": clean_app_id,
                    "client_secret": clean_secret,
                    "fb_exchange_token": short_token,
                },
            )
            long_token = str(long_data.get("access_token") or "").strip()
            return long_token or short_token
        except MetaOAuthError:
            return short_token


async def discover_meta_assets(
    *,
    user_access_token: str,
    timeout: float = 20.0,
) -> tuple[list[DiscoveredPage], list[DiscoveredWhatsAppNumber]]:
    """Discover accessible Facebook Pages and WhatsApp Business phone numbers."""
    pages: list[DiscoveredPage] = []
    wa_numbers: list[DiscoveredWhatsAppNumber] = []

    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            pages_data = await _graph_get(
                client,
                "me/accounts",
                {
                    "fields": "id,name,category,access_token",
                    "limit": "50",
                    "access_token": user_access_token,
                },
            )
            for item in pages_data.get("data") or []:
                pid = str(item.get("id") or "").strip()
                ptoken = str(item.get("access_token") or "").strip()
                if pid and ptoken:
                    pages.append(
                        DiscoveredPage(
                            id=pid,
                            name=str(item.get("name") or pid).strip(),
                            category=str(item.get("category") or "").strip(),
                            access_token=ptoken,
                        )
                    )
        except MetaOAuthError:
            pass

        try:
            biz_data = await _graph_get(
                client,
                "me/businesses",
                {
                    "fields": "id,name,owned_whatsapp_business_accounts{id,name,phone_numbers{id,display_phone_number,verified_name}}",
                    "limit": "25",
                    "access_token": user_access_token,
                },
            )
            seen_phone_ids: set[str] = set()
            for biz in biz_data.get("data") or []:
                wabas = (biz.get("owned_whatsapp_business_accounts") or {}).get("data") or []
                for waba in wabas:
                    waba_id = str(waba.get("id") or "").strip()
                    waba_name = str(waba.get("name") or waba_id).strip()
                    phones = (waba.get("phone_numbers") or {}).get("data") or []
                    for ph in phones:
                        phone_id = str(ph.get("id") or "").strip()
                        if not phone_id or phone_id in seen_phone_ids:
                            continue
                        seen_phone_ids.add(phone_id)
                        wa_numbers.append(
                            DiscoveredWhatsAppNumber(
                                waba_id=waba_id,
                                waba_name=waba_name,
                                phone_number_id=phone_id,
                                display_phone_number=str(ph.get("display_phone_number") or "").strip(),
                                verified_name=str(ph.get("verified_name") or waba_name).strip(),
                            )
                        )
        except MetaOAuthError:
            pass

    return pages, wa_numbers


async def subscribe_page_webhook(
    *,
    page_id: str,
    page_access_token: str,
    fields: str = DEFAULT_PAGE_WEBHOOK_FIELDS,
    timeout: float = 15.0,
) -> tuple[bool, str]:
    """Subscribe a Facebook Page to this app's Webhook events (Messenger + Comment-to-DM)."""
    url = f"{GRAPH_BASE_URL}/{page_id}/subscribed_apps"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                url,
                data={
                    "subscribed_fields": fields,
                    "access_token": page_access_token,
                },
            )
            data = resp.json() if resp.content else {}
            if resp.status_code < 400 and data.get("success") is True:
                return True, "Page webhook subscribed"
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else f"HTTP {resp.status_code}"
            return False, str(msg)
    except Exception as exc:
        return False, str(exc)


async def subscribe_waba_webhook(
    *,
    waba_id: str,
    access_token: str,
    timeout: float = 15.0,
) -> tuple[bool, str]:
    """Subscribe a WhatsApp Business Account to this app's Webhook events."""
    if not waba_id:
        return False, "Missing WABA ID"
    url = f"{GRAPH_BASE_URL}/{waba_id}/subscribed_apps"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, data={"access_token": access_token})
            data = resp.json() if resp.content else {}
            if resp.status_code < 400 and data.get("success") is True:
                return True, "WhatsApp webhook subscribed"
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else f"HTTP {resp.status_code}"
            return False, str(msg)
    except Exception as exc:
        return False, str(exc)
