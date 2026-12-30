"""Idempotent patcher that wires Step 31 (WhatsApp QR-Code Bridge / Baileys) into OmniAI Hub.

Run once after pulling v1.31.0 on your Ubuntu VPS:
    python3 scripts/apply_wa_qr_bridge_patch.py
"""

from __future__ import annotations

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
    if "qr_bridge_url: str = \"\"" in text:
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

    if '"/api/whatsapp-qr/webhook"' not in text:
        route_anchor = '    @app.post("/api/test-llm")\n'
        assert route_anchor in text, "Could not find /api/test-llm anchor in app/main.py"
        qr_routes = '''    @app.get("/api/whatsapp-qr/status")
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
        status["provider"] = settings.get("whatsapp_provider", "cloud_api")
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

'''
        text = text.replace(route_anchor, qr_routes + route_anchor, 1)
        changed = True

    if changed:
        path.write_text(text, encoding="utf-8")
    return changed


def _patch_index_html() -> bool:
    path = ROOT / "app" / "static" / "index.html"
    text = path.read_text(encoding="utf-8")
    if 'name="whatsapp_provider"' in text:
        return False

    anchor = '          <h4 class="section-sub">WhatsApp Business Cloud API</h4>\n'
    assert anchor in text, "Could not find WhatsApp section anchor in app/static/index.html"

    qr_section = '''          <h4 class="section-sub">WhatsApp Connection Mode (Phone QR Bridge vs Cloud API)</h4>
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
          <div id="wa-qr-box" class="oauth-card" style="margin: 12px 0; padding: 14px; border: 1px solid var(--border); border-radius: 10px;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <div>
                <strong>WhatsApp Phone Link (QR Scanner)</strong>
                <div id="wa-qr-status-text" style="font-size:0.85rem; opacity:0.8;">Click Refresh QR to check local Baileys bridge status.</div>
              </div>
              <div style="display:flex; gap:8px;">
                <button type="button" id="wa-qr-refresh-btn" class="btn btn-primary btn-sm">Refresh QR / Status</button>
                <button type="button" id="wa-qr-logout-btn" class="btn btn-secondary btn-sm">Disconnect Phone</button>
              </div>
            </div>
            <div id="wa-qr-image-wrap" class="hidden" style="margin-top:12px; text-align:center;">
              <img id="wa-qr-image" alt="WhatsApp QR Code" style="max-width:240px; border-radius:8px; background:#fff; padding:8px;" />
              <div style="font-size:0.8rem; margin-top:6px; opacity:0.8;">Open WhatsApp on your phone &rarr; Linked Devices &rarr; Link a Device &rarr; Scan QR</div>
            </div>
          </div>

'''
    text = text.replace(anchor, qr_section + anchor, 1)
    path.write_text(text, encoding="utf-8")
    return True


def _patch_app_js() -> bool:
    path = ROOT / "app" / "static" / "app.js"
    text = path.read_text(encoding="utf-8")
    if "wa-qr-refresh-btn" in text:
        return False

    anchor = 'document.getElementById("rotate-verify-btn").addEventListener("click", async () => {'
    assert anchor in text, "Could not find rotate-verify-btn anchor in app/static/app.js"

    js_block = '''// WhatsApp QR Bridge (Baileys) live status & QR code loader
async function refreshWhatsAppQRStatus() {
  const statusEl = document.getElementById("wa-qr-status-text");
  const wrapEl = document.getElementById("wa-qr-image-wrap");
  const imgEl = document.getElementById("wa-qr-image");
  if (!statusEl) return;
  statusEl.textContent = "Checking local WhatsApp QR bridge...";
  try {
    const res = await api("/api/whatsapp-qr/status");
    if (!res.reachable) {
      statusEl.textContent = `Bridge offline: ${res.error || "Start omni-wa-qr-bridge.service on VPS"}`;
      wrapEl?.classList.add("hidden");
      return;
    }
    if (res.connected) {
      statusEl.textContent = `Connected to phone: ${res.phone || "Linked"} (AI + Calls active)`;
      wrapEl?.classList.add("hidden");
    } else if (res.qr_data_url) {
      statusEl.textContent = "Scan this QR code from WhatsApp -> Linked Devices";
      if (imgEl) imgEl.src = res.qr_data_url;
      wrapEl?.classList.remove("hidden");
    } else {
      statusEl.textContent = `Bridge status: ${res.status || "initializing"} (click Refresh in 3s)`;
      wrapEl?.classList.add("hidden");
    }
  } catch (err) {
    statusEl.textContent = err.message || "Could not fetch QR bridge status.";
    wrapEl?.classList.add("hidden");
  }
}

const waQrRefreshBtn = document.getElementById("wa-qr-refresh-btn");
if (waQrRefreshBtn) {
  waQrRefreshBtn.addEventListener("click", refreshWhatsAppQRStatus);
}

const waQrLogoutBtn = document.getElementById("wa-qr-logout-btn");
if (waQrLogoutBtn) {
  waQrLogoutBtn.addEventListener("click", async () => {
    try {
      await api("/api/whatsapp-qr/logout", { method: "POST" });
      showToast("WhatsApp phone disconnected. Click Refresh QR to link again.");
      await refreshWhatsAppQRStatus();
    } catch (err) {
      showToast(err.message || "Failed to disconnect WhatsApp bridge.");
    }
  });
}

'''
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
