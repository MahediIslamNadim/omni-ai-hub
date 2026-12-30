/**
 * Docker-free WhatsApp Linked-Device (QR Code) Bridge for OmniAI Hub.
 *
 * Keeps your mobile WhatsApp app + direct voice/video calls active on the same number
 * while forwarding incoming chats to OmniAI Hub for AI auto-replies and detecting
 * manual phone replies (from_me=true) to auto-pause AI for that contact.
 *
 * Supports both standard @s.whatsapp.net JIDs and modern WhatsApp @lid JIDs.
 */

const fs = require("fs");
const path = require("path");
const express = require("express");
const pino = require("pino");
const QRCode = require("qrcode");
const {
  default: makeWASocket,
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} = require("@whiskeysockets/baileys");

const PORT = parseInt(process.env.WA_BRIDGE_PORT || "3010", 10);
const HOST = process.env.WA_BRIDGE_HOST || "127.0.0.1";
const OMNI_WEBHOOK_URL =
  process.env.OMNI_WEBHOOK_URL || "http://127.0.0.1:8080/api/whatsapp-qr/webhook";
const BRIDGE_SECRET = (process.env.WA_BRIDGE_SECRET || "").trim();
const AUTH_DIR = path.resolve(process.env.WA_AUTH_DIR || path.join(__dirname, "auth_info"));
const JID_MAP_FILE = path.join(AUTH_DIR, "jid_map.json");

const app = express();
app.use(express.json({ limit: "2mb" }));

let sock = null;
let state = {
  connected: false,
  status: "starting",
  phone: "",
  qr_data_url: "",
  updated_at: new Date().toISOString(),
};
const sentByBotIds = new Set();
let jidMap = {};

function loadJidMap() {
  try {
    if (fs.existsSync(JID_MAP_FILE)) {
      jidMap = JSON.parse(fs.readFileSync(JID_MAP_FILE, "utf8")) || {};
    }
  } catch (_) {
    jidMap = {};
  }
}

function rememberJid(rawJid) {
  if (!rawJid || !rawJid.includes("@")) return;
  const digits = rawJid.split("@")[0].split(":")[0].replace(/\D/g, "");
  if (!digits) return;
  if (jidMap[digits] !== rawJid) {
    jidMap[digits] = rawJid;
    try {
      fs.mkdirSync(AUTH_DIR, { recursive: true });
      fs.writeFileSync(JID_MAP_FILE, JSON.stringify(jidMap), "utf8");
    } catch (_) {}
  }
}

function resolveTargetJid(to) {
  const raw = String(to || "").trim();
  if (raw.includes("@")) return raw;
  const digits = raw.replace(/\D/g, "");
  if (!digits) return "";
  if (jidMap[digits]) return jidMap[digits];
  return `${digits}@s.whatsapp.net`;
}

function rememberBotMessageId(id) {
  if (!id) return;
  sentByBotIds.add(id);
  if (sentByBotIds.size > 500) {
    const first = sentByBotIds.values().next().value;
    sentByBotIds.delete(first);
  }
}

function authMiddleware(req, res, next) {
  if (!BRIDGE_SECRET) return next();
  const provided = (req.headers["x-bridge-secret"] || "").toString().trim();
  if (provided !== BRIDGE_SECRET) {
    return res.status(401).json({ ok: false, error: "Unauthorized bridge request" });
  }
  return next();
}

function extractTextAndMedia(msg) {
  const m = msg.message || {};
  const text =
    m.conversation ||
    m.extendedTextMessage?.text ||
    m.imageMessage?.caption ||
    m.videoMessage?.caption ||
    m.documentMessage?.caption ||
    "";
  let media_type = "";
  if (m.imageMessage) media_type = "image";
  else if (m.audioMessage) media_type = "audio";
  else if (m.videoMessage) media_type = "video";
  else if (m.documentMessage) media_type = "document";
  return { text: String(text || "").trim(), media_type };
}

async function forwardToOmniHub(payload) {
  try {
    const headers = { "Content-Type": "application/json" };
    if (BRIDGE_SECRET) headers["X-Bridge-Secret"] = BRIDGE_SECRET;
    await fetch(OMNI_WEBHOOK_URL, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });
  } catch (err) {
    console.error("[wa-qr-bridge] Failed forwarding to OmniAI Hub:", err.message);
  }
}

async function startSocket() {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  loadJidMap();
  const { state: authState, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  sock = makeWASocket({
    version,
    auth: authState,
    logger: pino({ level: "silent" }),
    browser: ["OmniAI Hub", "Chrome", "1.0.0"],
    syncFullHistory: false,
  });

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", async (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      try {
        const dataUrl = await QRCode.toDataURL(qr, { width: 320, margin: 2 });
        state = {
          connected: false,
          status: "qr_ready",
          phone: "",
          qr_data_url: dataUrl,
          updated_at: new Date().toISOString(),
        };
      } catch (e) {
        console.error("[wa-qr-bridge] QR render error:", e.message);
      }
    }
    if (connection === "open") {
      const meId = sock.user?.id || "";
      const phone = meId.split(":")[0].split("@")[0];
      state = {
        connected: true,
        status: "connected",
        phone,
        qr_data_url: "",
        updated_at: new Date().toISOString(),
      };
      console.log(`[wa-qr-bridge] Connected to WhatsApp (${phone})`);
    } else if (connection === "close") {
      const wasConnected = Boolean(state.connected);
      const prevPhone = state.phone || "";
      const code = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = code === DisconnectReason.loggedOut;
      const nextStatus = loggedOut ? "logged_out" : "reconnecting";
      state = {
        connected: false,
        status: nextStatus,
        phone: "",
        qr_data_url: "",
        updated_at: new Date().toISOString(),
      };
      if (wasConnected || loggedOut) {
        forwardToOmniHub({
          event: "connection_status",
          connected: false,
          status: nextStatus,
          phone: prevPhone,
          reason: String(lastDisconnect?.error?.message || `disconnect_code_${code || "unknown"}`),
        }).catch(() => {});
      }
      if (loggedOut) {
        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
      }
      setTimeout(() => startSocket().catch(console.error), 3000);
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (type !== "notify") return;
    for (const msg of messages || []) {
      const rawJid = msg.key?.remoteJid || "";
      if (!rawJid || rawJid.endsWith("@g.us") || rawJid === "status@broadcast") continue;
      const msgId = msg.key?.id || "";
      if (sentByBotIds.has(msgId)) continue;

      // Prefer phone-number JID if Baileys provides remoteJidAlt, otherwise remember exact @lid/@s.whatsapp.net JID
      const preferredJid =
        msg.key?.remoteJidAlt && msg.key.remoteJidAlt.endsWith("@s.whatsapp.net")
          ? msg.key.remoteJidAlt
          : rawJid;
      rememberJid(preferredJid);
      if (rawJid !== preferredJid) rememberJid(rawJid);

      const { text, media_type } = extractTextAndMedia(msg);
      if (!text && !media_type) continue;

      let media_base64 = "";
      let media_mime = "";
      const isFromMe = Boolean(msg.key?.fromMe);
      if (!isFromMe && (media_type === "image" || media_type === "audio")) {
        try {
          const buf = await downloadMediaMessage(msg, "buffer", {});
          if (buf && buf.length > 0 && buf.length <= 6 * 1024 * 1024) {
            media_base64 = buf.toString("base64");
            const inner = msg.message?.ephemeralMessage?.message || msg.message?.viewOnceMessage?.message || msg.message || {};
            media_mime =
              media_type === "image"
                ? (inner.imageMessage?.mimetype || "image/jpeg")
                : (inner.audioMessage?.mimetype || "audio/ogg");
          }
        } catch (err) {
          console.warn("[wa-qr-bridge] Media download skipped:", err.message);
        }
      }

      await forwardToOmniHub({
        from: preferredJid,
        push_name: msg.pushName || "",
        text,
        media_type,
        media_base64,
        media_mime,
        message_id: msgId,
        from_me: isFromMe,
      });
    }
  });
}

function renderQrHtmlPage() {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>WhatsApp QR Link — OmniAI Hub</title>
  <style>
    body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0b141a; color:#e9edef; display:flex; align-items:center; justify-content:center; min-height:100vh; padding:16px; }
    .card { background:#111b21; border:1px solid #222e35; border-radius:16px; padding:28px; max-width:420px; width:100%; text-align:center; box-shadow:0 12px 32px rgba(0,0,0,.4); }
    h1 { margin:0 0 8px; font-size:1.3rem; color:#25d366; }
    .status { font-size:.95rem; margin:10px 0 18px; color:#aebac1; }
    .qr-box { background:#fff; padding:14px; border-radius:12px; display:inline-block; margin:8px 0 14px; }
    .qr-box img { width:260px; height:260px; display:block; }
    .hidden { display:none; }
    .badge { display:inline-block; padding:6px 14px; border-radius:999px; font-size:.85rem; font-weight:600; background:#1f2c34; color:#25d366; }
    .hint { font-size:.82rem; color:#8696a0; line-height:1.5; margin-top:10px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>WhatsApp QR Link</h1>
    <div id="badge" class="badge">Connecting...</div>
    <div id="status" class="status">Loading live WhatsApp QR code...</div>
    <div id="qr-wrap" class="qr-box hidden"><img id="qr-img" alt="WhatsApp QR Code" /></div>
    <div class="hint">Open WhatsApp on your phone &rarr; <b>Linked Devices</b> &rarr; <b>Link a Device</b> &rarr; Scan QR.<br/>Auto-refreshes every 4 seconds.</div>
  </div>
  <script>
    async function poll() {
      try {
        const r = await fetch('/status');
        const d = await r.json();
        const badge = document.getElementById('badge');
        const status = document.getElementById('status');
        const wrap = document.getElementById('qr-wrap');
        const img = document.getElementById('qr-img');
        if (d.connected) {
          badge.textContent = 'Connected';
          status.textContent = 'Linked phone: ' + (d.phone || 'Active') + ' (AI + Calls Ready)';
          wrap.classList.add('hidden');
        } else if (d.qr_data_url) {
          badge.textContent = 'Scan QR Code';
          status.textContent = 'Scan this QR code from your WhatsApp mobile app';
          img.src = d.qr_data_url;
          wrap.classList.remove('hidden');
        } else {
          badge.textContent = d.status || 'Starting';
          status.textContent = 'Generating QR code... please wait a few seconds.';
          wrap.classList.add('hidden');
        }
      } catch (e) {
        document.getElementById('status').textContent = 'Bridge connection error: ' + e.message;
      }
    }
    poll();
    setInterval(poll, 4000);
  </script>
</body>
</html>`;
}

app.get(["/", "/qr"], (_req, res) => {
  res.setHeader("Content-Type", "text/html; charset=utf-8");
  res.send(renderQrHtmlPage());
});

app.get("/status", authMiddleware, (_req, res) => {
  res.json({ ok: true, ...state });
});

app.post("/send", authMiddleware, async (req, res) => {
  const { to, text } = req.body || {};
  if (!sock || !state.connected) {
    return res.status(503).json({ ok: false, error: "WhatsApp QR bridge is not connected" });
  }
  const digits = String(to || "").replace(/\D/g, "");
  if (!digits || !text) {
    return res.status(400).json({ ok: false, error: "Missing 'to' or 'text'" });
  }
  const jid = resolveTargetJid(to);
  try {
    await sock.sendPresenceUpdate("composing", jid).catch(() => {});
    let sent;
    try {
      sent = await sock.sendMessage(jid, { text: String(text) });
    } catch (firstErr) {
      // Fallback for WhatsApp @lid JIDs when stored contact_id is a LID numeric ID
      if (jid.endsWith("@s.whatsapp.net")) {
        const lidJid = `${digits}@lid`;
        sent = await sock.sendMessage(lidJid, { text: String(text) });
        rememberJid(lidJid);
      } else {
        throw firstErr;
      }
    }
    const msgId = sent?.key?.id || "";
    rememberBotMessageId(msgId);
    res.json({ ok: true, message_id: msgId });
  } catch (err) {
    console.error("[wa-qr-bridge] Send error for", jid, ":", err.message);
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.post("/logout", authMiddleware, async (_req, res) => {
  try {
    if (sock) {
      await sock.logout().catch(() => {});
    }
    fs.rmSync(AUTH_DIR, { recursive: true, force: true });
    jidMap = {};
    state = {
      connected: false,
      status: "logged_out",
      phone: "",
      qr_data_url: "",
      updated_at: new Date().toISOString(),
    };
    setTimeout(() => startSocket().catch(console.error), 1500);
    res.json({ ok: true });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.listen(PORT, HOST, () => {
  console.log(`[wa-qr-bridge] Listening on http://${HOST}:${PORT}`);
  startSocket().catch((err) => console.error("[wa-qr-bridge] Startup error:", err));
});
