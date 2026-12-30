/**
 * Docker-free WhatsApp Linked-Device (QR Code) Bridge for OmniAI Hub.
 *
 * Keeps your mobile WhatsApp app + direct voice/video calls active on the same number
 * while forwarding incoming chats to OmniAI Hub for AI auto-replies and detecting
 * manual phone replies (from_me=true) to auto-pause AI for that contact.
 */

const fs = require("fs");
const path = require("path");
const express = require("express");
const pino = require("pino");
const QRCode = require("qrcode");
const {
  default: makeWASocket,
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} = require("@whiskeysockets/baileys");

const PORT = parseInt(process.env.WA_BRIDGE_PORT || "3010", 10);
const HOST = process.env.WA_BRIDGE_HOST || "127.0.0.1";
const OMNI_WEBHOOK_URL =
  process.env.OMNI_WEBHOOK_URL || "http://127.0.0.1:8080/api/whatsapp-qr/webhook";
const BRIDGE_SECRET = (process.env.WA_BRIDGE_SECRET || "").trim();
const AUTH_DIR = path.resolve(process.env.WA_AUTH_DIR || path.join(__dirname, "auth_info"));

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
      const code = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = code === DisconnectReason.loggedOut;
      state = {
        connected: false,
        status: loggedOut ? "logged_out" : "reconnecting",
        phone: "",
        qr_data_url: "",
        updated_at: new Date().toISOString(),
      };
      if (loggedOut) {
        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
      }
      setTimeout(() => startSocket().catch(console.error), 3000);
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (type !== "notify") return;
    for (const msg of messages || []) {
      const jid = msg.key?.remoteJid || "";
      if (!jid || jid.endsWith("@g.us") || jid === "status@broadcast") continue;
      const msgId = msg.key?.id || "";
      if (sentByBotIds.has(msgId)) continue;

      const { text, media_type } = extractTextAndMedia(msg);
      if (!text && !media_type) continue;

      await forwardToOmniHub({
        from: jid,
        push_name: msg.pushName || "",
        text,
        media_type,
        message_id: msgId,
        from_me: Boolean(msg.key?.fromMe),
      });
    }
  });
}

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
  const jid = `${digits}@s.whatsapp.net`;
  try {
    await sock.sendPresenceUpdate("composing", jid);
    const sent = await sock.sendMessage(jid, { text: String(text) });
    const msgId = sent?.key?.id || "";
    rememberBotMessageId(msgId);
    res.json({ ok: true, message_id: msgId });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.post("/logout", authMiddleware, async (_req, res) => {
  try {
    if (sock) {
      await sock.logout().catch(() => {});
    }
    fs.rmSync(AUTH_DIR, { recursive: true, force: true });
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
