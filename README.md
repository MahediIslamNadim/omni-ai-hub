# OmniAI Hub — Production WhatsApp & Facebook Messenger AI Control Panel

Self-hosted, Docker-free (`venv` + `systemd` + `Nginx`) production web application for Ubuntu VPS to manage AI auto-replies for **WhatsApp Business Cloud API** and **Facebook Page Messenger** from a single browser dashboard.

## Key Production Features
- **Two-Way Telegram Remote Admin Command Center (v2.10.0):** Secure, allowlisted (`telegram_chat_id` only) outbound `getUpdates` command handler (`app/telegram_commands.py`, `scripts/run_v2_automations.py --telegram-commands`) with persisted SQLite `last_update_id` offsets supporting `/status`, `/paused`, `/leads`, `/resume <id>`, `/pause <id>`, `/ai_on`, `/ai_off`, `/digest`, and `/help`—no extra public webhook required.
- **Human-Takeover SLA Watchdog & Stale-Pause Auto-Resume (v2.9.0):** Monitors `ai_paused=1` conversations (`app/sla_monitor.py`, `scripts/run_v2_automations.py --sla-monitor`) to alert Admin on Telegram when an unanswered customer waits past the SLA threshold (default 30m, with per-contact cooldown in `sla_alert_state`), and safely auto-resumes AI when the Admin has already replied and the chat remains idle past the auto-resume window (default 24h).
- **Weekly Executive Growth, Conversion & Satisfaction Report (v2.8.0):** Aggregates a 7-day Week-over-Week Bengali intelligence report (`app/weekly_report.py`, `scripts/run_v2_automations.py --weekly-report`) tracking inbound growth (`↑/↓%`), unique contacts, AI automation %, lead/appointment conversion funnel, average `post_visit_feedback` rating, peak local traffic hour, and automation wins—dispatched idempotently once per ISO week to Telegram (default Friday 21:00 `Asia/Dhaka`).
- **Real-Time Inbound Reply-Loop Closure Hooks (v2.7.0):** Automatically closes the loop inside `app/processor.py` (`app/inbound_hooks.py`) when customers reply to pre-visit appointment reminders (auto-confirming `new -> confirmed` on Bengali/Banglish/English confirmation or tagging reschedule/cancel requests with instant Telegram Admin alerts) or post-visit care check-ins (automatically capturing `1–5` ratings and negative-sentiment Telegram escalations once per completed lead).
- **Post-Visit Care Check-In & Patient Feedback Collector (v2.6.0):** Automatically sends a one-time Bengali post-visit care & Google Maps review check-in 24 hours after an appointment or order is marked `completed` (`app/post_visit_care.py`, `scripts/run_v2_automations.py --post-visit-care`), strictly respecting quiet night hours, Human-Takeover pause, and a 7-day freshness window; parses Bengali/English `1–5` ratings & sentiment into `post_visit_feedback` and alerts Admin on Telegram for negative feedback.
- **Smart Appointment Pre-Visit Reminder & No-Show Prevention (v2.5.0):** Automatically parses Bengali, Banglish, and English visit dates (`আজ`, `আগামীকাল`, `পরশু`, weekdays, `DD/MM/YYYY`, `YYYY-MM-DD`) from captured appointments (`app/appointment_reminders.py`), dispatches idempotent day-before evening and same-day morning Bengali reminders on WhatsApp/Messenger with verified clinic address & Maps link (respecting quiet night hours and Human-Takeover pause), and sends a once-per-morning Today's Appointments Roster to Telegram via `scripts/run_v2_automations.py --appointment-reminders`.
- **Proactive VPS Ops Watchdog & SQLite Auto-Maintenance (v2.4.0):** Runs inside the 10-minute `systemd` timer (`app/ops_watchdog.py`, `scripts/run_v2_automations.py --ops-watchdog`) to execute online `PRAGMA quick_check` and passive WAL checkpoints (`PRAGMA wal_checkpoint(PASSIVE)`), monitor VPS free disk space, verify daily backup freshness, detect 60-minute outbound delivery failure spikes, and send cooldown-deduplicated Bengali Telegram incident & recovery alerts.
- **Automatic Failed-Outbound Delivery Recovery Queue (v2.3.0):** Automatically retries transient WhatsApp and Messenger delivery failures with exponential backoff (2m → 10m → 30m, max 3 attempts) inside `scripts/run_v2_automations.py` (`app/retry_queue.py`), while safely skipping stale messages (> 2h), superseded chats, Human-Takeover paused contacts, and permanent OAuth/401 errors.
- **Per-Contact Anti-Spam Flood Circuit Breaker & Bot-Loop Guard (v2.2.0):** Protects LLM and WhatsApp quotas by detecting bot-to-bot away-message loops, blocking repeated identical spam floods, enforcing configurable per-contact 5-minute burst and hourly AI reply caps with single polite Bengali cooldown notices (`app/abuse_guard.py`), suppressing duplicate back-to-back AI reply echoes, and auto-enabling `omni-ai-hub-followup.timer` in `deploy/install_ubuntu.sh`.
- **Autonomous Follow-Up Daemon & Daily Bengali Executive Digest on Telegram (v2.1.0):** Docker-free 10-minute `systemd` timer (`deploy/omni-ai-hub-followup.timer`, `scripts/run_v2_automations.py`) that continuously syncs Admin self-learning memory, dispatches due Warm/Hot follow-ups (respecting quiet night hours), and sends an idempotent once-per-evening Bengali business digest to Telegram (`app/daily_digest.py`) covering inbound traffic, AI vs. Admin replies, captured bookings/leads, guardrail saves, and handoff/failure alerts.
- **OmniAI Hub v2.0 World-Class Autonomous Suite (v2.0.0):** 5-pillar production upgrade adding (1) AI Price, Verified Location (Katkhal, Mithamain, Kishoreganj) & Medical Safety Guardrail (`app/reply_guardrail.py`), (2) Autonomous Smart Follow-Up Scheduler & Hot/Warm/Cold Lead Scoring with quiet-night protection (`app/followup_engine.py`), (3) Verified Google Maps Location & Rich Media Auto-Reply enrichment (`app/media_replies.py`), (4) WhatsApp QR Bridge Multimodal Voice Note/Image forwarding & Telegram Disconnect Watchdog (`wa_qr_bridge/server.js`, `app/whatsapp_qr_bridge.py`), and (5) Customer Intelligence & Self-Learning Control Panel (`/intelligence`, `app/intelligence_hub.py`).
- **Self-Improving 3-Tier Adaptive Memory & Admin Reply Learning (v1.35.0):** Automatically traces every Admin/Human reply (from Web UI Inbox or WhatsApp QR Bridge phone replies) to lock Admin-quoted prices, discounts, and appointment commitments per customer in SQLite (`contact_long_term_memory`), builds a day-by-day evolving global Admin Q&A knowledge bank (`admin_learned_patterns`), profiles the Admin's real Bengali/Banglish communication style, and expands per-chat context up to 100 deep messages (20 verbatim + compressed summary + lifetime takeaways).
- **Per-Contact Long-Term Conversation Memory & Real Contact Names (v1.34.0):** Isolated per-customer memory dossier injected into every AI reply (deep 60-message history with rolling older-turn compression beyond the verbatim window, auto-extracted Bengali/English customer facts, captured leads/orders, staff CRM tags & internal notes, conversation stage tracking, language mirroring, and anti-repetition guardrails), plus automatic real Facebook account name lookup via Meta Graph API (with negative TTL caching) and clean formatted WhatsApp phone fallback when a sender has no display name.
- **Clinic Appointment Capture, Medical-Urgent Handoff & Safe API Key UX (v1.17.0):** Dedicated post-op/medical urgent auto-handoff detection, Bengali/Banglish appointment & serial booking extraction (child age + preferred date), 1-click clinic starter template (`POST /api/templates/clinic-preset`), updated `gemini-3.5-flash-lite` default preset, list-JSON error sanitization, and placeholder-only secret inputs that prevent masked bullet (`••••••••`) paste corruption.
- **Quick LLM Provider Presets, Auto-URL Normalization & Parallel Health Check (v1.16.0):** One-click provider presets (Google Gemini AI Studio, Groq, OpenRouter, DeepSeek, OpenAI, Custom/FreeLLMAPI) in Automation & Models, automatic endpoint normalization (fixing common Gemini `/v1beta` vs `/v1beta/openai` 404 mistakes), clean HTML/JSON error diagnostics, and a 1-click **Check All Models** parallel health check in **Model Test Chat** (`/api/llm/presets`, `/api/llm/health-check`).
- **Zero-SSH Configuration:** Manage System Prompt, Knowledge Base, LLM endpoints (`freellmapi`, Gemini OpenAI-compatible API, OpenAI, Groq), and Meta tokens directly in the Web UI.
- **Facebook Post Comment-to-DM Automation:** Handles Meta Page `feed` comment webhooks with a Web UI **Comment-to-DM** keyword rule manager (post-specific or all-posts rules, `{name}` templates, duplicate protection), automatically posting a public comment reply and sending a private Messenger DM.
- **Auto Human Handoff & Telegram Alerts:** Automatically detects angry complaints, refund/damage disputes, human-agent requests, or custom keywords in Bengali, Banglish, and English—immediately pauses AI for that customer, sends a polite acknowledgment, and pushes an instant **Telegram Bot** alert (also alerts on every newly captured order).
- **Smart Order & Lead Capture:** Automatically extracts customer name, Bangladesh/international phone number (including Bengali digits), address, and product/service from Bengali, Banglish, and English chats into SQLite, with a dedicated **Orders & Leads** dashboard tab, inline status management (`new`, `confirmed`, `completed`, `cancelled`), and UTF-8 Excel-ready **CSV Export**.
- **Smart Model Routing (Quota Saver: Text vs Vision / Audio-Whisper / Video):** Saves free AI model quotas by routing text replies to your fast primary Text Model, photos to a dedicated Vision Model, voice notes either through Whisper Speech-to-Text (`/audio/transcriptions` -> Text Model with KB matching on the transcript) or a direct Audio LLM, and short WhatsApp/Messenger video clips to a dedicated Video Model—with automatic failover to Primary/Fallback LLM if any media model hits quota or fails.
- **Voice Note, Image & Video (Multimodal) Support:** Automatically downloads incoming WhatsApp (Meta Media API) and Messenger images, voice notes, and short video clips (with separate configurable MB size limits) and passes them to multimodal LLMs (`image_url`, `input_audio`, `video_url`).
- **Multi-LLM Auto-Fallback:** Configure a secondary backup OpenAI-compatible LLM endpoint (with Fernet-encrypted API key and per-request timeout `3–60s`) so if your primary endpoint (e.g., `freellmapi`) times out or returns 429/5xx, OmniAI Hub seamlessly fails over to the backup model and logs an audit entry.
- **Message Debouncing (Burst Merger):** Configurable per-contact debounce buffer (default `4s`, adjustable `0–30s` in Web UI) merges rapid back-to-back customer messages (including photo + follow-up text) into a single cohesive AI reply—saving both WhatsApp's 1,000 monthly free service replies and LLM tokens.
- **Security Built In:** `scrypt` admin password hashing, HMAC-signed HTTP-only session cookies, Fernet encryption-at-rest for all API tokens in SQLite WAL, and strict Meta `X-Hub-Signature-256` webhook payload validation.
- **Async Non-Blocking Webhooks:** Returns `200 OK` to Meta immediately (< 50ms) and processes AI replies in background tasks with automatic message deduplication.
- **CSV & PDF Catalog Import:** Bulk-upload `.csv` price lists or `.pdf` product catalogs/brochures directly from the **Knowledge Base** tab (with UTF-8 BOM CSV template download, automatic chunking/keyword extraction, and duplicate title protection).
- **Business Hours & Office Time Scheduling:** Configure timezone (default `Asia/Dhaka`), working days, and open/close hours (including overnight shifts) with 3 AI modes: **Office Hours Only** (sends customizable off-hours away message when closed), **After-Hours AI Only** (human staff handle office hours, AI takes over at night/weekends), and **24/7 AI + Off-Hours Notice**.
- **Real-Time WebSocket Unified Inbox & Alerts:** Instant live message streaming over authenticated WebSockets (`/ws/inbox`, with Nginx WSS proxy support), live connection status indicator, unread badges, and toggleable Web Audio sound/visual notifications for new messages, human handoffs, and captured orders—replacing polling.
- **Staff Accounts (RBAC: Admin vs Agent):** Create dedicated `Agent` accounts for support staff with scoped access to Unified Inbox, Orders & Leads, and read-only Knowledge Base, while keeping API tokens, LLM settings, Comment-to-DM rules, staff management, and backups strictly `Admin`-only.
- **Automated Daily SQLite Backups & Dashboard Download:** WAL-safe online snapshots (`sqlite3.Connection.backup()` + `.db.gz` compression, configurable retention pruning) runnable from the **Team & Backups** dashboard tab with 1-click download, plus automated Ubuntu `systemd` daily timer (`omni-ai-hub-backup.timer` at `03:00`).
- **WhatsApp Quota Guard:** Tracks monthly WhatsApp service replies against Meta's 1,000 free monthly service replies tier (with optional hard cap).

## Ubuntu VPS Deployment (No Docker)

1. **Clone the repository** onto your Ubuntu VPS:
   ```bash
   git clone https://github.com/MahediIslamNadim/omni-ai-hub.git ~/omni-ai-hub
   cd ~/omni-ai-hub
   ```

2. **Point a subdomain DNS `A` record** (e.g., `ai.yourdomain.com`) to your VPS IPv4 address.

3. **Run the production installer** (creates `venv`, installs dependencies, enables `systemd` service, and configures `Nginx`):
   ```bash
   sudo bash deploy/install_ubuntu.sh ai.yourdomain.com
   ```

4. **Enable HTTPS SSL** (mandatory for Meta Webhooks):
   ```bash
   sudo certbot --nginx -d ai.yourdomain.com
   ```

5. **Open `https://ai.yourdomain.com`** in your browser:
   - Create your admin username and password (First-Run Setup).
   - Go to **AI & Prompt Studio** -> enter your primary `freellmapi` URL (e.g., `http://127.0.0.1:8000/v1`) and optionally enable a Secondary / Fallback LLM (e.g., Gemini OpenAI-compatible API `https://generativelanguage.googleapis.com/v1beta/openai/` or Groq), Multimodal Image/Voice Note handling, and Smart Order & Lead Capture -> click **Run Live Test**.
   - Go to **Knowledge Base** -> add your business services, prices, and FAQs.
   - Go to **Orders & Leads** -> track auto-captured customer orders/leads, update statuses, or export to CSV.
   - Go to **Comment-to-DM** -> add keyword rules for Facebook post comments (subscribe to the `feed` webhook field in Meta Developer Portal) to auto-reply publicly and send private Messenger DMs.
   - Go to **Meta Channels** -> copy the **Callback URL** and **Verify Token**, paste them into Meta Developer Portal (WhatsApp & Messenger Webhooks), save your App Secret, Phone Number ID, Page ID, and Access Tokens, and optionally configure your **Telegram Bot Token + Chat ID** for instant handoff and new order alerts.

## Useful Service Commands
```bash
sudo systemctl status omni-ai-hub
sudo journalctl -u omni-ai-hub -f
sudo systemctl restart omni-ai-hub
```

## Running Automated Tests
```bash
venv/bin/pytest -v
```

### Production Security & Session Hardening (v1.11.0)
- **Login Brute-Force Protection (`app/rate_limiter.py`)**: Memory-bounded sliding-window lockout per `(IP, username)` and per IP (`OMNI_LOGIN_MAX_FAILURES=5`, `OMNI_LOGIN_LOCKOUT_SECONDS=300`) returning HTTP `429` with `Retry-After` and trusting `X-Forwarded-For` / `X-Real-IP` only from loopback reverse proxies (Nginx).
- **Server-Side Session Revocation & Versioning**: Logout immediately revokes the session `jti` in SQLite (`revoked_tokens`), while password resets, role changes, deactivation, or Admin **Sign Out All** (`POST /api/users/{id}/revoke-sessions`) bump `session_version` to invalidate all active cookies across devices.
- **Webhook DoS & Payload Size Guards**: Per-IP webhook rate limiting (`OMNI_WEBHOOK_RATE_LIMIT=180`/min) and request body size cap (`OMNI_MAX_WEBHOOK_BODY_BYTES=2097152`, 2 MB) returning `429` / `413` before JSON parsing.
- **HTTP Security Headers & Audit Panel**: Automatic `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, `Cache-Control: no-store` on `/api/*`, optional `HSTS` when `OMNI_COOKIE_SECURE=true`, plus a live **Security & Session Hardening** panel in **Team & Backups** (`GET /api/security/status`).

### Saved Quick Replies, Contact CRM Tags & SQLite WAL Tuning (v1.12.0)
- **Saved Quick Replies (`/shortcut` Canned Responses)**: Reusable reply templates with `{name}` personalization, usage count sorting, live `/shortcut` filtering inside the Unified Inbox reply bar, and Admin-only CRUD (`GET/POST/PUT/DELETE /api/canned-replies`, `POST /api/canned-replies/{id}/use`).
- **Contact CRM Tags**: Tag customers directly in the Unified Inbox (e.g., `vip, pending, repeat`) with case-insensitive deduplication, exact tag filtering (`GET /api/contacts?tag=...`), and tag search (`PATCH /api/contacts/{id}/tags`).
- **SQLite WAL Performance Tuning**: Enabled `PRAGMA synchronous=NORMAL;` alongside WAL mode and added composite/ordering indexes (`idx_contacts_last_msg`, `idx_webhook_logs_event_id`) for faster inbox and audit log queries on low-cost VPS SSDs.

### LLM Telemetry, Multi-Day Analytics & Full-Pipeline AI Simulator (v1.13.0)
- **LLM Usage & Failover Telemetry (`llm_usage_logs`)**: Automatically logs every live, fallback, error, and simulator LLM call in SQLite with route (`text`, `vision`, `audio_stt`, `audio_direct`, `video`), provider (`primary`/`fallback`/`error`), model name, token usage, latency (ms), and fallback/error reasons.
- **Multi-Day Analytics Dashboard & CSV Export**: Overview tab now displays a 7/14/30-day **Analytics & LLM Telemetry** panel (`GET /api/analytics/summary?days=7`) with zero-filled daily Inbound vs. AI Replies bar charts, per-route & per-model breakdown tables, fallback rate, and Admin-only formula-safe CSV export (`GET /api/analytics/export.csv`).
- **Full-Pipeline AI Simulator (`POST /api/ai/simulate`)**: Upgraded the AI & Prompt Studio tester to evaluate Business Hours, Auto-Handoff detection, Smart Lead/Order extraction, Knowledge Base matching, and optional live LLM generation (plus a zero-cost **Dry-Run Rules** mode) without calling Meta Graph API or writing contacts/messages/leads to SQLite.

### Failed Message Recovery, Internal CRM Notes, Chat Export & DB Maintenance (v1.14.0)
- **1-Click Failed Message Retry (`GET /api/messages/failed`, `POST /api/messages/{id}/retry`)**: Any outbound WhatsApp or Messenger message that fails due to temporary Meta API errors now displays an inline **Retry Send** button in the Unified Inbox, re-dispatching the exact message, updating its status to `sent`, and broadcasting a real-time `message_updated` WebSocket event.
- **Internal Staff CRM Notes & Chat Transcript Export (`PATCH /api/contacts/{id}/notes`, `GET /api/contacts/{id}/export`)**: Save private staff-only notes per customer inside the Unified Inbox (with automatic schema migration for existing VPS databases) and download complete customer conversation transcripts as `.txt` or `.json`.
- **SQLite Storage & Retention Maintenance (`GET /api/maintenance/status`, `POST /api/maintenance/cleanup`)**: Admin-only maintenance panel in **Team & Backups** showing live SQLite + WAL disk usage and per-table row counts, with safe age-based pruning for `webhook_logs` and `llm_usage_logs`, expired `revoked_tokens` cleanup, and `PRAGMA wal_checkpoint(TRUNCATE)`.

### Meta App Compliance URLs & Live Messenger Diagnostics (v1.33.0)
- **Built-in Public Compliance Pages (`GET /privacy`, `GET /data-deletion`)**: Zero-auth, XSS-safe public Privacy Policy and User Data Deletion Instructions pages ready to paste directly into Meta App Settings -> Basic so your Meta App can be published to Live mode without external hosting.
- **Official Meta Data Deletion Callback (`POST /data-deletion`)**: Verifies Meta `signed_request` payloads using constant-time HMAC-SHA256 (`meta_app_secret`), logs requests in `webhook_logs`, and returns `{url, confirmation_code}` per Meta Platform Terms.
- **Live Meta Diagnostics & One-Click Page Subscribe (`GET /api/meta/diagnostics`, `POST /api/meta/messenger/subscribe`)**: Admin-only readiness checker (verifies AI master toggle, HMAC secret, Messenger/WhatsApp credentials, recent webhook activity, and live Graph API `/{page_id}/subscribed_apps`) plus a 1-click button in **Meta Channels** to subscribe your Facebook Page to `messages` & `messaging_postbacks` directly via Graph API.
