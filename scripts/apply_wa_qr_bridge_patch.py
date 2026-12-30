"""Idempotent patcher that wires Step 31 (WhatsApp QR-Code Bridge / Baileys) into OmniAI Hub.

Easy Zero-Config Mode:
- Auto-loads and auto-refreshes the live QR code every 4s in the Meta Channels tab
  and on the dedicated /whatsapp-qr page.
- Automatically switches whatsapp_provider to 'qr_bridge' the moment your phone scans
  the QR code or sends a message via the bridge (when Meta Cloud API is not configured).

Run after pulling on your VPS/Instabox:
    python3 scripts/apply_wa_qr_bridge_patch.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _patch_database() -> bool:
    path = ROOT / "app" / "database.py"
    text = path.read_text(encoding="utf-8")
    changed = False

    if '"whatsapp_qr_bridge_secret"' not in text:
        anchor = '    "whatsapp_access_token",\n'
        assert anchor in text, "Could not find SECRET_SETTING_KEYS anchor in app/database.py"
        text = text.replace(
            anchor,
            anchor + '    "whatsapp_qr_bridge_secret",\n',
            1,
        )
        changed = True

    if '"whatsapp_provider"' not in text:
        anchor = '    "whatsapp_access_token": "",\n'
        assert anchor in text, "Could not find DEFAULT_SETTINGS anchor in app/database.py"
        addition = (
            '    "whatsapp_provider": "cloud_api",\n'
            '    "whatsapp_qr_bridge_url": "http://127.0.0.1:3010",\n'
            '    "whatsapp_qr_bridge_secret": "",\n'
        )
        text = text.replace(anchor, anchor + addition, 1)
        changed = True

    if changed:
        path.write_text(text, encoding="utf-8")
    return changed


def _patch_meta_client() -> bool:
    path = ROOT / "app" / "meta_client.py"
    text = path.read_text(encoding="utf-8")
    if 'qr_bridge_url: str = ""' in text:
        return False

    sig_anchor = (
        "    max_retries: int = DEFAULT_MAX_RETRIES,\n"
        "    base_delay: float = DEFAULT_RETRY_BASE_DELAY,\n"
        ") -> list[str]:\n"
        '    """Send text message(s) via Meta WhatsApp Cloud API with transient retry resilience."""\n'
    )
    assert sig_anchor in text, "Could not find send_whatsapp_text signature in app/meta_client.py"

    sig_replacement = (
        "    max_retries: int = DEFAULT_MAX_RETRIES,\n"
        "    base_delay: float = DEFAULT_RETRY_BASE_DELAY,\n"
        '    provider: str = "cloud_api",\n'
        '    qr_bridge_url: str = "",\n'
        '    qr_bridge_secret: str = "",\n'
        ") -> list[str]:\n"
        '    """Send text message(s) via Meta WhatsApp Cloud API or local Baileys QR Bridge."""\n'
        '    if (provider or "").strip().lower() == "qr_bridge":\n'
        "        from app import whatsapp_qr_bridge\n\n"
        "        sent_ids: list[str] = []\n"
        "        for chunk in _chunk_text(text, 4000):\n"
        "            ok, detail = await whatsapp_qr_bridge.send_via_qr_bridge(\n"
        "                bridge_url=qr_bridge_url,\n"
        "                bridge_secret=qr_bridge_secret,\n"
        "                recipient_id=recipient_phone,\n"
        "                text=chunk,\n"
        "            )\n"
        "            if not ok:\n"
        '                raise RuntimeError(f"WhatsApp QR Bridge send failed: {detail}")\n'
        "            sent_ids.append(detail)\n"
        "        return sent_ids\n\n"
    )
    text = text.replace(sig_anchor, sig_replacement, 1)
    path.write_text(text, encoding="utf-8")
    return True


def _patch_processor() -> bool:
    path = ROOT / "app" / "processor.py"
    text = path.read_text(encoding="utf-8")
    if 'provider=settings.get("whatsapp_provider"' in text:
        return False

    old_call = (
        "                sent_ids = await meta_client.send_whatsapp_text(\n"
        '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
        '                    access_token=settings.get("whatsapp_access_token", ""),\n'
    )
    new_call = (
        "                sent_ids = await meta_client.send_whatsapp_text(\n"
        '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
        '                    access_token=settings.get("whatsapp_access_token", ""),\n'
        '                    provider=settings.get("whatsapp_provider", "cloud_api"),\n'
        '                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),\n'
        '                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),\n'
    )
    assert old_call in text, "Could not find send_whatsapp_text calls in app/processor.py"
    text = text.replace(old_call, new_call)

    old_chunk_call = (
        "                chunk_ids = await meta_client.send_whatsapp_text(\n"
        '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
        '                    access_token=settings.get("whatsapp_access_token", ""),\n'
    )
    new_chunk_call = (
        "                chunk_ids = await meta_client.send_whatsapp_text(\n"
        '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
        '                    access_token=settings.get("whatsapp_access_token", ""),\n'
        '                    provider=settings.get("whatsapp_provider", "cloud_api"),\n'
        '                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),\n'
        '                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),\n'
    )
    assert old_chunk_call in text, "Could not find chunk send_whatsapp_text call in app/processor.py"
    text = text.replace(old_chunk_call, new_chunk_call)

    path.write_text(text, encoding="utf-8")
    return True


def _patch_main() -> bool:
    path = ROOT / "app" / "main.py"
    text = path.read_text(encoding="utf-8")
    changed = False

    if "whatsapp_qr_bridge" not in text:
        imp_anchor = "from app import backup_manager, business_hours, handoff, kb_importer, lead_extractor, llm_client, meta_client, meta_oauth, telegram_client\n"
        assert imp_anchor in text, "Could not find app import anchor in app/main.py"
        text = text.replace(
            imp_anchor,
            "from app import backup_manager, business_hours, handoff, kb_importer, lead_extractor, llm_client, meta_client, meta_oauth, telegram_client, whatsapp_qr_bridge\n",
            1,
        )
        changed = True

    if "InboundMessage," not in text:
        proc_anchor = "from app.processor import dispatch_ai_reply, enqueue_inbound_message, extract_meta_messages\n"
        assert proc_anchor in text, "Could not find processor import anchor in app/main.py"
        text = text.replace(
            proc_anchor,
            "from app.processor import InboundMessage, dispatch_ai_reply, enqueue_inbound_message, extract_meta_messages\n",
            1,
        )
        changed = True

    if 'provider=settings.get("whatsapp_provider"' not in text:
        old_send = (
            "                sent_ids = await meta_client.send_whatsapp_text(\n"
            '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
            '                    access_token=settings.get("whatsapp_access_token", ""),\n'
        )
        new_send = (
            "                sent_ids = await meta_client.send_whatsapp_text(\n"
            '                    phone_number_id=settings.get("whatsapp_phone_number_id", ""),\n'
            '                    access_token=settings.get("whatsapp_access_token", ""),\n'
            '                    provider=settings.get("whatsapp_provider", "cloud_api"),\n'
            '                    qr_bridge_url=settings.get("whatsapp_qr_bridge_url", ""),\n'
            '                    qr_bridge_secret=settings.get("whatsapp_qr_bridge_secret", ""),\n'
        )
        assert old_send in text, "Could not find send_whatsapp_text call in app/main.py"
        text = text.replace(old_send, new_send)
        changed = True

    qr_routes_block = '''    # WA_QR_ROUTES_START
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

'''

    if "# WA_QR_ROUTES_START" in text:
        new_text = re.sub(
            r"    # WA_QR_ROUTES_START.*?    # WA_QR_ROUTES_END\n\n?",
            qr_routes_block,
            text,
            flags=re.DOTALL,
        )
        if new_text != text:
            text = new_text
            changed = True
    elif '"/api/whatsapp-qr/webhook"' in text:
        new_text = re.sub(
            r'    @app\.get\("/api/whatsapp-qr/status"\).*?    @app\.post\("/api/test-llm"\)\n',
            qr_routes_block + '    @app.post("/api/test-llm")\n',
            text,
            flags=re.DOTALL,
        )
        if new_text != text:
            text = new_text
            changed = True
    else:
        route_anchor = '    @app.post("/api/test-llm")\n'
        assert route_anchor in text, "Could not find /api/test-llm anchor in app/main.py"
        text = text.replace(route_anchor, qr_routes_block + route_anchor, 1)
        changed = True

    if changed:
        path.write_text(text, encoding="utf-8")
    return changed


def _patch_index_html() -> bool:
    path = ROOT / "app" / "static" / "index.html"
    text = path.read_text(encoding="utf-8")

    qr_section = '''          <!-- WA_QR_WEB_UI_START -->
          <h4 class="section-sub">WhatsApp Connection Mode (Phone QR Bridge vs Cloud API)</h4>
          <div class="grid-2">
            <label class="field">
              <span>Active WhatsApp Engine</span>
              <select name="whatsapp_provider" id="whatsapp-provider-select">
                <option value="cloud_api">Official Meta Cloud API</option>
                <option value="qr_bridge">WhatsApp QR Bridge (Keep Mobile App + Calls + AI)</option>
              </select>
            </label>
            <label class="field">
              <span>Local QR Bridge URL</span>
              <input type="text" name="whatsapp_qr_bridge_url" placeholder="http://127.0.0.1:3010" />
            </label>
          </div>
          <label class="field">
            <span>QR Bridge Shared Secret (X-Bridge-Secret)</span>
            <input type="password" name="whatsapp_qr_bridge_secret" placeholder="Optional shared secret (Encrypted in SQLite)" />
          </label>
          <div id="wa-qr-box" class="oauth-card" style="margin: 12px 0; padding: 16px; border: 1px solid var(--border); border-radius: 12px;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <div>
                <strong>WhatsApp Phone Link (Live QR Code)</strong>
                <span id="wa-qr-badge" style="margin-left:8px; padding:2px 8px; border-radius:999px; font-size:0.75rem; background:rgba(37,211,102,0.15); color:#25d366;">Auto-Live</span>
                <div id="wa-qr-status-text" style="font-size:0.85rem; opacity:0.85; margin-top:4px;">Loading live WhatsApp QR status...</div>
              </div>
              <div style="display:flex; gap:8px; flex-wrap:wrap;">
                <button type="button" id="wa-qr-refresh-btn" class="btn btn-primary btn-sm">Refresh QR</button>
                <a href="/whatsapp-qr" target="_blank" rel="noopener" class="btn btn-secondary btn-sm">Fullscreen QR</a>
                <button type="button" id="wa-qr-logout-btn" class="btn btn-secondary btn-sm">Disconnect Phone</button>
              </div>
            </div>
            <div id="wa-qr-image-wrap" class="hidden" style="margin-top:14px; text-align:center;">
              <img id="wa-qr-image" alt="WhatsApp QR Code" style="width:260px; height:260px; max-width:100%; border-radius:10px; background:#fff; padding:10px; box-shadow:0 4px 16px rgba(0,0,0,0.2);" />
              <div style="font-size:0.82rem; margin-top:8px; opacity:0.85;">Open WhatsApp on your phone &rarr; <strong>Linked Devices</strong> &rarr; <strong>Link a Device</strong> &rarr; Scan QR (auto-refreshes every 4s)</div>
            </div>
          </div>
          <!-- WA_QR_WEB_UI_END -->

'''

    if "<!-- WA_QR_WEB_UI_START -->" in text:
        new_text = re.sub(
            r"          <!-- WA_QR_WEB_UI_START -->.*?<!-- WA_QR_WEB_UI_END -->\n\n?",
            qr_section,
            text,
            flags=re.DOTALL,
        )
        if new_text == text:
            return False
        path.write_text(new_text, encoding="utf-8")
        return True

    if 'name="whatsapp_provider"' in text:
        new_text = re.sub(
            r'          <h4 class="section-sub">WhatsApp Connection Mode.*?          <h4 class="section-sub">WhatsApp Business Cloud API</h4>\n',
            qr_section + '          <h4 class="section-sub">WhatsApp Business Cloud API</h4>\n',
            text,
            flags=re.DOTALL,
        )
        if new_text == text:
            return False
        path.write_text(new_text, encoding="utf-8")
        return True

    anchor = '          <h4 class="section-sub">WhatsApp Business Cloud API</h4>\n'
    assert anchor in text, "Could not find WhatsApp section anchor in app/static/index.html"
    text = text.replace(anchor, qr_section + anchor, 1)
    path.write_text(text, encoding="utf-8")
    return True


def _patch_app_js() -> bool:
    path = ROOT / "app" / "static" / "app.js"
    text = path.read_text(encoding="utf-8")

    js_block = '''// WA_QR_WEB_UI_JS_START
let _waQrPollTimer = null;

async function refreshWhatsAppQRStatus(silent = false) {
  const statusEl = document.getElementById("wa-qr-status-text");
  const badgeEl = document.getElementById("wa-qr-badge");
  const wrapEl = document.getElementById("wa-qr-image-wrap");
  const imgEl = document.getElementById("wa-qr-image");
  const providerSel = document.getElementById("whatsapp-provider-select");
  if (!statusEl) return;
  if (!silent) {
    statusEl.textContent = "Checking local WhatsApp QR bridge...";
  }
  try {
    const res = await api("/api/whatsapp-qr/status");
    if (providerSel && res.provider) {
      providerSel.value = res.provider;
    }
    if (!res.reachable) {
      if (badgeEl) badgeEl.textContent = "Offline";
      statusEl.textContent = `Bridge offline: ${res.error || "Run bash scripts/setup_wa_qr.sh"}`;
      wrapEl?.classList.add("hidden");
      return;
    }
    if (res.connected) {
      if (badgeEl) badgeEl.textContent = "Connected";
      statusEl.textContent = `Connected to phone: ${res.phone || "Linked"} (AI + Calls active)`;
      wrapEl?.classList.add("hidden");
      stopWhatsAppQRPolling();
    } else if (res.qr_data_url) {
      if (badgeEl) badgeEl.textContent = "Scan QR";
      statusEl.textContent = "Scan this QR code from WhatsApp -> Linked Devices";
      if (imgEl && imgEl.src !== res.qr_data_url) imgEl.src = res.qr_data_url;
      wrapEl?.classList.remove("hidden");
    } else {
      if (badgeEl) badgeEl.textContent = res.status || "Starting";
      statusEl.textContent = `Bridge status: ${res.status || "initializing"} (auto-refreshing...)`;
      wrapEl?.classList.add("hidden");
    }
  } catch (err) {
    if (badgeEl) badgeEl.textContent = "Error";
    statusEl.textContent = err.message || "Could not fetch QR bridge status.";
    wrapEl?.classList.add("hidden");
  }
}

function startWhatsAppQRPolling() {
  refreshWhatsAppQRStatus(false);
  if (_waQrPollTimer) return;
  _waQrPollTimer = setInterval(() => {
    const channelsTab = document.getElementById("tab-channels");
    if (channelsTab && channelsTab.classList.contains("active")) {
      refreshWhatsAppQRStatus(true);
    } else {
      stopWhatsAppQRPolling();
    }
  }, 4000);
}

function stopWhatsAppQRPolling() {
  if (_waQrPollTimer) {
    clearInterval(_waQrPollTimer);
    _waQrPollTimer = null;
  }
}

const waQrRefreshBtn = document.getElementById("wa-qr-refresh-btn");
if (waQrRefreshBtn) {
  waQrRefreshBtn.addEventListener("click", () => startWhatsAppQRPolling());
}

const waQrLogoutBtn = document.getElementById("wa-qr-logout-btn");
if (waQrLogoutBtn) {
  waQrLogoutBtn.addEventListener("click", async () => {
    try {
      await api("/api/whatsapp-qr/logout", { method: "POST" });
      showToast("WhatsApp phone disconnected. Generating new QR code...");
      setTimeout(() => startWhatsAppQRPolling(), 1500);
    } catch (err) {
      showToast(err.message || "Failed to disconnect WhatsApp bridge.");
    }
  });
}

const waProviderSelect = document.getElementById("whatsapp-provider-select");
if (waProviderSelect) {
  waProviderSelect.addEventListener("change", async () => {
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ whatsapp_provider: waProviderSelect.value }),
      });
      showToast(`WhatsApp engine switched to ${waProviderSelect.value === "qr_bridge" ? "QR Bridge" : "Cloud API"}.`);
    } catch (_) {}
    if (waProviderSelect.value === "qr_bridge") {
      startWhatsAppQRPolling();
    }
  });
}

// Auto-load & live-poll QR code whenever the Channels tab is opened
document.addEventListener("click", (ev) => {
  const tabBtn = ev.target?.closest?.('[data-tab="channels"]');
  if (tabBtn) {
    setTimeout(() => startWhatsAppQRPolling(), 250);
  }
});
// WA_QR_WEB_UI_JS_END

'''

    if "// WA_QR_WEB_UI_JS_START" in text:
        new_text = re.sub(
            r"// WA_QR_WEB_UI_JS_START.*?// WA_QR_WEB_UI_JS_END\n\n?",
            js_block,
            text,
            flags=re.DOTALL,
        )
        if new_text == text:
            return False
        path.write_text(new_text, encoding="utf-8")
        return True

    if "wa-qr-refresh-btn" in text:
        new_text = re.sub(
            r"// WhatsApp QR Bridge \(Baileys\) live status & QR code loader.*?document\.getElementById\(\"rotate-verify-btn\"\)\.addEventListener",
            js_block + 'document.getElementById("rotate-verify-btn").addEventListener',
            text,
            flags=re.DOTALL,
        )
        if new_text == text:
            return False
        path.write_text(new_text, encoding="utf-8")
        return True

    anchor = 'document.getElementById("rotate-verify-btn").addEventListener("click", async () => {'
    assert anchor in text, "Could not find rotate-verify-btn anchor in app/static/app.js"
    text = text.replace(anchor, js_block + anchor, 1)
    path.write_text(text, encoding="utf-8")
    return True


def main() -> None:
    results = {
        "app/database.py": _patch_database(),
        "app/meta_client.py": _patch_meta_client(),
        "app/processor.py": _patch_processor(),
        "app/main.py": _patch_main(),
        "app/static/index.html": _patch_index_html(),
        "app/static/app.js": _patch_app_js(),
    }
    for name, modified in results.items():
        state = "PATCHED" if modified else "ALREADY_OK"
        print(f"[{state}] {name}")


if __name__ == "__main__":
    main()
