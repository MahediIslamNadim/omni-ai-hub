"""Idempotent installer script to wire Meta One-Click OAuth into OmniAI Hub.

Run once on your Ubuntu VPS after `git pull origin main`:
    python3 scripts/apply_meta_oauth_patch.py
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def patch_database() -> bool:
    p = ROOT / "app" / "database.py"
    text = p.read_text(encoding="utf-8")
    if '"meta_app_id": ""' in text:
        return False
    old = '    "meta_verify_token": "",\n    "meta_app_secret": "",'
    new = '    "meta_verify_token": "",\n    "meta_app_id": "",\n    "meta_app_secret": "",'
    if old not in text:
        raise RuntimeError("Could not locate meta_verify_token block in app/database.py")
    p.write_text(text.replace(old, new, 1), encoding="utf-8")
    return True


def patch_main() -> bool:
    p = ROOT / "app" / "main.py"
    text = p.read_text(encoding="utf-8")
    if "/api/meta/oauth/start" in text:
        return False

    if "HTMLResponse" not in text:
        text = text.replace(
            "from fastapi.responses import FileResponse, PlainTextResponse",
            "from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse",
            1,
        )
    if "meta_oauth" not in text:
        text = text.replace(
            "from app import backup_manager, business_hours, handoff, kb_importer, lead_extractor, llm_client, meta_client, telegram_client",
            "from app import backup_manager, business_hours, handoff, kb_importer, lead_extractor, llm_client, meta_client, meta_oauth, telegram_client",
            1,
        )

    anchor_model = "class ToggleAIPayload(BaseModel):\n    paused: bool"
    oauth_model = """class ToggleAIPayload(BaseModel):
    paused: bool


class MetaOAuthConnectPayload(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=128)
    page_id: str = Field(default="", max_length=64)
    whatsapp_phone_number_id: str = Field(default="", max_length=64)
    subscribe_webhooks: bool = True"""
    if anchor_model not in text:
        raise RuntimeError("Could not locate ToggleAIPayload in app/main.py")
    text = text.replace(anchor_model, oauth_model, 1)

    anchor_hub = "    realtime = RealtimeHub()"
    oauth_stores = """    realtime = RealtimeHub()
    oauth_state_store = meta_oauth.OAuthStateStore()
    oauth_discovery_store = meta_oauth.OAuthDiscoveryStore()"""
    if anchor_hub not in text:
        raise RuntimeError("Could not locate RealtimeHub() in app/main.py")
    text = text.replace(anchor_hub, oauth_stores, 1)

    anchor_route = '''    @app.post("/api/settings/rotate-verify-token")
    async def api_rotate_verify_token(
        _: dict = Depends(require_admin),
        repo: Database = Depends(get_db),
    ) -> dict[str, str]:
        new_token = secrets.token_urlsafe(24)
        repo.update_settings({"meta_verify_token": new_token})
        return {"meta_verify_token": new_token}'''

    oauth_routes = anchor_route + '''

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
        return {"auth_url": auth_url, "redirect_uri": redirect_uri, "state": state_token}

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
        }'''
    if anchor_route not in text:
        raise RuntimeError("Could not locate rotate-verify-token route in app/main.py")
    p.write_text(text.replace(anchor_route, oauth_routes, 1), encoding="utf-8")
    return True


def patch_index_html() -> bool:
    p = ROOT / "app" / "static" / "index.html"
    text = p.read_text(encoding="utf-8")
    if "meta-oauth-connect-btn" in text:
        return False
    old = '''          <div class="grid-2">
            <label class="field">
              <span>Meta Verify Token</span>
              <div class="copy-row">
                <input type="text" name="meta_verify_token" id="meta-verify-token" readonly />
                <button type="button" id="rotate-verify-btn" class="btn btn-secondary btn-sm">Rotate</button>
              </div>
            </label>
            <label class="field">
              <span>Meta App Secret (HMAC-SHA256 Security)</span>
              <input type="password" name="meta_app_secret" placeholder="Encrypted in SQLite" />
            </label>
          </div>'''
    new = '''          <div class="webhook-box" style="margin-top: 10px; border-color: rgba(24, 119, 242, 0.35);">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <div>
                <strong>One-Click Connect Facebook Page &amp; WhatsApp (Meta OAuth)</strong>
                <div class="small muted">Save your Meta App ID &amp; App Secret below once, add this Redirect URI in Meta Login settings, then connect with 1 click.</div>
              </div>
              <button type="button" id="meta-oauth-connect-btn" class="btn btn-primary btn-sm">Connect with Facebook / WhatsApp</button>
            </div>
            <div class="copy-row" style="margin-top: 8px;">
              <code id="oauth-redirect-url-display">https://your-domain/api/meta/oauth/callback</code>
              <button type="button" id="copy-oauth-redirect-btn" class="btn btn-secondary btn-sm">Copy Redirect URI</button>
            </div>
            <div id="meta-oauth-picker" class="hidden" style="margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border);">
              <div class="small" style="margin-bottom: 8px;"><strong>Select discovered Meta assets to connect &amp; auto-subscribe Webhooks:</strong></div>
              <div class="grid-2">
                <label class="field">
                  <span>Facebook Page (Messenger &amp; Comments)</span>
                  <select id="meta-oauth-page-select"></select>
                </label>
                <label class="field">
                  <span>WhatsApp Business Number</span>
                  <select id="meta-oauth-wa-select"></select>
                </label>
              </div>
              <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; margin-top:8px; flex-wrap:wrap;">
                <label class="small" style="display:flex; align-items:center; gap:6px; cursor:pointer;">
                  <input type="checkbox" id="meta-oauth-subscribe-chk" checked />
                  Auto-subscribe Page &amp; WhatsApp Webhooks
                </label>
                <div style="display:flex; gap:8px;">
                  <button type="button" id="meta-oauth-cancel-btn" class="btn btn-secondary btn-sm">Cancel</button>
                  <button type="button" id="meta-oauth-apply-btn" class="btn btn-primary btn-sm">Save &amp; Connect Selected</button>
                </div>
              </div>
            </div>
          </div>

          <div class="grid-2">
            <label class="field">
              <span>Meta App ID (Required for 1-Click OAuth)</span>
              <input type="text" name="meta_app_id" placeholder="e.g., 1234567890123456" />
            </label>
            <label class="field">
              <span>Meta App Secret (HMAC-SHA256 &amp; OAuth)</span>
              <input type="password" name="meta_app_secret" placeholder="Encrypted in SQLite" />
            </label>
          </div>
          <label class="field">
            <span>Meta Verify Token</span>
            <div class="copy-row">
              <input type="text" name="meta_verify_token" id="meta-verify-token" readonly />
              <button type="button" id="rotate-verify-btn" class="btn btn-secondary btn-sm">Rotate</button>
            </div>
          </label>'''
    if old not in text:
        raise RuntimeError("Could not locate meta_verify_token block in app/static/index.html")
    p.write_text(text.replace(old, new, 1), encoding="utf-8")
    return True


def patch_app_js() -> bool:
    p = ROOT / "app" / "static" / "app.js"
    text = p.read_text(encoding="utf-8")
    if "activeMetaOAuthSessionId" in text:
        return False
    anchor = '''document.getElementById("copy-webhook-btn").addEventListener("click", async () => {
  const url = document.getElementById("webhook-url-display").textContent;
  await navigator.clipboard.writeText(url);
  showToast("Webhook URL copied!");
});'''
    addition = anchor + '''

// --- Meta One-Click OAuth Connect (Facebook Page + WhatsApp) ---
let activeMetaOAuthSessionId = "";

function initMetaOAuthRedirectDisplay() {
  const el = document.getElementById("oauth-redirect-url-display");
  if (el) {
    el.textContent = `${window.location.origin}/api/meta/oauth/callback`;
  }
}
initMetaOAuthRedirectDisplay();

const copyOAuthRedirectBtn = document.getElementById("copy-oauth-redirect-btn");
if (copyOAuthRedirectBtn) {
  copyOAuthRedirectBtn.addEventListener("click", async () => {
    const url = document.getElementById("oauth-redirect-url-display")?.textContent || "";
    if (url) {
      await navigator.clipboard.writeText(url);
      showToast("OAuth Redirect URI copied!");
    }
  });
}

async function openMetaOAuthDiscovery(sessionId) {
  try {
    const data = await api(`/api/meta/oauth/session/${encodeURIComponent(sessionId)}`);
    activeMetaOAuthSessionId = data.session_id;
    const pageSel = document.getElementById("meta-oauth-page-select");
    const waSel = document.getElementById("meta-oauth-wa-select");
    const picker = document.getElementById("meta-oauth-picker");
    if (!pageSel || !waSel || !picker) return;

    pageSel.innerHTML = `<option value="">-- Skip Facebook Page --</option>` +
      (data.pages || []).map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)} (${escapeHtml(p.id)})</option>`).join("");
    if ((data.pages || []).length === 1) pageSel.value = data.pages[0].id;

    waSel.innerHTML = `<option value="">-- Skip WhatsApp Number --</option>` +
      (data.whatsapp_numbers || []).map((w) => {
        const label = [w.verified_name || w.waba_name, w.display_phone_number, w.phone_number_id].filter(Boolean).join(" — ");
        return `<option value="${escapeHtml(w.phone_number_id)}">${escapeHtml(label)}</option>`;
      }).join("");
    if ((data.whatsapp_numbers || []).length === 1) waSel.value = data.whatsapp_numbers[0].phone_number_id;

    picker.classList.remove("hidden");
    showToast(`Found ${(data.pages || []).length} Page(s) and ${(data.whatsapp_numbers || []).length} WhatsApp number(s).`);
  } catch (err) {
    showToast(err.message || "Failed to load Meta OAuth assets.");
  }
}

const metaOAuthConnectBtn = document.getElementById("meta-oauth-connect-btn");
if (metaOAuthConnectBtn) {
  metaOAuthConnectBtn.addEventListener("click", async () => {
    try {
      const form = document.getElementById("meta-settings-form");
      if (form) {
        const appIdVal = (form.elements.namedItem("meta_app_id")?.value || "").trim();
        const secretVal = (form.elements.namedItem("meta_app_secret")?.value || "").trim();
        const partial = {};
        if (appIdVal) partial.meta_app_id = appIdVal;
        if (secretVal) partial.meta_app_secret = secretVal;
        if (Object.keys(partial).length > 0) {
          await api("/api/settings", { method: "PUT", body: JSON.stringify(partial) });
        }
      }
      const res = await api("/api/meta/oauth/start");
      const popup = window.open(res.auth_url, "meta_oauth_popup", "width=640,height=740,menubar=no,toolbar=no,status=no");
      if (!popup) window.location.href = res.auth_url;
    } catch (err) {
      showToast(err.message || "Could not start Meta OAuth.");
    }
  });
}

window.addEventListener("message", (event) => {
  if (event.origin !== window.location.origin || !event.data) return;
  if (event.data.type === "meta_oauth_complete" && event.data.session_id) {
    openMetaOAuthDiscovery(event.data.session_id);
  } else if (event.data.type === "meta_oauth_error") {
    showToast(`Meta OAuth failed: ${event.data.error || "Unknown error"}`);
  }
});

const metaOAuthCancelBtn = document.getElementById("meta-oauth-cancel-btn");
if (metaOAuthCancelBtn) {
  metaOAuthCancelBtn.addEventListener("click", () => {
    activeMetaOAuthSessionId = "";
    document.getElementById("meta-oauth-picker")?.classList.add("hidden");
  });
}

const metaOAuthApplyBtn = document.getElementById("meta-oauth-apply-btn");
if (metaOAuthApplyBtn) {
  metaOAuthApplyBtn.addEventListener("click", async () => {
    if (!activeMetaOAuthSessionId) {
      showToast("No active Meta OAuth session.");
      return;
    }
    const pageId = document.getElementById("meta-oauth-page-select")?.value || "";
    const waPhoneId = document.getElementById("meta-oauth-wa-select")?.value || "";
    const subscribe = document.getElementById("meta-oauth-subscribe-chk")?.checked !== false;
    try {
      const res = await api("/api/meta/oauth/connect", {
        method: "POST",
        body: JSON.stringify({
          session_id: activeMetaOAuthSessionId,
          page_id: pageId,
          whatsapp_phone_number_id: waPhoneId,
          subscribe_webhooks: subscribe,
        }),
      });
      activeMetaOAuthSessionId = "";
      document.getElementById("meta-oauth-picker")?.classList.add("hidden");
      await loadSettings();
      const parts = [];
      if (res.connected_page) parts.push(`Page: ${res.connected_page.name}`);
      if (res.connected_whatsapp) parts.push(`WhatsApp: ${res.connected_whatsapp.display_phone_number || res.connected_whatsapp.phone_number_id}`);
      showToast(`Connected! ${parts.join(" | ")}`);
    } catch (err) {
      showToast(err.message || "Failed to connect selected Meta assets.");
    }
  });
}

const _oauthUrlParams = new URLSearchParams(window.location.search);
if (_oauthUrlParams.get("meta_oauth_session")) {
  const _sid = _oauthUrlParams.get("meta_oauth_session");
  window.history.replaceState({}, document.title, window.location.pathname);
  setTimeout(() => openMetaOAuthDiscovery(_sid), 600);
}'''
    if anchor not in text:
        raise RuntimeError("Could not locate copy-webhook-btn handler in app/static/app.js")
    p.write_text(text.replace(anchor, addition, 1), encoding="utf-8")
    return True


def main() -> None:
    results = {
        "app/database.py": patch_database(),
        "app/main.py": patch_main(),
        "app/static/index.html": patch_index_html(),
        "app/static/app.js": patch_app_js(),
    }
    for path, changed in results.items():
        print(f"{path}: {'patched' if changed else 'already up to date'}")


if __name__ == "__main__":
    main()
