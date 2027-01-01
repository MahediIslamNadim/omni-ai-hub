/* OmniAI Hub — Frontend Controller */
const BASE_TITLE = document.title;
const state = {
  needsSetup: false,
  username: "",
  role: "admin",
  settings: {},
  users: [],
  backups: [],
  selectedContactId: null,
  selectedContact: null,
  kbItems: [],
  cannedReplies: [],
  leads: [],
  commentRules: [],
  modelChatHistory: [],
  modelChatTargets: [],
  unreadContacts: new Set(),
  unreadInboxCount: 0,
  unreadLeadsCount: 0,
  soundEnabled: localStorage.getItem("omni_sound_enabled") !== "false",
  ws: null,
  wsConnected: false,
  wsReconnectDelay: 1000,
  wsReconnectTimer: null,
  wsPingTimer: null,
  fallbackTimer: null,
};

const TAB_META = {
  overview: ["Overview", "WhatsApp Business and Facebook Messenger inbox, replies, and activity"],
  inbox: ["Unified Inbox", "Monitor live conversations, pause AI, and reply manually"],
  leads: ["Orders & Leads", "Auto-captured customer orders, phone numbers, addresses, and CSV export"],
  comments: ["Facebook Comment-to-DM", "Auto-reply to Facebook post comments and send private Messenger DMs by keyword"],
  "ai-studio": ["Automation & Models", "Configure model endpoints, routing, office hours, and test replies"],
  "model-chat": ["Model Test Chat", "Chat directly with your configured models to verify connectivity, routing, and replies"],
  kb: ["Knowledge Base", "Manage verified business facts, pricing, and policies for AI"],
  channels: ["Meta Channels", "Configure WhatsApp Cloud API, Facebook Page, and Webhook security"],
  "team-backups": ["Team & Backups", "Manage staff RBAC accounts (Admin vs Agent) and SQLite database backups"],
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* --- Auth --- */
async function checkAuth() {
  const st = await api("/api/auth/status");
  state.needsSetup = st.needs_setup;
  const overlay = document.getElementById("auth-overlay");
  const shell = document.getElementById("app-shell");

  if (!st.authenticated) {
    overlay.classList.remove("hidden");
    shell.classList.add("hidden");
    document.getElementById("auth-subtitle").textContent = st.needs_setup
      ? "First-run setup: create your production admin account"
      : "Sign in to your messaging workspace";
    document.getElementById("auth-submit-btn").textContent = st.needs_setup ? "Create Admin Account" : "Sign In";
    return;
  }

  overlay.classList.add("hidden");
  shell.classList.remove("hidden");
  state.username = st.username || "admin";
  state.role = st.role || "admin";
  document.getElementById("logged-in-user").textContent = state.username;
  applyRolePermissions();
  document.getElementById("webhook-url-display").textContent = `${window.location.origin}/webhook`;
  const soundToggle = document.getElementById("sound-toggle");
  if (soundToggle) soundToggle.checked = state.soundEnabled;
  await loadAllData();
  connectRealtime();
  if (!state.fallbackTimer) {
    state.fallbackTimer = setInterval(() => {
      if (!state.wsConnected) {
        loadStatsAndLogs().catch(() => {});
        if (document.getElementById("tab-inbox").classList.contains("active")) {
          loadContacts().catch(() => {});
          if (state.selectedContactId) loadThread(state.selectedContactId).catch(() => {});
        }
      }
    }, 60000);
  }
}

document.getElementById("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("auth-error");
  errEl.classList.add("hidden");
  const username = document.getElementById("auth-username").value.trim();
  const password = document.getElementById("auth-password").value;
  try {
    await api(state.needsSetup ? "/api/auth/setup" : "/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    await checkAuth();

  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  disconnectRealtime();
  clearInterval(state.fallbackTimer);
  state.fallbackTimer = null;
  await api("/api/auth/logout", { method: "POST" });
  await checkAuth();
});

/* --- Navigation --- */
document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    document.getElementById("page-title").textContent = TAB_META[tab][0];
    document.getElementById("page-desc").textContent = TAB_META[tab][1];
    if (tab === "inbox") {
      state.unreadInboxCount = 0;
      updateNotificationBadges();
      loadContacts().catch(() => {});
      loadCannedReplies().catch(() => {});
    }
    if (tab === "leads") {
      state.unreadLeadsCount = 0;
      updateNotificationBadges();
      loadLeads().catch(() => {});
    }
    if (tab === "comments" && state.role === "admin") loadCommentRules().catch(() => {});
    if (tab === "model-chat" && state.role === "admin") loadModelChatTargets().catch(() => {});
    if (tab === "kb") loadKB().catch(() => {});
    if (tab === "team-backups" && state.role === "admin") {
      loadUsers().catch(() => {});
      loadBackups().catch(() => {});
      loadSecurityStatus().catch(() => {});
      loadMaintenanceStatus().catch(() => {});
    }
  });
});

document.getElementById("refresh-btn").addEventListener("click", () => loadAllData());

/* --- Loaders --- */
function applyRolePermissions() {
  const isAdmin = state.role === "admin";
  const badge = document.getElementById("logged-in-role");
  if (badge) {
    badge.textContent = isAdmin ? "Admin" : "Agent";
    badge.className = `role-badge ${isAdmin ? "role-admin" : "role-agent"}`;
  }
  document.querySelectorAll('[data-admin-only="true"]').forEach((el) => {
    el.classList.toggle("hidden", !isAdmin);
  });
}

async function loadAllData() {
  const tasks = [loadStatsAndLogs(), loadAnalytics(), loadKB(), loadContacts(), loadLeads(), loadCannedReplies()];
  if (state.role === "admin") {
    tasks.push(loadSettings(), loadLlmPresets(), loadCommentRules(), loadUsers(), loadBackups(), loadSecurityStatus(), loadMaintenanceStatus(), loadModelChatTargets());
  }
  await Promise.all(tasks);
}

async function loadSettings() {
  const s = await api("/api/settings");
  state.settings = s;
  document.getElementById("sidebar-biz-name").textContent = s.business_name || "OmniAI Hub";
  document.getElementById("master-ai-toggle").checked = s.ai_master_enabled === "true";
  document.getElementById("toggle-wa").checked = s.whatsapp_enabled === "true";
  document.getElementById("toggle-fb").checked = s.messenger_enabled === "true";
  document.getElementById("toggle-comment-auto").checked = s.comment_automation_enabled !== "false";

  for (const formId of ["ai-settings-form", "meta-settings-form"]) {
    const form = document.getElementById(formId);
    for (const [k, v] of Object.entries(s)) {
      const input = form.elements.namedItem(k);
      if (!input) continue;
      if (input.type === "password") {
        if (!input.dataset.defaultPlaceholder) {
          input.dataset.defaultPlaceholder = input.placeholder || "Paste key / token";
        }
        const hasSecret = v === "••••••••" || Boolean(v);
        input.dataset.hasSecret = hasSecret ? "true" : "false";
        input.value = "";
        input.placeholder = hasSecret
          ? "Saved (••••••••) — leave blank to keep or paste new key"
          : input.dataset.defaultPlaceholder;
      } else {
        input.value = v ?? "";
      }
    }
  }
  syncBusinessDaysToUI(s.business_hours_days || "sat,sun,mon,tue,wed,thu");
}

function syncBusinessDaysToUI(daysCsv) {
  const active = new Set(String(daysCsv || "").split(",").map((d) => d.trim().toLowerCase()).filter(Boolean));
  document.querySelectorAll("#business-days-grid input[type='checkbox']").forEach((cb) => {
    cb.checked = active.has(cb.value);
  });
}

function collectBusinessDaysFromUI() {
  const checked = [];
  document.querySelectorAll("#business-days-grid input[type='checkbox']").forEach((cb) => {
    if (cb.checked) checked.push(cb.value);
  });
  return checked.join(",");
}

async function loadStatsAndLogs() {
  const [st, logs] = await Promise.all([
    api("/api/stats"),
    state.role === "admin" ? api("/api/logs?limit=30") : Promise.resolve([]),
  ]);
  document.getElementById("kpi-inbound").textContent = st.today_inbound;
  document.getElementById("kpi-ai-replies").textContent = st.today_ai_replies;
  document.getElementById("kpi-leads-new").textContent = st.leads_new ?? 0;
  document.getElementById("kpi-paused").textContent = st.paused_contacts;
  document.getElementById("kpi-latency").textContent = `${st.avg_latency_ms} ms`;

  const pct = Math.min(100, Math.round((st.wa_month_sent / Math.max(1, st.wa_monthly_quota)) * 100));
  document.getElementById("wa-quota-text").textContent = `${st.wa_month_sent} / ${st.wa_monthly_quota}`;
  const bar = document.getElementById("wa-quota-bar");
  bar.style.width = `${pct}%`;
  bar.style.background = pct >= 90 ? "var(--danger)" : pct >= 70 ? "var(--amber)" : "var(--ink)";

  document.getElementById("fb-month-count").textContent = st.fb_month_sent;
  document.getElementById("failed-month-count").textContent = st.failed_month;
  document.getElementById("kb-active-count").textContent = st.kb_active;
  const schedBanner = document.getElementById("schedule-status-banner");
  if (schedBanner && st.schedule_status) {
    const sc = st.schedule_status;
    const stateBadge = sc.is_open ? "OPEN" : "CLOSED";
    schedBanner.textContent = `Current Status: ${stateBadge} (${sc.local_time} ${sc.timezone}) — ${sc.reason}`;
  }

  const logsEl = document.getElementById("logs-list");
  if (!logs.length) {
    logsEl.innerHTML = `<div class="empty-state">No webhook events recorded yet.</div>`;
    return;
  }
  logsEl.innerHTML = logs
    .map(
      (l) => `
      <div class="log-item">
        <div class="log-top">
          <span><span class="badge ${l.status_code < 400 ? "badge-ok" : "badge-err"}">${esc(l.platform)} &middot; ${esc(l.event_type)}</span></span>
          <span class="muted small">${esc(l.created_at)}</span>
        </div>
        <div>${esc(l.summary)}</div>
      </div>`
    )
    .join("");
}

/* --- Quick Toggles --- */
async function updateQuickToggle(key, checked, label) {
  await api("/api/settings", { method: "PUT", body: JSON.stringify({ [key]: checked ? "true" : "false" }) });
  showToast(`${label} ${checked ? "enabled" : "paused"}`);
}
document.getElementById("master-ai-toggle").addEventListener("change", (e) => updateQuickToggle("ai_master_enabled", e.target.checked, "Master AI"));
document.getElementById("toggle-wa").addEventListener("change", (e) => updateQuickToggle("whatsapp_enabled", e.target.checked, "WhatsApp AI"));
document.getElementById("toggle-fb").addEventListener("change", (e) => updateQuickToggle("messenger_enabled", e.target.checked, "Messenger AI"));
document.getElementById("toggle-comment-auto").addEventListener("change", (e) => updateQuickToggle("comment_automation_enabled", e.target.checked, "Comment-to-DM"));

/* --- Save AI & Meta Settings --- */
function collectForm(form) {
  const out = {};
  new FormData(form).forEach((v, k) => {
    const el = form.elements.namedItem(k);
    if (el && el.type === "password" && String(v).trim() === "" && el.dataset.hasSecret === "true") {
      return;
    }
    out[k] = v;
  });
  return out;
}

document.getElementById("ai-settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const daysHidden = document.getElementById("business-hours-days-input");
    if (daysHidden) daysHidden.value = collectBusinessDaysFromUI();
    await api("/api/settings", { method: "PUT", body: JSON.stringify(collectForm(e.target)) });
    await Promise.all([loadSettings(), loadStatsAndLogs(), loadModelChatTargets()]);
    showToast("AI, Prompt & Schedule settings saved.");
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("meta-settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify(collectForm(e.target)) });
    await loadSettings();
    showToast("Meta credentials encrypted and saved.");
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("copy-webhook-btn").addEventListener("click", async () => {
  const url = document.getElementById("webhook-url-display").textContent;
  await navigator.clipboard.writeText(url);
  showToast("Webhook URL copied!");
});

// --- Meta One-Click OAuth Connect (Facebook Page + WhatsApp) ---
let activeMetaOAuthSessionId = "";

function initMetaOAuthRedirectDisplay() {
  const el = document.getElementById("oauth-redirect-url-display");
  if (el) {
    el.textContent = `${window.location.origin}/api/meta/oauth/callback`;
  }
}
initMetaOAuthRedirectDisplay();

// --- Meta Compliance URLs & Live Messenger Diagnostics ---
function initMetaComplianceUrls() {
  const privacyEl = document.getElementById("privacy-url-display");
  if (privacyEl) {
    privacyEl.textContent = `${window.location.origin}/privacy`;
  }
  const deletionEl = document.getElementById("data-deletion-url-display");
  if (deletionEl) {
    deletionEl.textContent = `${window.location.origin}/data-deletion`;
  }
}
initMetaComplianceUrls();

const copyPrivacyUrlBtn = document.getElementById("copy-privacy-url-btn");
if (copyPrivacyUrlBtn) {
  copyPrivacyUrlBtn.addEventListener("click", async () => {
    const url = document.getElementById("privacy-url-display")?.textContent || "";
    if (url) {
      await navigator.clipboard.writeText(url);
      showToast("Privacy Policy URL copied!");
    }
  });
}

const copyDataDeletionUrlBtn = document.getElementById("copy-data-deletion-url-btn");
if (copyDataDeletionUrlBtn) {
  copyDataDeletionUrlBtn.addEventListener("click", async () => {
    const url = document.getElementById("data-deletion-url-display")?.textContent || "";
    if (url) {
      await navigator.clipboard.writeText(url);
      showToast("Data Deletion URL copied!");
    }
  });
}

const metaRunDiagBtn = document.getElementById("meta-run-diag-btn");
if (metaRunDiagBtn) {
  metaRunDiagBtn.addEventListener("click", async () => {
    const out = document.getElementById("meta-diag-output");
    if (!out) return;
    metaRunDiagBtn.disabled = true;
    out.classList.remove("hidden");
    out.textContent = "Running live Meta diagnostics...";
    try {
      const data = await api("/api/meta/diagnostics?check_live=true");
      const badgeColor = (s) => (s === "ok" ? "#10b981" : s === "warn" ? "#f59e0b" : "#ef4444");
      const rows = (data.checks || [])
        .map(
          (c) =>
            `<div style="margin:4px 0;"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${badgeColor(c.status)};margin-right:6px;"></span><strong>${escapeHtml(c.label)}:</strong> ${escapeHtml(c.detail)}</div>`
        )
        .join("");
      out.innerHTML = `<div style="margin-bottom:4px;"><strong>Overall Status:</strong> ${escapeHtml(String(data.overall_status || "").toUpperCase())}</div>${rows}`;
    } catch (err) {
      out.textContent = `Diagnostics failed: ${err.message || err}`;
    } finally {
      metaRunDiagBtn.disabled = false;
    }
  });
}

const metaSubscribePageBtn = document.getElementById("meta-subscribe-page-btn");
if (metaSubscribePageBtn) {
  metaSubscribePageBtn.addEventListener("click", async () => {
    metaSubscribePageBtn.disabled = true;
    try {
      const res = await api("/api/meta/messenger/subscribe", {
        method: "POST",
        body: JSON.stringify({ include_feed: false }),
      });
      if (res.ok) {
        showToast("Facebook Page subscribed to Messenger webhooks!");
      } else {
        showToast(`Subscription failed: ${res.detail || "unknown error"}`, "error");
      }
      if (metaRunDiagBtn) metaRunDiagBtn.click();
    } catch (err) {
      showToast(`Subscription error: ${err.message || err}`, "error");
    } finally {
      metaSubscribePageBtn.disabled = false;
    }
  });
}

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
    if ((data.pages || []).length === 1) {
      pageSel.value = data.pages[0].id;
    }

    waSel.innerHTML = `<option value="">-- Skip WhatsApp Number --</option>` +
      (data.whatsapp_numbers || []).map((w) => {
        const label = [w.verified_name || w.waba_name, w.display_phone_number, w.phone_number_id].filter(Boolean).join(" — ");
        return `<option value="${escapeHtml(w.phone_number_id)}">${escapeHtml(label)}</option>`;
      }).join("");
    if ((data.whatsapp_numbers || []).length === 1) {
      waSel.value = data.whatsapp_numbers[0].phone_number_id;
    }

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
      const popup = window.open(
        res.auth_url,
        "meta_oauth_popup",
        "width=640,height=740,menubar=no,toolbar=no,status=no"
      );
      if (!popup) {
        window.location.href = res.auth_url;
      }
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

// Resume OAuth discovery if redirected back in the same tab
const _oauthUrlParams = new URLSearchParams(window.location.search);
if (_oauthUrlParams.get("meta_oauth_session")) {
  const _sid = _oauthUrlParams.get("meta_oauth_session");
  window.history.replaceState({}, document.title, window.location.pathname);
  setTimeout(() => openMetaOAuthDiscovery(_sid), 600);
}

// WA_QR_WEB_UI_JS_START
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

document.getElementById("rotate-verify-btn").addEventListener("click", async () => {
  const res = await api("/api/settings/rotate-verify-token", { method: "POST" });
  document.getElementById("meta-verify-token").value = res.meta_verify_token;
  showToast("Verify Token rotated. Update it in Meta Developer Portal.");
});

document.getElementById("test-telegram-btn").addEventListener("click", async () => {
  const btn = document.getElementById("test-telegram-btn");
  btn.disabled = true;
  btn.textContent = "Sending...";
  try {
    const res = await api("/api/test-telegram", { method: "POST" });
    showToast(res.detail || "Test alert sent to Telegram!");
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Send Test Telegram Alert";
  }
});

/* --- Live AI Pipeline Simulator (v1.13.0) --- */
async function runAISimulation(runLlm) {
  const fullBtn = document.getElementById("test-llm-btn");
  const dryBtn = document.getElementById("simulate-dry-btn");
  const msg = document.getElementById("test-llm-input").value.trim();
  const box = document.getElementById("test-llm-result");
  const diagEl = document.getElementById("sim-diagnostics");
  if (!msg) return;
  fullBtn.disabled = true;
  if (dryBtn) dryBtn.disabled = true;
  fullBtn.textContent = runLlm ? "Simulating..." : "Run Full Simulation";
  const firstSmsEl = document.getElementById("simulate-first-sms-checkbox");
  const isFirstMessage = Boolean(firstSmsEl && firstSmsEl.checked);
  try {
    const res = await api("/api/ai/simulate", {
      method: "POST",
      body: JSON.stringify({ message: msg, run_llm: runLlm, is_first_message: isFirstMessage }),
    });
    box.classList.remove("hidden");
    const pills = [];
    const bh = res.business_hours || {};
    pills.push(
      bh.is_open !== false
        ? `<span class="sim-badge sim-badge-ok">Hours: Open (${esc(bh.action || "run_ai")})</span>`
        : `<span class="sim-badge sim-badge-warn">Hours: Closed (${esc(bh.action || "away")})</span>`
    );
    const wm = res.welcome_message || {};
    if (wm.triggered) {
      pills.push(`<span class="sim-badge sim-badge-ok">Welcome SMS: Instant (0 tok)</span>`);
    }
    const pr = res.price_call_redirect || {};
    if (pr.triggered) {
      pills.push(`<span class="sim-badge sim-badge-ok">Price Redirect: Direct Call (0 tok)</span>`);
    } else if (pr.mode === "llm_guardrail") {
      pills.push(`<span class="sim-badge sim-badge-warn">Price Redirect: LLM Call Rule</span>`);
    }
    if (res.reply_language && res.reply_language !== "auto") {
      const langLabel = res.reply_language === "bn" ? "Bengali" : "English";
      pills.push(`<span class="sim-badge sim-badge-ok">Lang Lock: ${esc(langLabel)}</span>`);
    }
    const ho = res.handoff || {};
    pills.push(
      ho.triggered
        ? `<span class="sim-badge sim-badge-err">Handoff: Triggered (${esc(ho.matched_keyword || ho.category)})</span>`
        : `<span class="sim-badge sim-badge-ok">Handoff: None</span>`
    );
    if (res.lead_extracted) {
      const ld = res.lead_extracted;
      pills.push(
        `<span class="sim-badge sim-badge-ok">Lead (${esc(ld.lead_type)}): ${esc(ld.phone || ld.product || ld.customer_name || "captured")}</span>`
      );
    } else {
      pills.push(`<span class="sim-badge">Lead: None</span>`);
    }
    const kbTitles = (res.matched_kb || []).map((k) => k.title);
    pills.push(`<span class="sim-badge">KB Matches: ${kbTitles.length}</span>`);
    if (diagEl) diagEl.innerHTML = pills.join("");

    const kbNote = kbTitles.length ? ` | KB: ${kbTitles.join(", ")}` : "";
    if (!runLlm || !res.llm) {
      const reasonNote = res.predicted_reason ? ` | ${res.predicted_reason}` : "";
      document.getElementById("test-llm-meta").textContent = `Dry-Run Only (0 tokens)${reasonNote}${kbNote}`;
      if (res.predicted_reply) {
        document.getElementById("test-llm-reply").textContent = res.predicted_reply;
      } else {
        document.getElementById("test-llm-reply").textContent = res.lead_extracted
          ? `Extracted Lead:
${JSON.stringify(res.lead_extracted, null, 2)}`
          : "Pipeline rules evaluated. Click 'Run Full Simulation' to also generate an LLM reply.";
      }
    } else if (res.llm.skipped) {
      document.getElementById("test-llm-meta").textContent = `LLM Skipped: ${res.llm.skipped_reason}${kbNote}`;
      document.getElementById("test-llm-reply").textContent = res.llm.reply || "(No auto-reply would be sent)";
    } else if (res.llm.ok) {
      const providerLabel = res.llm.provider_used === "fallback"
        ? `Fallback (${res.llm.model_used || "secondary"})`
        : `Primary (${res.llm.model_used || "default"})`;
      const routeNote = res.llm.route_used ? ` | Route: ${res.llm.route_used}` : "";
      const fbNote = res.llm.fallback_reason ? ` | Failover: ${res.llm.fallback_reason}` : "";
      document.getElementById("test-llm-meta").textContent =
        `${providerLabel}${routeNote} | ${res.llm.latency_ms} ms | ${res.llm.tokens_used} tokens${kbNote}${fbNote}`;
      document.getElementById("test-llm-reply").textContent = res.llm.reply;
      loadAnalytics();
    } else {
      document.getElementById("test-llm-meta").textContent = `LLM Error: ${res.llm.error || "Unknown error"}${kbNote}`;
      document.getElementById("test-llm-reply").textContent = res.llm.reply || "(No fallback message configured)";
      loadAnalytics();
    }
  } catch (err) {
    box.classList.remove("hidden");
    if (diagEl) diagEl.innerHTML = "";
    document.getElementById("test-llm-meta").textContent = "Error";
    document.getElementById("test-llm-reply").textContent = err.message;
  } finally {
    fullBtn.disabled = false;
    if (dryBtn) dryBtn.disabled = false;
    fullBtn.textContent = "Run Full Simulation";
  }
}

document.getElementById("test-llm-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await runAISimulation(true);
});

const simDryBtn = document.getElementById("simulate-dry-btn");
if (simDryBtn) {
  simDryBtn.addEventListener("click", () => runAISimulation(false));
}

/* --- Analytics & LLM Telemetry (v1.13.0) --- */
async function loadAnalytics() {
  const select = document.getElementById("analytics-days-select");
  const days = select ? parseInt(select.value || "7", 10) : 7;
  const exportBtn = document.getElementById("analytics-export-btn");
  if (exportBtn) exportBtn.href = `/api/analytics/export.csv?days=${days}`;
  try {
    const data = await api(`/api/analytics/summary?days=${days}`);
    const t = data.totals || {};
    const setVal = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    setVal("tel-llm-calls", t.llm_calls ?? 0);
    setVal("tel-total-tokens", (t.total_tokens ?? 0).toLocaleString());
    setVal("tel-fallback-rate", `${t.fallback_rate_pct ?? 0}%`);
    setVal("tel-error-calls", t.error_calls ?? 0);
    setVal("tel-avg-latency", `${t.avg_latency_ms ?? 0} ms`);
    setVal("tel-handoffs", t.handoff_events ?? 0);

    const chartEl = document.getElementById("analytics-daily-chart");
    const daily = data.daily || [];
    if (chartEl) {
      const maxVal = Math.max(1, ...daily.map((d) => Math.max(d.inbound || 0, d.ai_replies || 0)));
      if (!daily.length) {
        chartEl.innerHTML = '<div class="empty-state">No activity data in selected window.</div>';
      } else {
        chartEl.innerHTML = daily
          .map((d) => {
            const inPct = Math.round(((d.inbound || 0) / maxVal) * 100);
            const aiPct = Math.round(((d.ai_replies || 0) / maxVal) * 100);
            const shortDay = (d.date || "").slice(5);
            const tip = `${d.date}: ${d.inbound} inbound, ${d.ai_replies} AI replies, ${d.leads} leads, ${d.tokens} tokens`;
            return `
              <div class="daily-bar-col" title="${esc(tip)}">
                <div class="daily-bar-pair">
                  <div class="bar-seg bar-in" style="height: ${Math.max(2, inPct)}%"></div>
                  <div class="bar-seg bar-ai" style="height: ${Math.max(2, aiPct)}%"></div>
                </div>
                <span class="daily-bar-label">${esc(shortDay)}</span>
              </div>
            `;
          })
          .join("");
      }
    }

    const tbody = document.getElementById("analytics-models-body");
    const models = data.by_model || [];
    if (tbody) {
      if (!models.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-state">No LLM calls recorded yet.</td></tr>';
      } else {
        tbody.innerHTML = models
          .map(
            (m) => `
              <tr>
                <td><span class="badge">${esc(m.route_used)}</span></td>
                <td>${esc(m.model_used)}</td>
                <td>${m.calls}</td>
                <td>${m.fallback_calls}</td>
                <td>${m.error_calls}</td>
                <td>${m.avg_latency_ms}</td>
                <td>${(m.total_tokens || 0).toLocaleString()}</td>
              </tr>
            `
          )
          .join("");
      }
    }
  } catch (err) {
    console.warn("Analytics load failed:", err);
  }
}

const analyticsDaysSelect = document.getElementById("analytics-days-select");
if (analyticsDaysSelect) {
  analyticsDaysSelect.addEventListener("change", () => loadAnalytics());
}

/* --- Orders & Leads --- */
function buildLeadsQueryParams() {
  const q = document.getElementById("leads-search").value.trim();
  const t = document.getElementById("leads-type-filter").value;
  const s = document.getElementById("leads-status-filter").value;
  const params = new URLSearchParams();
  if (q) params.set("search", q);
  if (t) params.set("lead_type", t);
  if (s) params.set("status", s);
  return params;
}

async function loadLeads() {
  const params = buildLeadsQueryParams();
  state.leads = await api(`/api/leads?${params.toString()}`);
  const tbody = document.getElementById("leads-tbody");
  if (!state.leads.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-state">No orders or leads found.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.leads
    .map(
      (item) => `
      <tr>
        <td class="small muted">${esc((item.created_at || "").replace("T", " ").replace("Z", ""))}</td>
        <td><span class="badge ${item.platform === "whatsapp" ? "badge-wa" : item.platform === "messenger" ? "badge-fb" : "badge-paused"}">${esc(item.platform)}</span></td>
        <td><span class="badge ${item.lead_type === "appointment" ? "badge-fb" : item.lead_type === "order" ? "badge-ok" : "badge-paused"}">${esc(item.lead_type)}</span></td>
        <td><strong>${esc(item.customer_name || "-")}</strong></td>
        <td>${esc(item.phone || "-")}</td>
        <td>${esc(item.product || "-")}</td>
        <td class="small">${esc(item.address || "-")}</td>
        <td>
          <select class="status-select" onchange="updateLeadStatus(${item.id}, this.value)">
            ${["new", "confirmed", "completed", "cancelled"]
              .map((st) => `<option value="${st}" ${item.status === st ? "selected" : ""}>${st}</option>`)
              .join("")}
          </select>
        </td>
        <td>${state.role === "admin" ? `<button class="btn btn-danger btn-sm" onclick="deleteLead(${item.id})">Delete</button>` : `<span class="muted small">Agent</span>`}</td>
      </tr>`
    )
    .join("");
}

window.updateLeadStatus = async (leadId, newStatus) => {
  await api(`/api/leads/${leadId}`, { method: "PATCH", body: JSON.stringify({ status: newStatus }) });
  await loadStatsAndLogs();
  showToast(`Lead #${leadId} marked as ${newStatus}.`);
};

window.deleteLead = async (leadId) => {
  if (!confirm("Delete this order/lead record?")) return;
  await api(`/api/leads/${leadId}`, { method: "DELETE" });
  await Promise.all([loadLeads(), loadStatsAndLogs()]);
  showToast("Order/Lead deleted.");
};

document.getElementById("leads-search").addEventListener("input", () => loadLeads());
document.getElementById("leads-type-filter").addEventListener("change", () => loadLeads());
document.getElementById("leads-status-filter").addEventListener("change", () => loadLeads());
document.getElementById("export-leads-csv-btn").addEventListener("click", () => {
  const params = buildLeadsQueryParams();
  window.location.href = `/api/leads/export.csv?${params.toString()}`;
});

/* --- Knowledge Base --- */
async function loadKB() {
  state.kbItems = await api("/api/kb");
  const list = document.getElementById("kb-list");
  if (!state.kbItems.length) {
    list.innerHTML = `<div class="empty-state">No knowledge base entries yet. Add your products, prices, or FAQs.</div>`;
    return;
  }
  list.innerHTML = state.kbItems
    .map(
      (item) => `
      <div class="kb-card">
        <div class="kb-card-top">
          <div>
            <strong>${esc(item.title)}</strong>
            <span class="badge ${item.enabled ? "badge-ok" : "badge-paused"}">${item.enabled ? "Active" : "Disabled"}</span>
            <div class="muted small">${esc(item.category)} ${item.keywords ? "&middot; " + esc(item.keywords) : ""}</div>
          </div>
          ${state.role === "admin" ? `<div class="kb-actions">
            <button class="btn btn-secondary btn-sm" onclick="editKB(${item.id})">Edit</button>
            <button class="btn btn-danger btn-sm" onclick="deleteKB(${item.id})">Delete</button>
          </div>` : ""}
        </div>
        <p class="small" style="margin: 8px 0 0; white-space: pre-wrap;">${esc(item.content)}</p>
      </div>`
    )
    .join("");
}

window.editKB = (id) => {
  const item = state.kbItems.find((x) => x.id === id);
  if (!item) return;
  document.getElementById("kb-id").value = item.id;
  document.getElementById("kb-title").value = item.title;
  document.getElementById("kb-category").value = item.category;
  document.getElementById("kb-keywords").value = item.keywords;
  document.getElementById("kb-content").value = item.content;
  document.getElementById("kb-enabled").checked = Boolean(item.enabled);
  document.getElementById("kb-form-title").textContent = "Edit Knowledge Base Entry";
  document.getElementById("kb-reset-btn").classList.remove("hidden");
};

window.deleteKB = async (id) => {
  if (!confirm("Delete this knowledge base entry?")) return;
  await api(`/api/kb/${id}`, { method: "DELETE" });
  await loadKB();
  showToast("Entry deleted.");
};

function resetKBForm() {
  document.getElementById("kb-form").reset();
  document.getElementById("kb-id").value = "";
  document.getElementById("kb-enabled").checked = true;
  document.getElementById("kb-form-title").textContent = "Add Knowledge Base Entry";
  document.getElementById("kb-reset-btn").classList.add("hidden");
}
document.getElementById("kb-reset-btn").addEventListener("click", resetKBForm);

document.getElementById("kb-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = document.getElementById("kb-id").value;
  const payload = {
    title: document.getElementById("kb-title").value.trim(),
    category: document.getElementById("kb-category").value.trim() || "General",
    keywords: document.getElementById("kb-keywords").value.trim(),
    content: document.getElementById("kb-content").value.trim(),
    enabled: document.getElementById("kb-enabled").checked,
  };
  await api(id ? `/api/kb/${id}` : "/api/kb", {
    method: id ? "PUT" : "POST",
    body: JSON.stringify(payload),
  });
  resetKBForm();
  await loadKB();
  showToast("Knowledge Base saved.");
});

const kbTemplateBtn = document.getElementById("kb-template-btn");
if (kbTemplateBtn) {
  kbTemplateBtn.addEventListener("click", () => {
    window.location.href = "/api/kb/template.csv";
  });
}

const kbImportForm = document.getElementById("kb-import-form");
if (kbImportForm) {
  kbImportForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = document.getElementById("kb-import-file");
    const statusEl = document.getElementById("kb-import-status");
    const btn = document.getElementById("kb-import-btn");
    if (!fileInput.files || !fileInput.files.length) {
      showToast("Please select a .csv or .pdf file first.");
      return;
    }
    const fd = new FormData();
    fd.append("file", fileInput.files[0]);
    fd.append("category", document.getElementById("kb-import-category").value.trim() || "Catalog");
    fd.append("skip_duplicates", document.getElementById("kb-import-skip-dups").checked ? "true" : "false");

    btn.disabled = true;
    btn.textContent = "Importing...";
    try {
      const res = await fetch("/api/kb/import", {
        method: "POST",
        credentials: "same-origin",
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Import failed (${res.status})`);
      statusEl.textContent = `Imported ${data.imported} entries from ${data.filename} (${data.skipped} skipped).`;
      statusEl.classList.remove("hidden");
      fileInput.value = "";
      await Promise.all([loadKB(), loadStatsAndLogs()]);
      showToast(`Imported ${data.imported} Knowledge Base entries!`);
    } catch (err) {
      statusEl.textContent = err.message;
      statusEl.classList.remove("hidden");
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Import Catalog";
    }
  });
}

/* --- Unified Inbox --- */
state.inboxQuickFilter = state.inboxQuickFilter || "all";

function contactInitials(name) {
  const clean = String(name || "?").trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return clean.slice(0, 2).toUpperCase() || "?";
}

function contactAvatarColorClass(seed) {
  const s = String(seed || "");
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return `avatar-c${h % 6}`;
}

async function loadContacts() {
  const q = document.getElementById("contact-search").value.trim();
  const p = document.getElementById("contact-platform-filter").value;
  const tagFilterEl = document.getElementById("contact-tag-filter");
  const t = tagFilterEl ? tagFilterEl.value.trim() : "";
  const params = new URLSearchParams();
  if (q) params.set("search", q);
  const qf = state.inboxQuickFilter || "all";
  const effectivePlatform = p || (qf === "whatsapp" || qf === "messenger" ? qf : "");
  if (effectivePlatform) params.set("platform", effectivePlatform);
  if (t) params.set("tag", t);
  let contacts = await api(`/api/contacts?${params.toString()}`);
  const pausedCount = contacts.filter((c) => !!c.ai_paused).length;
  const resumeAllBtn = document.getElementById("inbox-resume-all-btn");
  if (resumeAllBtn) {
    resumeAllBtn.dataset.pausedCount = String(pausedCount);
    const labelTpl = resumeAllBtn.dataset.labelTpl || "Resume All Paused ({n})";
    resumeAllBtn.textContent = labelTpl.replace("{n}", String(pausedCount));
    resumeAllBtn.classList.toggle("hidden", pausedCount === 0);
  }
  if (qf === "paused") {
    contacts = contacts.filter((c) => !!c.ai_paused);
  }
  const list = document.getElementById("contacts-list");
  if (!contacts.length) {
    list.innerHTML = `<div class="empty-state">No conversations found.</div>`;
    return;
  }
  list.innerHTML = contacts
    .map((c) => {
      const label = c.display_name || c.external_id;
      const initials = contactInitials(label);
      const colorCls = contactAvatarColorClass(label + ":" + c.id);
      const dotCls = c.platform === "whatsapp" ? "platform-dot-wa" : "platform-dot-fb";
      return `
      <div class="contact-item ${c.id === state.selectedContactId ? "active" : ""} ${state.unreadContacts.has(c.id) ? "unread" : ""}" onclick="selectContact(${c.id})">
        <div class="contact-item-row">
          <div class="contact-avatar-wrap">
            <div class="contact-avatar ${colorCls}">${esc(initials)}</div>
            <span class="platform-dot ${dotCls}" title="${c.platform === "whatsapp" ? "WhatsApp" : "Messenger"}"></span>
          </div>
          <div class="contact-item-body">
            <div class="contact-top">
              <strong>${state.unreadContacts.has(c.id) ? '<span class="unread-dot"></span>' : ""}${esc(label)}</strong>
              <span>
                <span class="badge ${c.platform === "whatsapp" ? "badge-wa" : "badge-fb"}">${c.platform === "whatsapp" ? "WA" : "FB"}</span>
                ${(() => {
                  if (!c.ai_paused) return "";
                  const ar = c.auto_resume_status || {};
                  if (ar.enabled && ar.ready_to_resume) return `<span class="badge badge-paused">Human · Auto Ready</span>`;
                  if (ar.enabled && typeof ar.remaining_minutes === "number" && ar.remaining_minutes > 0) {
                    return `<span class="badge badge-paused">Human · Auto ${ar.remaining_minutes}m</span>`;
                  }
                  return `<span class="badge badge-paused">Human</span>`;
                })()}
              </span>
            </div>
            <div class="contact-preview">${esc(c.last_message || "")}</div>
            ${c.tags ? `<div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px;">${c.tags.split(",").map((tg) => tg.trim()).filter(Boolean).map((tg) => `<span class="badge" style="font-size:10px;">#${esc(tg)}</span>`).join("")}</div>` : ""}
          </div>
        </div>
      </div>`;
    })
    .join("");
}

document.querySelectorAll("#inbox-quick-filters .qf-pill").forEach((pill) => {
  pill.addEventListener("click", () => {
    state.inboxQuickFilter = pill.getAttribute("data-qf") || "all";
    document.querySelectorAll("#inbox-quick-filters .qf-pill").forEach((p) => p.classList.toggle("active", p === pill));
    loadContacts();
  });
});

const mobileBackBtn = document.getElementById("mobile-thread-back-btn");
if (mobileBackBtn) {
  mobileBackBtn.addEventListener("click", () => {
    const layout = document.querySelector(".inbox-layout");
    if (layout) layout.classList.remove("mobile-thread-open");
  });
}

document.getElementById("contact-search").addEventListener("input", () => loadContacts());
document.getElementById("contact-platform-filter").addEventListener("change", () => loadContacts());
const contactTagFilterEl = document.getElementById("contact-tag-filter");
if (contactTagFilterEl) contactTagFilterEl.addEventListener("input", () => loadContacts());

window.selectContact = async (contactId) => {
  state.selectedContactId = contactId;
  state.unreadContacts.delete(contactId);
  if (state.unreadContacts.size === 0) state.unreadInboxCount = 0;
  updateNotificationBadges();
  await loadContacts();
  await loadThread(contactId);
};

async function loadThread(contactId) {
  const data = await api(`/api/contacts/${contactId}/messages`);
  state.selectedContact = data.contact;
  document.getElementById("thread-empty").classList.add("hidden");
  document.getElementById("thread-view").classList.remove("hidden");
  const inboxLayout = document.querySelector(".inbox-layout");
  if (inboxLayout) inboxLayout.classList.add("mobile-thread-open");

  document.getElementById("thread-name").textContent = data.contact.display_name || data.contact.external_id;
  const arThread = data.contact.auto_resume_status || {};
  let pauseNote = "";
  if (data.contact.ai_paused) {
    if (arThread.enabled && arThread.ready_to_resume) {
      pauseNote = " • Human Takeover (Auto-resume ready on next SMS)";
    } else if (arThread.enabled && typeof arThread.remaining_minutes === "number" && arThread.remaining_minutes > 0) {
      pauseNote = ` • Human Takeover (Auto-resumes in ${arThread.remaining_minutes}m)`;
    } else {
      pauseNote = " • Human Takeover (Manual resume)";
    }
  }
  document.getElementById("thread-meta").textContent = `${data.contact.platform.toUpperCase()} • ID: ${data.contact.external_id}${pauseNote}`;
  const tagsInput = document.getElementById("contact-tags-input");
  if (tagsInput) tagsInput.value = data.contact.tags || "";
  const notesInput = document.getElementById("contact-notes-input");
  if (notesInput) notesInput.value = data.contact.notes || "";
  const btn = document.getElementById("thread-handoff-btn");
  btn.textContent = data.contact.ai_paused ? "Resume AI Auto-Reply" : "Pause AI (Take Over)";
  btn.className = data.contact.ai_paused ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";

  const msgBox = document.getElementById("thread-messages");
  msgBox.innerHTML = data.messages
    .map((m) => {
      const cls = m.direction === "inbound" ? "msg-in" : m.sender_type === "human" ? "msg-human" : "msg-ai";
      const label = m.direction === "inbound" ? "Customer" : m.sender_type === "human" ? "Admin" : "AI";
      const chipCls = m.direction === "inbound" ? "sender-chip-customer" : m.sender_type === "human" ? "sender-chip-human" : "sender-chip-ai";
      const err = m.status === "failed" ? ` • FAILED: ${esc(m.error_detail)}` : "";
      const retryBtn =
        m.direction === "outbound" && m.status === "failed"
          ? ` <button type="button" class="btn-retry-inline" onclick="retryFailedMessage(${m.id})">Retry Send</button>`
          : "";
      return `
        <div class="msg-bubble ${cls}" data-msg-id="${m.id}">
          <div>${esc(m.content)}</div>
          <div class="msg-meta"><span class="sender-chip ${chipCls}">${label}</span> ${esc(m.created_at)}${err}${retryBtn}</div>
        </div>`;
    })
    .join("");
  msgBox.scrollTop = msgBox.scrollHeight;
  const renameBar = document.getElementById("contact-rename-bar");
  if (renameBar) renameBar.classList.add("hidden");
  const dossierPanel = document.getElementById("thread-dossier-panel");
  if (dossierPanel && !dossierPanel.classList.contains("hidden")) {
    loadContactDossier(contactId);
  }
}

document.getElementById("thread-handoff-btn").addEventListener("click", async () => {
  if (!state.selectedContact) return;
  const nextPaused = !state.selectedContact.ai_paused;
  await api(`/api/contacts/${state.selectedContact.id}/toggle-ai`, {
    method: "POST",
    body: JSON.stringify({ paused: nextPaused }),
  });
  await loadThread(state.selectedContact.id);
  await loadContacts();
  showToast(nextPaused ? "AI paused for this customer (Human Takeover active)." : "AI auto-reply resumed.");
});

document.getElementById("manual-reply-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.selectedContactId) return;
  const input = document.getElementById("manual-reply-input");
  const text = input.value.trim();
  if (!text) return;
  try {
    await api(`/api/contacts/${state.selectedContactId}/send`, {
      method: "POST",
      body: JSON.stringify({ text, pause_ai: true }),
    });
    input.value = "";
    await loadThread(state.selectedContactId);
    await loadContacts();
    showToast("Manual reply sent.");
  } catch (err) {
    showToast(err.message);
  }
});


/* --- Facebook Comment-to-DM Rules --- */
async function loadCommentRules() {
  state.commentRules = await api("/api/comment-rules");
  const list = document.getElementById("comment-rules-list");
  if (!state.commentRules.length) {
    list.innerHTML = `<div class="empty-state">No Comment-to-DM rules yet. Add a keyword rule to auto-reply &amp; DM commenters.</div>`;
    return;
  }
  list.innerHTML = state.commentRules
    .map(
      (r) => `
      <div class="kb-card">
        <div class="kb-card-top">
          <div>
            <strong>${esc(r.name)}</strong>
            <span class="badge ${r.enabled ? "badge-ok" : "badge-paused"}">${r.enabled ? "Active" : "Disabled"}</span>
            <span class="badge badge-fb">${r.hits_count || 0} hits</span>
            <div class="muted small">${r.post_id ? "Post: " + esc(r.post_id) : "All Page Posts"} &middot; Keywords: ${esc(r.keywords || "*")}</div>
          </div>
          <div class="kb-actions">
            <button class="btn btn-secondary btn-sm" onclick="editCommentRule(${r.id})">Edit</button>
            <button class="btn btn-danger btn-sm" onclick="deleteCommentRule(${r.id})">Delete</button>
          </div>
        </div>
        ${r.public_reply ? `<p class="small" style="margin: 8px 0 0;"><strong>Public Reply:</strong> ${esc(r.public_reply)}</p>` : ""}
        ${r.private_dm ? `<p class="small" style="margin: 6px 0 0;"><strong>Private DM:</strong> ${esc(r.private_dm)}</p>` : ""}
      </div>`
    )
    .join("");
}

window.editCommentRule = (id) => {
  const r = state.commentRules.find((x) => x.id === id);
  if (!r) return;
  document.getElementById("comment-rule-id").value = r.id;
  document.getElementById("comment-name").value = r.name;
  document.getElementById("comment-post-id").value = r.post_id || "";
  document.getElementById("comment-keywords").value = r.keywords || "";
  document.getElementById("comment-public-reply").value = r.public_reply || "";
  document.getElementById("comment-private-dm").value = r.private_dm || "";
  document.getElementById("comment-enabled").checked = Boolean(r.enabled);
  document.getElementById("comment-form-title").textContent = "Edit Comment-to-DM Rule";
  document.getElementById("comment-reset-btn").classList.remove("hidden");
};

window.deleteCommentRule = async (id) => {
  if (!confirm("Delete this Comment-to-DM rule?")) return;
  await api(`/api/comment-rules/${id}`, { method: "DELETE" });
  await loadCommentRules();
  showToast("Comment-to-DM rule deleted.");
};

function resetCommentForm() {
  document.getElementById("comment-rule-form").reset();
  document.getElementById("comment-rule-id").value = "";
  document.getElementById("comment-enabled").checked = true;
  document.getElementById("comment-form-title").textContent = "Add Comment-to-DM Rule";
  document.getElementById("comment-reset-btn").classList.add("hidden");
}
document.getElementById("comment-reset-btn").addEventListener("click", resetCommentForm);

document.getElementById("comment-rule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = document.getElementById("comment-rule-id").value;
  const payload = {
    name: document.getElementById("comment-name").value.trim(),
    post_id: document.getElementById("comment-post-id").value.trim(),
    keywords: document.getElementById("comment-keywords").value.trim(),
    public_reply: document.getElementById("comment-public-reply").value.trim(),
    private_dm: document.getElementById("comment-private-dm").value.trim(),
    enabled: document.getElementById("comment-enabled").checked,
  };
  try {
    await api(id ? `/api/comment-rules/${id}` : "/api/comment-rules", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    resetCommentForm();
    await loadCommentRules();
    showToast("Comment-to-DM rule saved.");
  } catch (err) {
    showToast(err.message);
  }
});


/* --- Real-Time WebSocket Inbox & Audio/Visual Notifications --- */
function setWsStatus(mode, label) {
  const dot = document.getElementById("ws-status-dot");
  const text = document.getElementById("ws-status-label");
  if (!dot || !text) return;
  dot.className = `dot ${mode === "live" ? "dot-online" : mode === "connecting" ? "dot-connecting" : "dot-offline"}`;
  text.textContent = label;
}

function updateNotificationBadges() {
  const inboxBadge = document.getElementById("inbox-unread-badge");
  const leadsBadge = document.getElementById("leads-unread-badge");
  if (inboxBadge) {
    inboxBadge.textContent = String(state.unreadInboxCount);
    inboxBadge.classList.toggle("hidden", state.unreadInboxCount <= 0);
  }
  if (leadsBadge) {
    leadsBadge.textContent = String(state.unreadLeadsCount);
    leadsBadge.classList.toggle("hidden", state.unreadLeadsCount <= 0);
  }
  const totalUnread = state.unreadInboxCount + state.unreadLeadsCount;
  document.title = totalUnread > 0 ? `(${totalUnread}) ${BASE_TITLE}` : BASE_TITLE;
}

function playNotificationSound(kind = "message") {
  if (!state.soundEnabled) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!playNotificationSound._ctx) {
      playNotificationSound._ctx = new AudioCtx();
    }
    const ctx = playNotificationSound._ctx;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    const now = ctx.currentTime;
    const tones = kind === "alert" ? [880, 660, 990] : [660, 880];
    tones.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = kind === "alert" ? "triangle" : "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.11);
      gain.gain.setValueAtTime(0.001, now + idx * 0.11);
      gain.gain.exponentialRampToValueAtTime(0.08, now + idx * 0.11 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.11 + 0.1);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + idx * 0.11);
      osc.stop(now + idx * 0.11 + 0.11);
    });
  } catch (_) {}
}

function appendMessageToOpenThread(msg) {
  const msgBox = document.getElementById("thread-messages");
  if (!msgBox || !msg || !msg.id) return;
  if (msgBox.querySelector(`[data-msg-id="${msg.id}"]`)) return;
  const cls = msg.direction === "inbound" ? "msg-in" : msg.sender_type === "human" ? "msg-human" : "msg-ai";
  const label = msg.direction === "inbound" ? "Customer" : msg.sender_type === "human" ? "Human Agent" : "AI";
  const err = msg.status === "failed" ? ` • FAILED: ${esc(msg.error_detail)}` : "";
  const div = document.createElement("div");
  div.className = `msg-bubble ${cls}`;
  div.setAttribute("data-msg-id", String(msg.id));
  div.innerHTML = `<div>${esc(msg.content)}</div><div class="msg-meta">${label} &middot; ${esc(msg.created_at)}${err}</div>`;
  msgBox.appendChild(div);
  msgBox.scrollTop = msgBox.scrollHeight;
}

function handleRealtimeEvent(evt) {
  if (!evt || !evt.type || evt.type === "pong" || evt.type === "connected") return;
  const data = evt.data || {};
  const inboxActive = document.getElementById("tab-inbox").classList.contains("active");

  if (evt.type === "message_received") {
    const contact = data.contact || {};
    const msg = data.message || {};
    if (inboxActive && state.selectedContactId === contact.id) {
      appendMessageToOpenThread(msg);
    } else {
      if (contact.id) state.unreadContacts.add(contact.id);
      state.unreadInboxCount += 1;
      updateNotificationBadges();
    }
    playNotificationSound("message");
    showToast(`New ${(contact.platform || "").toUpperCase()} message from ${contact.display_name || contact.external_id || "Customer"}`);
    loadContacts().catch(() => {});
    loadStatsAndLogs().catch(() => {});
  } else if (evt.type === "message_sent") {
    const cid = data.contact_id;
    const msg = data.message || {};
    if (inboxActive && state.selectedContactId === cid) {
      appendMessageToOpenThread(msg);
    }
    loadContacts().catch(() => {});
    loadStatsAndLogs().catch(() => {});
  } else if (evt.type === "message_updated") {
    const cid = data.contact_id;
    if (inboxActive && state.selectedContactId === cid) {
      loadThread(cid).catch(() => {});
    }
    loadStatsAndLogs().catch(() => {});
  } else if (evt.type === "handoff_triggered") {
    playNotificationSound("alert");
    showToast(`Human Handoff: ${data.display_name || "Customer"} (${data.reason || "AI paused"})`);
    if (inboxActive && state.selectedContactId === data.contact_id) {
      loadThread(data.contact_id).catch(() => {});
    }
    loadContacts().catch(() => {});
    loadStatsAndLogs().catch(() => {});
  } else if (evt.type === "lead_captured") {
    const lead = data.lead || {};
    const leadsActive = document.getElementById("tab-leads").classList.contains("active");
    if (!leadsActive) {
      state.unreadLeadsCount += 1;
      updateNotificationBadges();
    } else {
      loadLeads().catch(() => {});
    }
    playNotificationSound("alert");
    showToast(`New ${lead.lead_type || "lead"} captured: ${lead.customer_name || lead.phone || "Details saved"}`);
    loadStatsAndLogs().catch(() => {});
  } else if (evt.type === "comment_triggered") {
    showToast(`Comment-to-DM triggered (${data.rule_name || "Rule"}) for ${data.sender_name || "commenter"}`);
    if (document.getElementById("tab-comments").classList.contains("active")) {
      loadCommentRules().catch(() => {});
    }
    loadStatsAndLogs().catch(() => {});
  }
}

function connectRealtime() {
  if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  clearTimeout(state.wsReconnectTimer);
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  setWsStatus("connecting", "Connecting...");
  const ws = new WebSocket(`${proto}//${window.location.host}/ws/inbox`);
  state.ws = ws;

  ws.onopen = () => {
    state.wsConnected = true;
    state.wsReconnectDelay = 1000;
    setWsStatus("live", "Live");
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) ws.send("ping");
    }, 25000);
  };

  ws.onmessage = (e) => {
    try {
      handleRealtimeEvent(JSON.parse(e.data));
    } catch (_) {}
  };

  ws.onclose = (ev) => {
    state.wsConnected = false;
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = null;
    if (ev.code === 1008) {
      setWsStatus("offline", "Offline");
      return;
    }
    setWsStatus("connecting", "Reconnecting...");
    state.wsReconnectTimer = setTimeout(() => {
      state.wsReconnectDelay = Math.min(10000, state.wsReconnectDelay * 2);
      connectRealtime();
    }, state.wsReconnectDelay);
  };

  ws.onerror = () => {
    setWsStatus("offline", "Offline");
  };
}

function disconnectRealtime() {
  clearTimeout(state.wsReconnectTimer);
  clearInterval(state.wsPingTimer);
  state.wsReconnectTimer = null;
  state.wsPingTimer = null;
  state.wsConnected = false;
  if (state.ws) {
    try { state.ws.close(1000); } catch (_) {}
    state.ws = null;
  }
  setWsStatus("offline", "Offline");
}

const soundToggleEl = document.getElementById("sound-toggle");
if (soundToggleEl) {
  soundToggleEl.addEventListener("change", (e) => {
    state.soundEnabled = e.target.checked;
    localStorage.setItem("omni_sound_enabled", state.soundEnabled ? "true" : "false");
    if (state.soundEnabled) playNotificationSound("message");
    showToast(`Sound notifications ${state.soundEnabled ? "enabled" : "muted"}`);
  });
}

checkAuth();


/* --- Staff RBAC & SQLite Backups (Admin Only) --- */
function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

async function loadUsers() {
  if (state.role !== "admin") return;
  const users = await api("/api/users");
  state.users = users;
  const tbody = document.getElementById("staff-tbody");
  if (!tbody) return;
  if (!users.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">No users found.</td></tr>`;
    return;
  }
  tbody.innerHTML = users
    .map((u) => {
      const isSelf = u.username === state.username;
      const roleClass = u.role === "admin" ? "role-admin" : "role-agent";
      const statusBadge = u.is_active
        ? `<span class="badge badge-ok">Active</span>`
        : `<span class="badge badge-err">Disabled</span>`;
      const actions = isSelf
        ? `<span class="muted small">Current session</span>`
        : `
          <button type="button" class="btn btn-secondary btn-sm" onclick="toggleStaffRole(${u.id}, '${u.role === "admin" ? "agent" : "admin"}')">Make ${u.role === "admin" ? "Agent" : "Admin"}</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="toggleStaffActive(${u.id}, ${u.is_active ? "false" : "true"})">${u.is_active ? "Disable" : "Enable"}</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="revokeStaffSessions(${u.id}, '${esc(u.username)}')">Sign Out All</button>
          <button type="button" class="btn btn-ghost btn-sm" onclick="deleteStaffUser(${u.id}, '${esc(u.username)}')">Delete</button>
        `;
      return `
        <tr>
          <td><strong>${esc(u.username)}</strong>${u.display_name ? `<div class="muted small">${esc(u.display_name)}</div>` : ""}</td>
          <td><span class="role-badge ${roleClass}">${esc(u.role)}</span></td>
          <td>${statusBadge}</td>
          <td class="muted small">${esc(u.last_login_at || "Never")}</td>
          <td style="display:flex;gap:6px;flex-wrap:wrap;">${actions}</td>
        </tr>`;
    })
    .join("");
}

const staffForm = document.getElementById("staff-create-form");
if (staffForm) {
  staffForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/users", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("staff-username").value.trim(),
          display_name: document.getElementById("staff-display-name").value.trim(),
          password: document.getElementById("staff-password").value,
          role: document.getElementById("staff-role").value,
        }),
      });
      staffForm.reset();
      await loadUsers();
      showToast("Staff account created.");
    } catch (err) {
      showToast(err.message);
    }
  });
}

window.toggleStaffRole = async (userId, nextRole) => {
  try {
    await api(`/api/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify({ role: nextRole }),
    });
    await loadUsers();
    showToast(`Role updated to ${nextRole}.`);
  } catch (err) {
    showToast(err.message);
  }
};

window.toggleStaffActive = async (userId, nextActive) => {
  try {
    await api(`/api/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: nextActive }),
    });
    await loadUsers();
    showToast(nextActive ? "Staff account enabled." : "Staff account disabled.");
  } catch (err) {
    showToast(err.message);
  }
};

window.deleteStaffUser = async (userId, username) => {
  if (!confirm(`Delete staff account "${username}"?`)) return;
  try {
    await api(`/api/users/${userId}`, { method: "DELETE" });
    await loadUsers();
    showToast(`Deleted user ${username}.`);
  } catch (err) {
    showToast(err.message);
  }
};

async function loadBackups() {
  if (state.role !== "admin") return;
  const data = await api("/api/backups");
  state.backups = data.backups || [];
  const sizeEl = document.getElementById("backup-db-size");
  if (sizeEl) sizeEl.textContent = formatBytes(data.db_size_bytes);
  const retEl = document.getElementById("backup-retention-input");
  if (retEl && data.retention_count) retEl.value = data.retention_count;
  const tbody = document.getElementById("backups-tbody");
  if (!tbody) return;
  if (!state.backups.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty-state">No backups created yet. Click "Create Backup Now" to snapshot SQLite.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.backups
    .map(
      (b) => `
      <tr>
        <td><code>${esc(b.filename)}</code></td>
        <td class="small">${formatBytes(b.size_bytes)}</td>
        <td class="muted small">${esc(b.created_at)}</td>
        <td style="display:flex;gap:6px;">
          <a class="btn btn-secondary btn-sm" href="/api/backups/${encodeURIComponent(b.filename)}/download">Download</a>
          <button type="button" class="btn btn-ghost btn-sm" onclick="deleteBackupFile('${esc(b.filename)}')">Delete</button>
        </td>
      </tr>`
    )
    .join("");
}

const createBackupBtn = document.getElementById("create-backup-btn");
if (createBackupBtn) {
  createBackupBtn.addEventListener("click", async () => {
    createBackupBtn.disabled = true;
    createBackupBtn.textContent = "Creating...";
    try {
      const res = await api("/api/backups/create", {
        method: "POST",
        body: JSON.stringify({ label: "manual", compress: true }),
      });
      await loadBackups();
      showToast(`Backup created: ${res.filename}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      createBackupBtn.disabled = false;
      createBackupBtn.textContent = "Create Backup Now";
    }
  });
}

const saveRetentionBtn = document.getElementById("save-backup-retention-btn");
if (saveRetentionBtn) {
  saveRetentionBtn.addEventListener("click", async () => {
    const val = Math.max(1, Math.min(365, parseInt(document.getElementById("backup-retention-input").value || "14", 10)));
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ backup_retention_count: String(val) }),
      });
      showToast(`Backup retention set to last ${val} snapshots.`);
    } catch (err) {
      showToast(err.message);
    }
  });
}

window.deleteBackupFile = async (filename) => {
  if (!confirm(`Delete backup "${filename}"?`)) return;
  try {
    await api(`/api/backups/${encodeURIComponent(filename)}`, { method: "DELETE" });
    await loadBackups();
    showToast(`Deleted backup ${filename}.`);
  } catch (err) {
    showToast(err.message);
  }
};

window.revokeStaffSessions = async (userId, username) => {
  if (!confirm(`Sign out "${username}" from all active devices immediately?`)) return;
  try {
    await api(`/api/users/${userId}/revoke-sessions`, { method: "POST" });
    await loadSecurityStatus();
    showToast(`All active sessions revoked for ${username}.`);
  } catch (err) {
    showToast(err.message);
  }
};

async function loadSecurityStatus() {
  if (state.role !== "admin") return;
  const pillsEl = document.getElementById("security-status-pills");
  const tbody = document.getElementById("security-events-tbody");
  if (!pillsEl || !tbody) return;
  try {
    const data = await api("/api/security/status");
    const cookieBadge = data.cookie_secure
      ? `<span class="badge badge-ok">Secure Cookie: ON (HTTPS)</span>`
      : `<span class="badge">Secure Cookie: Local HTTP</span>`;
    const metaBadge = data.meta_signature_enforced
      ? `<span class="badge badge-ok">Meta HMAC: Enforced</span>`
      : `<span class="badge badge-err">Meta HMAC: App Secret Missing</span>`;
    const lockBadge = data.active_lockouts > 0
      ? `<span class="badge badge-err">Active Lockouts: ${data.active_lockouts}</span>`
      : `<span class="badge badge-ok">Active Lockouts: 0</span>`;
    const maxMb = (data.webhook_max_body_bytes / (1024 * 1024)).toFixed(1);
    pillsEl.innerHTML = [
      cookieBadge,
      metaBadge,
      lockBadge,
      `<span class="badge">Revoked Tokens: ${data.revoked_sessions_count}</span>`,
      `<span class="badge">Login Guard: ${data.login_max_failures} tries / ${data.login_lockout_seconds}s lock</span>`,
      `<span class="badge">Webhook Guard: ${data.webhook_rate_limit_per_min}/min · ${maxMb} MB max</span>`,
    ].join("");

    const events = data.recent_security_events || [];
    if (!events.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="empty-state">No security events recorded yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = events
      .map(
        (ev) => `
        <tr>
          <td class="muted small">${esc(ev.created_at)}</td>
          <td><code>${esc(ev.event_type)}</code></td>
          <td class="small">${esc(String(ev.status_code))}</td>
          <td class="small">${esc(ev.summary)}</td>
        </tr>`
      )
      .join("");
  } catch (err) {
    pillsEl.innerHTML = `<span class="badge badge-err">Failed to load security status</span>`;
  }
}

const refreshSecurityBtn = document.getElementById("refresh-security-btn");
if (refreshSecurityBtn) {
  refreshSecurityBtn.addEventListener("click", () => loadSecurityStatus());
}


/* --- Contact CRM Tags & Saved Quick Replies (/shortcut) --- */
const saveContactTagsBtn = document.getElementById("save-contact-tags-btn");
if (saveContactTagsBtn) {
  saveContactTagsBtn.addEventListener("click", async () => {
    if (!state.selectedContactId) return;
    const raw = (document.getElementById("contact-tags-input")?.value || "").trim();
    try {
      const updated = await api(`/api/contacts/${state.selectedContactId}/tags`, {
        method: "PATCH",
        body: JSON.stringify({ tags: raw }),
      });
      state.selectedContact = updated;
      document.getElementById("contact-tags-input").value = updated.tags || "";
      await loadContacts();
      showToast("Contact tags updated.");
    } catch (err) {
      showToast(err.message);
    }
  });
}

async function loadCannedReplies(search = "") {
  try {
    const qs = search ? `?search=${encodeURIComponent(search)}` : "";
    state.cannedReplies = await api(`/api/canned-replies${qs}`);
    renderCannedReplyChips();
  } catch (err) {
    // non-fatal during initial boot
  }
}

function renderCannedReplyChips(filterPrefix = "") {
  const container = document.getElementById("quick-replies-chips");
  if (!container) return;
  const norm = filterPrefix.toLowerCase().replace(/^\/+/, "");
  const items = state.cannedReplies.filter((r) => {
    if (!norm) return true;
    return r.shortcut.toLowerCase().includes(norm) || r.title.toLowerCase().includes(norm);
  });
  if (!items.length) {
    container.innerHTML = `<span class="muted small">${norm ? "No matching quick replies." : "No saved quick replies yet."}</span>`;
    return;
  }
  const isAdmin = state.role === "admin";
  container.innerHTML = items
    .map(
      (r) => `<span style="display:inline-flex;align-items:center;gap:2px;">
        <button type="button" class="btn btn-secondary btn-sm" style="padding:3px 8px;font-size:11px;" title="${esc(r.content)}" onclick="useCannedReply(${r.id})">/${esc(r.shortcut)} · ${esc(r.title)}</button>
        ${isAdmin ? `<button type="button" class="btn btn-secondary btn-sm" style="padding:3px 5px;font-size:11px;opacity:.75;" title="Delete" onclick="deleteCannedReply(${r.id})">&times;</button>` : ""}
      </span>`
    )
    .join("");
}

window.useCannedReply = async (replyId) => {
  const item = state.cannedReplies.find((r) => r.id === replyId);
  if (!item) return;
  const name = (state.selectedContact && state.selectedContact.display_name) || "Customer";
  const text = item.content.replace(/\{name\}/gi, name);
  const input = document.getElementById("manual-reply-input");
  if (input) {
    input.value = text;
    input.focus();
  }
  try {
    await api(`/api/canned-replies/${replyId}/use`, { method: "POST" });
    await loadCannedReplies();
  } catch (_) {}
};

window.deleteCannedReply = async (replyId) => {
  if (!confirm("Delete this saved quick reply?")) return;
  try {
    await api(`/api/canned-replies/${replyId}`, { method: "DELETE" });
    await loadCannedReplies();
    showToast("Quick reply deleted.");
  } catch (err) {
    showToast(err.message);
  }
};

const manualReplyInputEl = document.getElementById("manual-reply-input");
if (manualReplyInputEl) {
  manualReplyInputEl.addEventListener("input", () => {
    const val = manualReplyInputEl.value.trim();
    if (val.startsWith("/")) {
      renderCannedReplyChips(val);
    } else {
      renderCannedReplyChips("");
    }
  });
}

const toggleCannedMgrBtn = document.getElementById("toggle-canned-mgr-btn");
if (toggleCannedMgrBtn) {
  toggleCannedMgrBtn.addEventListener("click", () => {
    const form = document.getElementById("canned-reply-form");
    if (form) form.classList.toggle("hidden");
  });
}

const cannedReplyForm = document.getElementById("canned-reply-form");
if (cannedReplyForm) {
  cannedReplyForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const shortcut = document.getElementById("canned-shortcut").value.trim();
    const title = document.getElementById("canned-title").value.trim();
    const content = document.getElementById("canned-content").value.trim();
    try {
      await api("/api/canned-replies", {
        method: "POST",
        body: JSON.stringify({ shortcut, title, content }),
      });
      cannedReplyForm.reset();
      cannedReplyForm.classList.add("hidden");
      await loadCannedReplies();
      showToast("Quick reply saved.");
    } catch (err) {
      showToast(err.message);
    }
  });
}


/* --- Internal Contact Notes, Chat Transcript Export, Failed Retry & DB Maintenance (v1.14.0) --- */
const saveContactNotesBtn = document.getElementById("save-contact-notes-btn");
if (saveContactNotesBtn) {
  saveContactNotesBtn.addEventListener("click", async () => {
    if (!state.selectedContactId) return;
    const notes = (document.getElementById("contact-notes-input")?.value || "").trim();
    try {
      const updated = await api(`/api/contacts/${state.selectedContactId}/notes`, {
        method: "PATCH",
        body: JSON.stringify({ notes }),
      });
      state.selectedContact = updated;
      document.getElementById("contact-notes-input").value = updated.notes || "";
      showToast("Internal staff note saved.");
    } catch (err) {
      showToast(err.message);
    }
  });
}

const threadExportBtn = document.getElementById("thread-export-btn");
if (threadExportBtn) {
  threadExportBtn.addEventListener("click", () => {
    if (!state.selectedContactId) return;
    window.location.href = `/api/contacts/${state.selectedContactId}/export?format=txt`;
  });
}

window.retryFailedMessage = async (messageId) => {
  try {
    await api(`/api/messages/${messageId}/retry`, { method: "POST" });
    showToast(`Message #${messageId} resent successfully!`);
    if (state.selectedContactId) await loadThread(state.selectedContactId);
    await loadStatsAndLogs();
  } catch (err) {
    showToast(err.message);
    if (state.selectedContactId) await loadThread(state.selectedContactId);
  }
};

async function loadMaintenanceStatus() {
  if (state.role !== "admin") return;
  const pillsEl = document.getElementById("maintenance-pills");
  if (!pillsEl) return;
  try {
    const data = await api("/api/maintenance/status");
    const c = data.table_counts || {};
    pillsEl.innerHTML = [
      `<span class="badge badge-ok">DB: ${formatBytes(data.db_size_bytes)}</span>`,
      `<span class="badge">WAL: ${formatBytes(data.wal_size_bytes)}</span>`,
      `<span class="badge">Contacts: ${c.contacts ?? 0}</span>`,
      `<span class="badge">Messages: ${c.messages ?? 0}</span>`,
      `<span class="badge ${(c.failed_messages ?? 0) > 0 ? "badge-err" : "badge-ok"}">Failed Msgs: ${c.failed_messages ?? 0}</span>`,
      `<span class="badge">Webhook Logs: ${c.webhook_logs ?? 0}</span>`,
      `<span class="badge">LLM Logs: ${c.llm_usage_logs ?? 0}</span>`,
      `<span class="badge">Revoked Tokens: ${c.revoked_tokens ?? 0}</span>`,
    ].join("");
  } catch (err) {
    pillsEl.innerHTML = `<span class="badge badge-err">Failed to load storage stats</span>`;
  }
}

const refreshMaintenanceBtn = document.getElementById("refresh-maintenance-btn");
if (refreshMaintenanceBtn) {
  refreshMaintenanceBtn.addEventListener("click", () => loadMaintenanceStatus());
}

const maintenanceForm = document.getElementById("maintenance-cleanup-form");
if (maintenanceForm) {
  maintenanceForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("run-maintenance-btn");
    const whDays = parseInt(document.getElementById("maint-webhook-days")?.value || "30", 10);
    const llmDays = parseInt(document.getElementById("maint-llm-days")?.value || "90", 10);
    const walCheckpoint = Boolean(document.getElementById("maint-wal-checkpoint")?.checked);
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Cleaning...";
    }
    try {
      const res = await api("/api/maintenance/cleanup", {
        method: "POST",
        body: JSON.stringify({
          webhook_logs_days: whDays,
          llm_logs_days: llmDays,
          prune_revoked_tokens: true,
          wal_checkpoint: walCheckpoint,
        }),
      });
      await loadMaintenanceStatus();
      showToast(
        `Cleanup done: ${res.deleted_webhook_logs} webhook logs, ${res.deleted_llm_logs} LLM logs, ${res.deleted_revoked_tokens} expired tokens pruned.`
      );
    } catch (err) {
      showToast(err.message);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Run Cleanup";
      }
    }
  });
}


/* --- Interactive Model Test Chat --- */
async function loadModelChatTargets() {
  if (state.role !== "admin") return;
  const select = document.getElementById("model-chat-target");
  if (!select) return;
  const prev = select.value;
  try {
    const data = await api("/api/model-chat/targets");
    state.modelChatTargets = data.targets || [];
    select.innerHTML = state.modelChatTargets
      .map((t) => {
        const suffix = t.configured ? ` — ${t.model}` : " (Not configured)";
        return `<option value="${esc(t.id)}">${esc(t.label)}${esc(suffix)}</option>`;
      })
      .join("");
    if (prev && state.modelChatTargets.some((t) => t.id === prev)) {
      select.value = prev;
    }
    updateModelChatStatusHint();
  } catch (_) {}
}

function updateModelChatStatusHint() {
  const select = document.getElementById("model-chat-target");
  const statusEl = document.getElementById("model-chat-status");
  if (!select || !statusEl) return;
  const chosen = state.modelChatTargets.find((t) => t.id === select.value);
  if (!chosen) return;
  statusEl.textContent = chosen.configured
    ? `Active target: ${chosen.model}`
    : `${chosen.label} is not configured yet in Automation & Models.`;
}

function renderModelChatMessages() {
  const box = document.getElementById("model-chat-messages");
  if (!box) return;
  if (!state.modelChatHistory.length) {
    box.innerHTML = '<div class="empty-state full-center">Send a message or click Ping Test to verify if your AI model responds properly.</div>';
    return;
  }
  box.innerHTML = state.modelChatHistory
    .map((m) => {
      const cls = m.role === "user" ? "model-chat-user" : m.isError ? "model-chat-error" : "model-chat-ai";
      return `
        <div class="model-chat-bubble ${cls}">
          <div>${esc(m.content)}</div>
          ${m.meta ? `<div class="model-chat-meta">${esc(m.meta)}</div>` : ""}
        </div>`;
    })
    .join("");
  box.scrollTop = box.scrollHeight;
}

async function sendModelChatMessage(text) {
  const trimmed = (text || "").trim();
  if (!trimmed) return;
  const target = document.getElementById("model-chat-target")?.value || "auto";
  const useKb = Boolean(document.getElementById("model-chat-use-kb")?.checked);
  const useSystemPrompt = Boolean(document.getElementById("model-chat-use-prompt")?.checked);
  const sendBtn = document.getElementById("model-chat-send-btn");
  const pingBtn = document.getElementById("model-chat-ping-btn");
  const statusEl = document.getElementById("model-chat-status");

  const priorHistory = state.modelChatHistory
    .filter((m) => !m.isError && (m.role === "user" || m.role === "assistant"))
    .slice(-20)
    .map((m) => ({ role: m.role, content: m.content }));

  state.modelChatHistory.push({
    role: "user",
    content: trimmed,
    meta: `You · ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`,
  });
  renderModelChatMessages();

  if (sendBtn) {
    sendBtn.disabled = true;
    sendBtn.textContent = "Waiting...";
  }
  if (pingBtn) pingBtn.disabled = true;
  if (statusEl) statusEl.textContent = "Calling model...";

  try {
    const res = await api("/api/model-chat", {
      method: "POST",
      body: JSON.stringify({
        message: trimmed,
        history: priorHistory,
        target,
        use_kb: useKb,
        use_system_prompt: useSystemPrompt,
      }),
    });
    const kbNote = res.matched_kb && res.matched_kb.length ? ` · KB: ${res.matched_kb.length}` : "";
    const fbNote = res.fallback_reason ? ` · Failover: ${res.fallback_reason}` : "";
    const meta = `${res.model_used || target} (${res.provider_used || "primary"}) · ${res.latency_ms} ms · ${res.tokens_used} tokens${kbNote}${fbNote}`;
    state.modelChatHistory.push({
      role: "assistant",
      content: res.reply,
      meta,
      isError: false,
    });
    if (statusEl) statusEl.textContent = `Connected — ${res.model_used || target} replied in ${res.latency_ms} ms`;
    loadAnalytics().catch(() => {});
  } catch (err) {
    state.modelChatHistory.push({
      role: "assistant",
      content: `Model Error: ${err.message}`,
      meta: `Failed · target: ${target}`,
      isError: true,
    });
    if (statusEl) statusEl.textContent = `Error: ${err.message}`;
    loadAnalytics().catch(() => {});
  } finally {
    if (sendBtn) {
      sendBtn.disabled = false;
      sendBtn.textContent = "Send";
    }
    if (pingBtn) pingBtn.disabled = false;
    renderModelChatMessages();
  }
}

const modelChatForm = document.getElementById("model-chat-form");
if (modelChatForm) {
  modelChatForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("model-chat-input");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    await sendModelChatMessage(msg);
    input.focus();
  });
}

const modelChatPingBtn = document.getElementById("model-chat-ping-btn");
if (modelChatPingBtn) {
  modelChatPingBtn.addEventListener("click", () => {
    sendModelChatMessage("Hello! Reply with OK and your model name if you are working.");
  });
}

const modelChatClearBtn = document.getElementById("model-chat-clear-btn");
if (modelChatClearBtn) {
  modelChatClearBtn.addEventListener("click", () => {
    state.modelChatHistory = [];
    renderModelChatMessages();
    updateModelChatStatusHint();
  });
}

const modelChatTargetSelect = document.getElementById("model-chat-target");
if (modelChatTargetSelect) {
  modelChatTargetSelect.addEventListener("change", updateModelChatStatusHint);
}


// --- Quick LLM Provider Presets & Parallel Health Diagnostics (v1.16.0) ---
state.llmPresets = [];

async function loadLlmPresets() {
  if (state.role !== "admin") return;
  const container = document.getElementById("llm-preset-buttons");
  if (!container) return;
  try {
    const data = await api("/api/llm/presets");
    state.llmPresets = data.presets || [];
    container.innerHTML = "";
    state.llmPresets.forEach((preset) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "llm-preset-btn";
      btn.textContent = preset.name;
      btn.title = preset.note || preset.base_url;
      btn.addEventListener("click", () => applyLlmPreset(preset));
      container.appendChild(btn);
    });
  } catch (err) {
    console.warn("Could not load LLM presets:", err);
  }
}

function applyLlmPreset(preset) {
  const form = document.getElementById("ai-settings-form");
  const slotEl = document.getElementById("llm-preset-slot");
  const hintEl = document.getElementById("llm-preset-hint");
  if (!form || !slotEl) return;

  const slot = slotEl.value || "primary";
  const models = preset.models || {};
  const setVal = (name, val) => {
    const field = form.elements.namedItem(name);
    if (field && val !== undefined && val !== null) field.value = val;
  };

  if (slot === "primary") {
    setVal("llm_base_url", preset.base_url);
    if (models.primary) setVal("llm_model", models.primary);
  } else if (slot === "fallback") {
    setVal("llm_fallback_enabled", "true");
    setVal("llm_fallback_base_url", preset.base_url);
    if (models.fallback || models.primary) setVal("llm_fallback_model", models.fallback || models.primary);
  } else if (slot === "vision") {
    setVal("smart_routing_enabled", "true");
    setVal("llm_vision_base_url", preset.base_url);
    if (models.vision || models.primary) setVal("llm_vision_model", models.vision || models.primary);
  } else if (slot === "audio") {
    setVal("smart_routing_enabled", "true");
    setVal("llm_audio_base_url", preset.base_url);
    if (models.audio_stt) {
      setVal("llm_audio_mode", "stt_to_text");
      setVal("llm_audio_model", models.audio_stt);
    } else if (models.audio_direct || models.primary) {
      setVal("llm_audio_mode", "direct_audio");
      setVal("llm_audio_model", models.audio_direct || models.primary);
    }
  } else if (slot === "video") {
    setVal("smart_routing_enabled", "true");
    setVal("llm_video_base_url", preset.base_url);
    if (models.video || models.primary) setVal("llm_video_model", models.video || models.primary);
  }

  if (hintEl) {
    hintEl.textContent = `${preset.name} applied to ${slot.toUpperCase()} (${preset.base_url}). ${preset.note || ""} Paste API key and click Save AI Settings.`;
  }
  showToast(`${preset.name} applied to ${slot} slot — remember to click Save AI Settings`);
}

async function runAllModelsHealthCheck() {
  const btn = document.getElementById("model-chat-health-btn");
  const grid = document.getElementById("model-health-results");
  const statusEl = document.getElementById("model-chat-status");
  if (!grid) return;

  grid.classList.remove("hidden");
  grid.innerHTML = `<div class="muted small">Running parallel connectivity checks across all configured models...</div>`;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Checking...";
  }
  if (statusEl) statusEl.textContent = "Checking all configured model endpoints...";

  try {
    const data = await api("/api/llm/health-check", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const results = data.results || [];
    const summary = data.summary || {};
    grid.innerHTML = results
      .map((item) => {
        const badgeClass =
          item.status === "ok"
            ? "health-badge-ok"
            : item.status === "error"
            ? "health-badge-error"
            : "health-badge-muted";
        const badgeText =
          item.status === "ok"
            ? `OK · ${item.latency_ms} ms`
            : item.status === "error"
            ? "Failed"
            : "Not Set";
        const endpointLine = item.resolved_endpoint
          ? `<div class="model-health-meta">${esc(item.resolved_endpoint)}</div>`
          : "";
        const errLine = item.error
          ? `<div class="model-health-error">${esc(item.error)}</div>`
          : "";
        return `
          <div class="model-health-card">
            <div class="model-health-card-head">
              <span class="model-health-name">${esc(item.label)}</span>
              <span class="health-badge ${badgeClass}">${esc(badgeText)}</span>
            </div>
            <div class="model-health-meta">Model: ${esc(item.model || "—")}</div>
            ${endpointLine}
            ${errLine}
          </div>
        `;
      })
      .join("");
    if (statusEl) {
      statusEl.textContent = `Health Check: ${summary.healthy || 0}/${summary.configured || 0} configured models healthy${summary.failed ? ` (${summary.failed} failed)` : ""}.`;
    }
  } catch (err) {
    grid.innerHTML = `<div class="model-health-error">Health check failed: ${esc(err.message)}</div>`;
    if (statusEl) statusEl.textContent = `Health check error: ${err.message}`;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Check All Models";
    }
  }
}

const modelChatHealthBtn = document.getElementById("model-chat-health-btn");
if (modelChatHealthBtn) {
  modelChatHealthBtn.addEventListener("click", runAllModelsHealthCheck);
}


const loadClinicPresetBtn = document.getElementById("load-clinic-preset-btn");
if (loadClinicPresetBtn) {
  loadClinicPresetBtn.addEventListener("click", async () => {
    if (!confirm("Apply starter System Prompt, Knowledge Base cards, and Comment-to-DM rule for কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার?")) {
      return;
    }
    loadClinicPresetBtn.disabled = true;
    loadClinicPresetBtn.textContent = "Applying...";
    try {
      const res = await api("/api/templates/clinic-preset", { method: "POST" });
      await Promise.all([loadSettings(), loadKB(), loadCommentRules(), loadStatsAndLogs()]);
      showToast(`Clinic setup applied (${res.kb_added} KB entries, ${res.comment_rules_added} comment rule added).`);
    } catch (err) {
      showToast(err.message);
    } finally {
      loadClinicPresetBtn.disabled = false;
      loadClinicPresetBtn.textContent = "Load Clinic Setup";
    }
  });
}


// --- v2.23.0: Manual Contact Rename & Live Customer Memory/Lead Dossier ---
async function loadContactDossier(contactId) {
  const bodyEl = document.getElementById("thread-dossier-body");
  const syncBtn = document.getElementById("dossier-sync-fb-btn");
  if (!bodyEl || !contactId) return;
  bodyEl.innerHTML = '<div class="muted small">Loading customer dossier...</div>';
  try {
    const data = await api(`/api/intelligence/contacts/${contactId}/dossier`);
    const mem = data.memory || {};
    const leads = data.leads || [];
    const feedback = data.feedback || [];
    const stats = data.message_stats || {};
    if (syncBtn) {
      if (data.contact && data.contact.platform === "messenger" && data.is_placeholder_name) {
        syncBtn.classList.remove("hidden");
      } else {
        syncBtn.classList.add("hidden");
      }
    }
    const facts = (mem.facts || mem.key_facts || []).slice(0, 5);
    const prices = (mem.quoted_prices || []).slice(0, 5);
    const memHtml = [
      mem.preferred_language ? `<div class="dossier-item"><strong>Language:</strong> ${esc(mem.preferred_language)}</div>` : "",
      prices.length ? `<div class="dossier-item"><strong>Quoted Prices:</strong> ${esc(prices.join(", "))}</div>` : "",
      facts.length ? facts.map((f) => `<div class="dossier-item">&bull; ${esc(f)}</div>`).join("") : '<div class="muted small">No long-term facts recorded yet.</div>',
    ].join("");
    const leadsHtml = leads.length
      ? leads.slice(0, 4).map((l) => `<div class="dossier-item"><strong>${esc(l.lead_type || "lead")}</strong> (${esc(l.status || "new")}) ${l.phone ? `&middot; ${esc(l.phone)}` : ""}<br/><span class="muted">${esc((l.notes || l.product || "").slice(0, 90))}</span></div>`).join("")
      : '<div class="muted small">No appointments or leads captured yet.</div>';
    const fbHtml = feedback.length
      ? feedback.slice(0, 3).map((fb) => `<div class="dossier-item"><strong>${esc(fb.rating || "-")}/5</strong> (${esc(fb.sentiment || "neutral")}) — ${esc((fb.comment || "").slice(0, 80))}</div>`).join("")
      : `<div class="muted small">Messages: ${esc(stats.total || 0)} total (${esc(stats.inbound || 0)} in / ${esc(stats.outbound || 0)} out)</div>`;
    bodyEl.innerHTML = `
      <div class="dossier-grid">
        <div class="dossier-card"><h4>Long-Term Memory</h4>${memHtml}</div>
        <div class="dossier-card"><h4>Leads &amp; Appointments (${leads.length})</h4>${leadsHtml}</div>
        <div class="dossier-card"><h4>Feedback &amp; Activity</h4>${fbHtml}</div>
      </div>`;
  } catch (err) {
    bodyEl.innerHTML = `<div class="muted small">Could not load dossier: ${esc(err.message || "Error")}</div>`;
  }
}

document.getElementById("thread-rename-btn")?.addEventListener("click", () => {
  if (!state.selectedContact) return;
  const bar = document.getElementById("contact-rename-bar");
  const input = document.getElementById("contact-rename-input");
  if (!bar || !input) return;
  input.value = state.selectedContact.display_name || "";
  bar.classList.remove("hidden");
  input.focus();
});

document.getElementById("cancel-contact-rename-btn")?.addEventListener("click", () => {
  document.getElementById("contact-rename-bar")?.classList.add("hidden");
});

document.getElementById("save-contact-rename-btn")?.addEventListener("click", async () => {
  if (!state.selectedContact) return;
  const input = document.getElementById("contact-rename-input");
  const nextName = (input?.value || "").trim();
  if (!nextName) return;
  try {
    const updated = await api(`/api/contacts/${state.selectedContact.id}/name`, {
      method: "PATCH",
      body: JSON.stringify({ display_name: nextName }),
    });
    state.selectedContact = updated;
    document.getElementById("thread-name").textContent = updated.display_name || updated.external_id;
    document.getElementById("contact-rename-bar")?.classList.add("hidden");
    await loadContacts();
    if (typeof showToast === "function") showToast("Customer name updated.");
  } catch (err) {
    if (typeof showToast === "function") showToast(err.message || "Rename failed.", "error");
  }
});

document.getElementById("thread-dossier-btn")?.addEventListener("click", () => {
  if (!state.selectedContact) return;
  const panel = document.getElementById("thread-dossier-panel");
  if (!panel) return;
  const willShow = panel.classList.contains("hidden");
  panel.classList.toggle("hidden");
  if (willShow) loadContactDossier(state.selectedContact.id);
});

document.getElementById("dossier-refresh-btn")?.addEventListener("click", () => {
  if (state.selectedContact) loadContactDossier(state.selectedContact.id);
});

document.getElementById("dossier-sync-fb-btn")?.addEventListener("click", async () => {
  if (!state.selectedContact) return;
  try {
    await api("/api/intelligence/contacts/refresh-fb-names", { method: "POST" });
    await loadContacts();
    await loadThread(state.selectedContact.id);
    await loadContactDossier(state.selectedContact.id);
    if (typeof showToast === "function") showToast("Facebook customer names synced.");
  } catch (err) {
    if (typeof showToast === "function") showToast(err.message || "Sync failed.", "error");
  }
});
