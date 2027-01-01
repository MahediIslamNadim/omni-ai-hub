"""Production Health Doctor & Pre-Flight Readiness Engine (v2.26.0).

Runs fast, read-only operational diagnostics across SQLite integrity, disk
capacity, security posture, AI/LLM & Knowledge Base readiness, WhatsApp QR
Bridge / Meta Cloud API / Messenger / Telegram channels, and recent delivery
health — without ever exposing raw API keys, tokens, or secrets.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import httpx

from app import __version__
from app.config import BASE_DIR, COOKIE_SECURE, SECRET_FILE
from app import auth_audit, backup_manager, db_maintenance, delivery_dlq_audit, handoff, handoff_backlog_audit, kb_auditor, lead_sla_audit, llm_telemetry, log_shield, model_registry, prompt_shield, quota_guard, reply_cache, reply_guardrail, security, vps_hardening, webhook_telemetry
from app.database import Database, utc_now


def _check(
    check_id: str,
    category: str,
    title: str,
    status: str,
    detail: str,
    fix_hint: str = "",
) -> dict[str, str]:
    return {
        "id": check_id,
        "category": category,
        "title": title,
        "status": status,  # "ok" | "warn" | "fail"
        "detail": detail,
        "fix_hint": fix_hint,
    }


def _probe_wa_qr_bridge(
    bridge_url: str,
    bridge_secret: str = "",
    timeout: float = 2.0,
) -> dict[str, Any]:
    """Probe the local Node.js WhatsApp QR Bridge /status endpoint safely."""
    url = (bridge_url or "http://127.0.0.1:3010").rstrip("/") + "/status"
    headers: dict[str, str] = {}
    if bridge_secret:
        headers["X-Bridge-Secret"] = bridge_secret
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers=headers)
        if resp.status_code == 200:
            data = resp.json() if resp.content else {}
            return {"reachable": True, "http_status": 200, "data": data}
        return {
            "reachable": True,
            "http_status": resp.status_code,
            "data": {},
            "error": f"HTTP {resp.status_code}",
        }
    except Exception as exc:
        return {
            "reachable": False,
            "http_status": 0,
            "data": {},
            "error": type(exc).__name__,
        }


def run_production_doctor(
    db: Database,
    *,
    probe_bridge: bool = True,
    bridge_timeout: float = 2.0,
) -> dict[str, Any]:
    """Execute full pre-flight production readiness diagnostics."""
    checks: list[dict[str, str]] = []
    settings = db.get_all_settings(masked=False)

    # ------------------------------------------------------------------
    # 1. Database & Disk Integrity
    # ------------------------------------------------------------------
    try:
        with db.connect() as conn:
            journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
            quick_check = str(conn.execute("PRAGMA quick_check;").fetchone()[0]).lower()
            admin_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM admin_users WHERE role = 'admin' AND is_active = 1"
                ).fetchone()[0]
            )
            kb_count = int(
                conn.execute("SELECT COUNT(*) FROM knowledge_base").fetchone()[0]
            )
            paused_count = int(
                conn.execute("SELECT COUNT(*) FROM contacts WHERE ai_paused = 1").fetchone()[0]
            )
            failed_24h = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM messages
                    WHERE direction = 'outbound'
                      AND status = 'failed'
                      AND created_at >= datetime('now', '-24 hours')
                    """
                ).fetchone()[0]
            )
        db_size_mb = (
            round(db.db_path.stat().st_size / (1024 * 1024), 2)
            if db.db_path.exists()
            else 0.0
        )
        if quick_check == "ok" and journal_mode == "wal":
            checks.append(
                _check(
                    "db_integrity",
                    "database",
                    "SQLite Database & WAL Mode",
                    "ok",
                    f"Integrity OK, WAL mode active ({db_size_mb} MB).",
                )
            )
        elif quick_check == "ok":
            checks.append(
                _check(
                    "db_integrity",
                    "database",
                    "SQLite Database & WAL Mode",
                    "warn",
                    f"Integrity OK, but journal_mode is '{journal_mode}' instead of WAL ({db_size_mb} MB).",
                    "Restart omni-ai-hub so Database.init_schema() re-enables WAL mode.",
                )
            )
        else:
            checks.append(
                _check(
                    "db_integrity",
                    "database",
                    "SQLite Database & WAL Mode",
                    "fail",
                    f"SQLite quick_check reported: {quick_check}",
                    "Restore from latest backup in Team & Backups before continuing.",
                )
            )
    except Exception as exc:
        admin_count = 0
        kb_count = 0
        paused_count = 0
        failed_24h = 0
        checks.append(
            _check(
                "db_integrity",
                "database",
                "SQLite Database & WAL Mode",
                "fail",
                f"Database query error: {type(exc).__name__}",
                "Verify file permissions on data/omni_ai_hub.db and restart the service.",
            )
        )

    # Free disk space check
    try:
        disk_target = db.db_path.parent if db.db_path.parent.exists() else Path(".")
        usage = shutil.disk_usage(disk_target)
        free_gb = round(usage.free / (1024 ** 3), 2)
        if free_gb < 0.5:
            checks.append(
                _check(
                    "disk_space",
                    "database",
                    "VPS Disk Capacity",
                    "fail",
                    f"Critically low free disk space: {free_gb} GB remaining.",
                    "Prune old backups or logs immediately to prevent SQLite write corruption.",
                )
            )
        elif free_gb < 2.0:
            checks.append(
                _check(
                    "disk_space",
                    "database",
                    "VPS Disk Capacity",
                    "warn",
                    f"Low free disk space: {free_gb} GB remaining.",
                    "Run DB Maintenance cleanup in Team & Backups or expand VPS storage.",
                )
            )
        else:
            checks.append(
                _check(
                    "disk_space",
                    "database",
                    "VPS Disk Capacity",
                    "ok",
                    f"{free_gb} GB free space available on storage volume.",
                )
            )
    except OSError:
        checks.append(
            _check(
                "disk_space",
                "database",
                "VPS Disk Capacity",
                "warn",
                "Unable to inspect disk usage on this volume.",
            )
        )

    try:
        bak_audit = backup_manager.check_backup_freshness(
            db.db_path, max_age_hours=26.0, verify_latest=True
        )
        fix_hint = ""
        if bak_audit["status"] == "warn":
            fix_hint = "Run 'venv/bin/python scripts/vps_backup.py' or schedule daily cron backups."
        elif bak_audit["status"] == "fail":
            fix_hint = "Create a fresh verified backup immediately via 'venv/bin/python scripts/vps_backup.py' and inspect disk health."
        checks.append(
            _check(
                "backup_freshness",
                "database",
                "SQLite Backup Freshness & Integrity",
                bak_audit["status"],
                bak_audit["detail"],
                fix_hint,
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "backup_freshness",
                "database",
                "SQLite Backup Freshness & Integrity",
                "warn",
                f"Unable to audit SQLite backups ({type(exc).__name__}).",
                "Verify permissions on data/backups/ and run 'venv/bin/python scripts/vps_backup.py'.",
            )
        )

    try:
        wal_audit = db_maintenance.audit_storage_and_wal(db)
        checks.append(
            _check(
                "wal_and_storage_bloat",
                "database",
                "SQLite WAL Bloat & Log Retention",
                wal_audit["status"],
                wal_audit["detail"],
                wal_audit["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "wal_and_storage_bloat",
                "database",
                "SQLite WAL Bloat & Log Retention",
                "warn",
                f"Unable to audit SQLite WAL/storage bloat ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_maintenance.py --audit-only' to inspect storage.",
            )
        )

    # ------------------------------------------------------------------
    # 2. Security & Auth Posture
    # ------------------------------------------------------------------
    if admin_count > 0:
        checks.append(
            _check(
                "admin_account",
                "security",
                "Admin Account Initialized",
                "ok",
                f"{admin_count} active Admin account(s) configured.",
            )
        )
    else:
        checks.append(
            _check(
                "admin_account",
                "security",
                "Admin Account Initialized",
                "fail",
                "No active Admin user found.",
                "Open the dashboard in your browser to complete First-Run Admin Setup.",
            )
        )

    if COOKIE_SECURE:
        checks.append(
            _check(
                "cookie_security",
                "security",
                "HTTPS Secure Session Cookies",
                "ok",
                "OMNI_COOKIE_SECURE=true (production HTTPS mode).",
            )
        )
    else:
        checks.append(
            _check(
                "cookie_security",
                "security",
                "HTTPS Secure Session Cookies",
                "warn",
                "OMNI_COOKIE_SECURE=false (HTTP/local mode).",
                "Set OMNI_COOKIE_SECURE=true in .env when serving behind HTTPS Nginx on a VPS.",
            )
        )

    has_meta_secret = bool((settings.get("meta_app_secret") or "").strip())
    has_messenger = bool((settings.get("messenger_page_id") or "").strip()) and bool(
        (settings.get("messenger_page_token") or "").strip()
    )
    wa_provider = (settings.get("whatsapp_provider") or "cloud_api").strip().lower()
    if has_meta_secret:
        checks.append(
            _check(
                "meta_hmac",
                "security",
                "Meta Webhook HMAC Verification",
                "ok",
                "Meta App Secret is configured for X-Hub-Signature-256 verification.",
            )
        )
    elif has_messenger or wa_provider == "cloud_api":
        checks.append(
            _check(
                "meta_hmac",
                "security",
                "Meta Webhook HMAC Verification",
                "warn",
                "Meta App Secret is empty — inbound Meta webhooks cannot verify HMAC signatures.",
                "Add your Meta App Secret under Meta Channels -> Webhook Security.",
            )
        )
    else:
        checks.append(
            _check(
                "meta_hmac",
                "security",
                "Meta Webhook HMAC Verification",
                "ok",
                "Not required while using Phone QR Bridge without Meta Cloud webhooks.",
            )
        )

    ps_stats = prompt_shield.shield_metrics.snapshot()
    checks.append(
        _check(
            "prompt_shield",
            "security",
            "Prompt-Injection & Secret-Leak Shield",
            "ok",
            f"Active ({ps_stats['inspected_count']} inspected, {ps_stats['injection_attempts_flagged']} injection(s) flagged, {ps_stats['outbound_secrets_redacted']} secret leak(s) redacted).",
        )
    )

    gr_stats = reply_guardrail.guardrail_metrics.snapshot()
    ho_stats = handoff.handoff_metrics.snapshot()
    checks.append(
        _check(
            "reply_guardrail",
            "security",
            "Outbound Reply Guardrail & Handoff Shield",
            "ok",
            (
                f"Active — phone/location/price/dosing guardrail ({gr_stats['checked_count']} checked, "
                f"{gr_stats['modified_count']} sanitized) & Unicode/Banglish handoff "
                f"({ho_stats['triggered_count']} escalation(s))."
            ),
        )
    )

    unsafe_url_slots: list[str] = []
    for slot_key in (
        "llm_base_url",
        "llm_fallback_base_url",
        "llm_vision_base_url",
        "llm_audio_base_url",
        "llm_video_base_url",
    ):
        slot_val = (settings.get(slot_key) or "").strip()
        if slot_val:
            u_ok, u_reason = security.validate_outbound_url(slot_val, allow_loopback=True)
            if not u_ok:
                unsafe_url_slots.append(f"{slot_key} ({u_reason})")
    ssrf_stats = security.ssrf_metrics.snapshot()
    if unsafe_url_slots:
        checks.append(
            _check(
                "ssrf_url_guard",
                "security",
                "Outbound SSRF & Cloud-Metadata Guard",
                "fail",
                f"Unsafe outbound URL(s) detected: {'; '.join(unsafe_url_slots[:3])}",
                "Replace blocked metadata/private-LAN URLs in Automation & Models with verified provider HTTPS endpoints.",
            )
        )
    else:
        checks.append(
            _check(
                "ssrf_url_guard",
                "security",
                "Outbound SSRF & Cloud-Metadata Guard",
                "ok",
                f"All configured LLM URLs safe ({ssrf_stats['checked_count']} validated, {ssrf_stats['blocked_count']} SSRF attempt(s) blocked).",
            )
        )

    ls_active = log_shield.is_installed()
    ls_stats = log_shield.log_shield_metrics.snapshot()
    checks.append(
        _check(
            "log_secret_redaction",
            "security",
            "Journald Secret-Redacting Log Shield",
            "ok" if ls_active else "warn",
            (
                f"Active across {len(ls_stats['installed_loggers'])} logger(s) "
                f"({ls_stats['records_processed']} records scanned, "
                f"{ls_stats['records_redacted']} secret leak(s) scrubbed)."
            )
            if ls_active
            else "Global SecretRedactingLogFilter is not attached to root logger.",
            "" if ls_active else "Call app.log_shield.install_global_log_shield() during startup.",
        )
    )

    secret_exists = SECRET_FILE.exists()
    checks.append(
        _check(
            "instance_secret",
            "security",
            "Encryption Key Persistence",
            "ok" if secret_exists else "warn",
            "Persistent instance secret key present on disk."
            if secret_exists
            else "Using environment APP_SECRET_KEY or ephemeral secret.",
            "" if secret_exists else "Ensure APP_SECRET_KEY or data/.instance_secret is persisted across restarts.",
        )
    )

    try:
        vps_sec = vps_hardening.audit_vps_security_posture(
            project_root=BASE_DIR,
            db_path=db.db_path,
            secret_file=SECRET_FILE,
        )
        checks.append(
            _check(
                "vps_file_permissions",
                "security",
                "VPS File Permissions & .env Hygiene",
                vps_sec["status"],
                vps_sec["detail"],
                vps_sec["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "vps_file_permissions",
                "security",
                "VPS File Permissions & .env Hygiene",
                "warn",
                f"Unable to audit VPS file permissions ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_harden.py --audit-only' on the VPS.",
            )
        )

    try:
        rbac_audit = auth_audit.audit_rbac_and_sessions(db)
        rbac_fix_hint = rbac_audit["recommendations"][0] if rbac_audit["recommendations"] else ""
        checks.append(
            _check(
                "rbac_session_hygiene",
                "security",
                "RBAC Staff Accounts & Session Hygiene",
                rbac_audit["status"],
                rbac_audit["summary"],
                rbac_fix_hint,
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "rbac_session_hygiene",
                "security",
                "RBAC Staff Accounts & Session Hygiene",
                "warn",
                f"Unable to audit RBAC accounts & sessions ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_auth_audit.py' on the VPS.",
            )
        )

    # ------------------------------------------------------------------
    # 3. AI & Knowledge Base Readiness
    # ------------------------------------------------------------------
    ai_enabled = (settings.get("ai_enabled") or "true").lower() == "true"
    llm_url = (settings.get("llm_base_url") or "").strip()
    llm_model = (settings.get("llm_model") or "").strip()
    if ai_enabled and llm_url and llm_model:
        checks.append(
            _check(
                "primary_llm",
                "ai",
                "Primary AI & LLM Engine",
                "ok",
                f"Master AI ON — Model '{llm_model}' configured.",
            )
        )
    elif not ai_enabled:
        checks.append(
            _check(
                "primary_llm",
                "ai",
                "Primary AI & LLM Engine",
                "warn",
                "Master AI auto-reply switch is currently PAUSED.",
                "Enable the Master AI toggle in the top bar or /intelligence to resume auto-replies.",
            )
        )
    else:
        checks.append(
            _check(
                "primary_llm",
                "ai",
                "Primary AI & LLM Engine",
                "fail",
                "Primary LLM Base URL or Model name is missing.",
                "Configure a provider preset under Automation & Models.",
            )
        )

    fb_enabled = (settings.get("llm_fallback_enabled") or "false").lower() == "true"
    fb_url = (settings.get("llm_fallback_base_url") or "").strip()
    fb_model = (settings.get("llm_fallback_model") or "").strip()
    if fb_enabled and fb_url and fb_model:
        checks.append(
            _check(
                "fallback_llm",
                "ai",
                "Secondary Auto-Fallback LLM",
                "ok",
                f"Backup model '{fb_model}' armed for automatic failover.",
            )
        )
    else:
        checks.append(
            _check(
                "fallback_llm",
                "ai",
                "Secondary Auto-Fallback LLM",
                "warn",
                "No secondary fallback LLM enabled.",
                "Enable a backup LLM (e.g., Groq or Gemini) in Automation & Models for zero-downtime replies.",
            )
        )

    deprecated_models = model_registry.audit_configured_models(settings)
    if deprecated_models:
        summary_parts = [
            f"{w['slot']}='{w['model']}' -> '{w['recommended']}'"
            for w in deprecated_models[:3]
        ]
        checks.append(
            _check(
                "model_freshness",
                "ai",
                "LLM Model Deprecation Guard",
                "warn",
                f"{len(deprecated_models)} deprecated model(s) configured: {'; '.join(summary_parts)}.",
                "Update to a current active model in Automation & Models (e.g. gemini-3.5-flash-lite or openai/gpt-oss-120b).",
            )
        )
    else:
        checks.append(
            _check(
                "model_freshness",
                "ai",
                "LLM Model Deprecation Guard",
                "ok",
                "All configured LLM slots use active, non-deprecated model IDs.",
            )
        )

    cb_snap = model_registry.llm_circuit_breaker.snapshot()
    if cb_snap["open_count"] > 0:
        open_names = [t["model"] for t in cb_snap["targets"] if t["state"] == "open"][:3]
        checks.append(
            _check(
                "llm_circuit_breaker",
                "ai",
                "LLM Provider Circuit-Breaker",
                "warn",
                f"{cb_snap['open_count']} LLM endpoint(s) currently OPEN ({', '.join(open_names)}); fast failover active.",
                "Inspect upstream API quota/status or reset circuits from /intelligence once recovered.",
            )
        )
    else:
        checks.append(
            _check(
                "llm_circuit_breaker",
                "ai",
                "LLM Provider Circuit-Breaker",
                "ok",
                f"All LLM circuits healthy (0 open, {cb_snap['total_short_circuits']} fast failovers saved).",
            )
        )

    if kb_count > 0:
        checks.append(
            _check(
                "knowledge_base",
                "ai",
                "Knowledge Base Coverage",
                "ok",
                f"{kb_count} Knowledge Base entries indexed with cross-lingual Bangla/Banglish/English RAG.",
            )
        )
    else:
        checks.append(
            _check(
                "knowledge_base",
                "ai",
                "Knowledge Base Coverage",
                "warn",
                "Knowledge Base is empty (0 entries).",
                "Add services, prices, and FAQs under Knowledge Base or load the Clinic Preset.",
            )
        )

    try:
        kb_q = kb_auditor.audit_knowledge_base(db)
        checks.append(
            _check(
                "kb_quality_audit",
                "ai",
                "Knowledge Base Quality & Conflict Audit",
                kb_q["status"],
                kb_q["detail"],
                kb_q["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "kb_quality_audit",
                "ai",
                "Knowledge Base Quality & Conflict Audit",
                "warn",
                f"Unable to audit Knowledge Base quality ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_kb_audit.py' to inspect Knowledge Base entries.",
            )
        )

    cache_enabled = (settings.get("reply_cache_enabled") or "true").strip().lower() != "false"
    cache_snap = reply_cache.faq_reply_cache.snapshot()
    if cache_enabled:
        checks.append(
            _check(
                "faq_reply_cache",
                "ai",
                "Smart FAQ Reply Cache",
                "ok",
                (
                    f"Active ({cache_snap['active_entries']}/{cache_snap['max_entries']} entries, "
                    f"{cache_snap['hits']} hits, {cache_snap['hit_rate_pct']}% hit rate, "
                    f"{cache_snap['tokens_saved']} API tokens saved)."
                ),
            )
        )
    else:
        checks.append(
            _check(
                "faq_reply_cache",
                "ai",
                "Smart FAQ Reply Cache",
                "warn",
                "Smart FAQ Reply Cache is disabled (reply_cache_enabled=false).",
                "Re-enable Smart FAQ Reply Cache to save LLM API quota on repetitive customer questions.",
            )
        )

    q_snap = quota_guard.daily_quota_guard.snapshot(settings)
    if q_snap["status"] == "exceeded":
        checks.append(
            _check(
                "llm_quota_budget",
                "ai",
                "Daily LLM Token & Request Budget",
                "fail",
                (
                    f"{q_snap['reason']} ({q_snap['blocked_requests']} request(s) guarded today; "
                    f"FAQ cache still serving free hits)."
                ),
                "Raise llm_daily_token_budget / llm_daily_request_budget or wait for daily UTC reset.",
            )
        )
    elif q_snap["status"] == "soft_warn":
        checks.append(
            _check(
                "llm_quota_budget",
                "ai",
                "Daily LLM Token & Request Budget",
                "warn",
                f"{q_snap['reason']} ({q_snap['tokens_used']} tokens, {q_snap['requests_used']} requests today).",
                "Monitor traffic spikes or increase daily LLM budget headroom in settings.",
            )
        )
    else:
        cap_desc = (
            f"cap: {q_snap['token_limit']} tok / {q_snap['request_limit']} req"
            if (q_snap["token_limit"] > 0 or q_snap["request_limit"] > 0)
            else "monitor-only (no hard cap)"
        )
        checks.append(
            _check(
                "llm_quota_budget",
                "ai",
                "Daily LLM Token & Request Budget",
                "ok",
                f"Today UTC ({q_snap['date_utc']}): {q_snap['tokens_used']} tokens, {q_snap['requests_used']} requests ({cap_desc}).",
            )
        )

    try:
        slo = llm_telemetry.compute_llm_slo_report(db, window_hours=24)
        checks.append(
            _check(
                "llm_slo_telemetry",
                "ai",
                "24h LLM SLO Latency & Error Rate",
                slo["status"],
                slo["detail"],
                slo["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "llm_slo_telemetry",
                "ai",
                "24h LLM SLO Latency & Error Rate",
                "warn",
                f"Unable to compute 24h LLM SLO telemetry ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_llm_telemetry.py' to inspect LLM logs.",
            )
        )

    # ------------------------------------------------------------------
    # 4. Channels & Bridges (WhatsApp QR Bridge / Cloud API / Messenger / Telegram)
    # ------------------------------------------------------------------
    bridge_url = (settings.get("whatsapp_qr_bridge_url") or "http://127.0.0.1:3010").strip()
    bridge_secret = (settings.get("whatsapp_qr_bridge_secret") or "").strip()
    if wa_provider == "qr_bridge":
        if probe_bridge:
            probe = _probe_wa_qr_bridge(bridge_url, bridge_secret, timeout=bridge_timeout)
            if not probe["reachable"]:
                checks.append(
                    _check(
                        "whatsapp_channel",
                        "channels",
                        "WhatsApp Phone QR Bridge",
                        "fail",
                        f"QR Bridge offline at {bridge_url} ({probe.get('error', 'unreachable')}).",
                        "Install/start Node.js bridge service: sudo systemctl enable --now omni-wa-qr-bridge",
                    )
                )
            elif probe["http_status"] != 200:
                checks.append(
                    _check(
                        "whatsapp_channel",
                        "channels",
                        "WhatsApp Phone QR Bridge",
                        "fail",
                        f"QR Bridge returned {probe.get('error', 'HTTP error')}.",
                        "Check X-Bridge-Secret match and inspect: sudo journalctl -u omni-wa-qr-bridge -n 30",
                    )
                )
            else:
                b_data = probe["data"] or {}
                b_status = str(b_data.get("status") or "unknown").lower()
                if b_status == "connected" or b_data.get("connected") is True:
                    phone = b_data.get("phone") or b_data.get("me") or "linked phone"
                    checks.append(
                        _check(
                            "whatsapp_channel",
                            "channels",
                            "WhatsApp Phone QR Bridge",
                            "ok",
                            f"Bridge online & WhatsApp connected ({phone}).",
                        )
                    )
                else:
                    checks.append(
                        _check(
                            "whatsapp_channel",
                            "channels",
                            "WhatsApp Phone QR Bridge",
                            "warn",
                            f"Bridge online, waiting for phone link (status: {b_status}).",
                            "Open /whatsapp-qr and scan the live QR code with WhatsApp Linked Devices.",
                        )
                    )
        else:
            checks.append(
                _check(
                    "whatsapp_channel",
                    "channels",
                    "WhatsApp Phone QR Bridge",
                    "ok",
                    f"Configured in Phone QR Bridge mode ({bridge_url}; live probe skipped).",
                )
            )
    else:
        wa_phone_id = (settings.get("whatsapp_phone_number_id") or "").strip()
        wa_token = (settings.get("whatsapp_access_token") or "").strip()
        if wa_phone_id and wa_token:
            checks.append(
                _check(
                    "whatsapp_channel",
                    "channels",
                    "WhatsApp Cloud API",
                    "ok",
                    "WhatsApp Phone Number ID and System User Access Token configured.",
                )
            )
        else:
            checks.append(
                _check(
                    "whatsapp_channel",
                    "channels",
                    "WhatsApp Cloud API",
                    "warn",
                    "WhatsApp Cloud API credentials are incomplete.",
                    "Add Phone Number ID + Access Token in Meta Channels, or switch Engine to Phone QR Bridge.",
                )
            )

    if has_messenger:
        checks.append(
            _check(
                "messenger_channel",
                "channels",
                "Facebook Page Messenger",
                "ok",
                "Facebook Page ID and Page Access Token configured.",
            )
        )
    else:
        checks.append(
            _check(
                "messenger_channel",
                "channels",
                "Facebook Page Messenger",
                "warn",
                "Facebook Messenger Page credentials not configured.",
                "Add Page ID & Page Access Token in Meta Channels to enable Messenger replies.",
            )
        )

    tg_enabled = (settings.get("telegram_alerts_enabled") or "false").lower() == "true"
    tg_ready = bool((settings.get("telegram_bot_token") or "").strip()) and bool(
        (settings.get("telegram_chat_id") or "").strip()
    )
    if tg_enabled and tg_ready:
        checks.append(
            _check(
                "telegram_alerts",
                "channels",
                "Telegram Admin Alerts & Watchdog",
                "ok",
                "Telegram Bot alerts and remote command center credentials active.",
            )
        )
    else:
        checks.append(
            _check(
                "telegram_alerts",
                "channels",
                "Telegram Admin Alerts & Watchdog",
                "warn",
                "Telegram Admin alerts are disabled or missing Bot Token/Chat ID.",
                "Enable Telegram Alerts in Meta Channels for instant handoff, order, and VPS incident alerts.",
            )
        )

    # ------------------------------------------------------------------
    # 5. Delivery & Queue Operations
    # ------------------------------------------------------------------
    if failed_24h == 0:
        checks.append(
            _check(
                "outbound_delivery",
                "operations",
                "24h Outbound Delivery Health",
                "ok",
                f"0 failed outbound messages in the last 24h ({paused_count} chat(s) currently AI-paused).",
            )
        )
    elif failed_24h <= 5:
        checks.append(
            _check(
                "outbound_delivery",
                "operations",
                "24h Outbound Delivery Health",
                "warn",
                f"{failed_24h} failed outbound message(s) in the last 24h ({paused_count} AI-paused).",
                "Inspect the Delivery Recovery Queue in /intelligence -> Queues & Feedback.",
            )
        )
    else:
        checks.append(
            _check(
                "outbound_delivery",
                "operations",
                "24h Outbound Delivery Health",
                "fail",
                f"High outbound failure count: {failed_24h} failed messages in the last 24h.",
                "Verify WhatsApp/Messenger tokens or QR bridge status and run Delivery Recovery.",
            )
        )

    try:
        dlq_audit = delivery_dlq_audit.audit_delivery_dlq(db, window_hours=24)
        dlq_fix_hint = dlq_audit["recommendations"][0] if dlq_audit["recommendations"] else ""
        checks.append(
            _check(
                "delivery_dlq_health",
                "operations",
                "Outbound Delivery DLQ & Retry Queue",
                dlq_audit["status"],
                dlq_audit["summary"],
                dlq_fix_hint,
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "delivery_dlq_health",
                "operations",
                "Outbound Delivery DLQ & Retry Queue",
                "warn",
                f"Unable to audit outbound delivery DLQ ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_delivery_audit.py' on the VPS.",
            )
        )

    try:
        wh_audit = webhook_telemetry.audit_webhook_traffic(db, window_hours=24)
        checks.append(
            _check(
                "webhook_traffic_health",
                "operations",
                "24h Webhook Auth & 5xx Health",
                wh_audit["status"],
                wh_audit["detail"],
                wh_audit["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "webhook_traffic_health",
                "operations",
                "24h Webhook Auth & 5xx Health",
                "warn",
                f"Unable to audit 24h webhook traffic ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_webhook_audit.py' to inspect webhook logs.",
            )
        )

    try:
        lead_audit = lead_sla_audit.audit_lead_pipeline(db)
        checks.append(
            _check(
                "lead_pipeline_health",
                "operations",
                "Lead & Order Pipeline SLA Health",
                lead_audit["status"],
                lead_audit["detail"],
                lead_audit["fix_hint"],
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "lead_pipeline_health",
                "operations",
                "Lead & Order Pipeline SLA Health",
                "warn",
                f"Unable to audit Lead/Order pipeline SLA ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_lead_audit.py' to inspect captured leads.",
            )
        )

    try:
        ho_backlog = handoff_backlog_audit.audit_handoff_backlog(db)
        ho_fix_hint = ho_backlog["recommendations"][0] if ho_backlog["recommendations"] else ""
        checks.append(
            _check(
                "handoff_backlog_health",
                "operations",
                "Human-Handoff & AI-Paused Backlog",
                ho_backlog["status"],
                ho_backlog["summary"],
                ho_fix_hint,
            )
        )
    except Exception as exc:
        checks.append(
            _check(
                "handoff_backlog_health",
                "operations",
                "Human-Handoff & AI-Paused Backlog",
                "warn",
                f"Unable to audit AI-paused handoff backlog ({type(exc).__name__}).",
                "Run 'venv/bin/python scripts/vps_handoff_audit.py' on the VPS.",
            )
        )

    # ------------------------------------------------------------------
    # Score & Overall Grade
    # ------------------------------------------------------------------
    ok_count = sum(1 for c in checks if c["status"] == "ok")
    warn_count = sum(1 for c in checks if c["status"] == "warn")
    fail_count = sum(1 for c in checks if c["status"] == "fail")
    total = len(checks) or 1
    score = round(((ok_count * 1.0) + (warn_count * 0.5)) / total * 100)

    core_fail = any(
        c["status"] == "fail" and c["id"] in {"db_integrity", "disk_space", "admin_account", "primary_llm"}
        for c in checks
    )
    if core_fail or score < 50:
        overall_status = "critical"
    elif fail_count > 0 or score < 80:
        overall_status = "degraded"
    else:
        overall_status = "healthy"

    return {
        "version": __version__,
        "checked_at": utc_now(),
        "status": overall_status,
        "score": score,
        "summary": {
            "ok": ok_count,
            "warn": warn_count,
            "fail": fail_count,
            "total": len(checks),
        },
        "checks": checks,
    }
