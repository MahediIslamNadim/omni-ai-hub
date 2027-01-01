"""Secret-Sanitized Diagnostic Support Bundle Exporter (v2.26.19).

Generates a single, self-contained `.zip` (or JSON) diagnostic snapshot for
rapid Ubuntu VPS incident triage by unifying:
- Production Health Doctor (`health_doctor.run_production_doctor`)
- Portable Safe Config & KB metadata (`config_portability.export_safe_bundle`)
- Deep Operational Audits (`auth_audit`, `delivery_dlq_audit`, `handoff_backlog_audit`,
  `lead_sla_audit`, `llm_telemetry`, `webhook_telemetry`, `kb_auditor`, `db_maintenance`)

Every string is recursively scrubbed against API keys, Bearer/Meta/Telegram tokens,
scrypt password hashes, and Bangladeshi phone numbers before serialization, and
the resulting archive is written with `0600` owner-only permissions on POSIX.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from app import (
    __version__,
    auth_audit,
    config_portability,
    db_maintenance,
    delivery_dlq_audit,
    handoff_backlog_audit,
    health_doctor,
    kb_auditor,
    lead_sla_audit,
    llm_telemetry,
    webhook_telemetry,
)

_SCRUB_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"(?i)(?:access_token|api_key|app_secret|bot_token|secret|password)\s*[=:]\s*[^\s,&;\"']+"),
    re.compile(r"\b(?:EAAG|EAA|sk-|gsk_|AIza)[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_\-]{25,}\b"),  # Telegram Bot Token
    re.compile(r"scrypt\$[A-Za-z0-9+/=_\-]+\$[A-Za-z0-9+/=_\-]+"),
    re.compile(r"\b(?:\+?8801|01)[3-9]\d{8}\b"),
)


def redact_text(value: str) -> Tuple[str, int]:
    """Scrub sensitive tokens, hashes, and phone PII from a string; return (clean, hits)."""
    if not value:
        return value, 0
    hits = 0
    cleaned = value
    for pat in _SCRUB_PATTERNS:
        cleaned, n = pat.subn("[REDACTED]", cleaned)
        hits += n
    return cleaned, hits


def redact_recursive(obj: Any) -> Tuple[Any, int]:
    """Recursively scrub all string values inside nested dicts/lists/tuples."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        total = 0
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            clean_v, n = redact_recursive(v)
            out[str(k)] = clean_v
            total += n
        return out, total
    if isinstance(obj, list):
        total = 0
        out_list = []
        for item in obj:
            clean_item, n = redact_recursive(item)
            out_list.append(clean_item)
            total += n
        return out_list, total
    if isinstance(obj, tuple):
        total = 0
        out_items = []
        for item in obj:
            clean_item, n = redact_recursive(item)
            out_items.append(clean_item)
            total += n
        return out_items, total
    return obj, 0


def _safe_run(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception as exc:
        return {"status": "error", "error": type(exc).__name__}


def build_support_bundle_data(
    db: Any,
    *,
    probe_bridge: bool = False,
    window_hours: int = 24,
) -> Dict[str, Any]:
    """Collect and deeply redact all production diagnostics into a single dict."""
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    doctor_raw = _safe_run(
        lambda: health_doctor.run_production_doctor(db, probe_bridge=probe_bridge)
    )
    safe_cfg_raw = _safe_run(lambda: config_portability.export_safe_bundle(db))
    audits_raw = {
        "rbac_sessions": _safe_run(lambda: auth_audit.audit_rbac_and_sessions(db)),
        "delivery_dlq": _safe_run(
            lambda: delivery_dlq_audit.audit_delivery_dlq(db, window_hours=window_hours)
        ),
        "handoff_backlog": _safe_run(
            lambda: handoff_backlog_audit.audit_handoff_backlog(db)
        ),
        "lead_pipeline": _safe_run(lambda: lead_sla_audit.audit_lead_pipeline(db)),
        "llm_slo": _safe_run(
            lambda: llm_telemetry.compute_llm_slo_report(db, window_hours=window_hours)
        ),
        "webhook_traffic": _safe_run(
            lambda: webhook_telemetry.audit_webhook_traffic(db, window_hours=window_hours)
        ),
        "kb_quality": _safe_run(lambda: kb_auditor.audit_knowledge_base(db)),
        "storage_wal": _safe_run(lambda: db_maintenance.audit_storage_and_wal(db)),
    }

    doctor_clean, h1 = redact_recursive(doctor_raw)
    safe_cfg_clean, h2 = redact_recursive(safe_cfg_raw)
    audits_clean, h3 = redact_recursive(audits_raw)

    manifest = {
        "bundle_schema": "omni-support-bundle/1.0",
        "app_version": __version__,
        "generated_at": generated_at,
        "window_hours": int(window_hours),
        "probe_bridge": bool(probe_bridge),
        "runtime": {
            "python": sys.version.split()[0],
            "os": platform.system(),
            "release": platform.release(),
        },
        "overall_health_status": (
            doctor_clean.get("status", "unknown")
            if isinstance(doctor_clean, dict)
            else "unknown"
        ),
        "overall_health_score": (
            doctor_clean.get("score", 0)
            if isinstance(doctor_clean, dict)
            else 0
        ),
        "redactions_applied": h1 + h2 + h3,
    }

    return {
        "manifest": manifest,
        "health_doctor": doctor_clean,
        "safe_config": safe_cfg_clean,
        "audits": audits_clean,
    }


def export_support_bundle_zip(
    db: Any,
    output_path: str | Path,
    *,
    probe_bridge: bool = False,
    window_hours: int = 24,
) -> Dict[str, Any]:
    """Write a redacted diagnostic `.zip` archive with SHA-256 manifest and 0600 permissions."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    bundle = build_support_bundle_data(
        db,
        probe_bridge=probe_bridge,
        window_hours=window_hours,
    )

    payload_files: Dict[str, bytes] = {}
    checksums: Dict[str, str] = {}
    for name in ("health_doctor", "safe_config", "audits"):
        fname = f"{name}.json"
        raw_bytes = json.dumps(bundle[name], indent=2, ensure_ascii=False).encode("utf-8")
        payload_files[fname] = raw_bytes
        checksums[fname] = hashlib.sha256(raw_bytes).hexdigest()

    manifest = dict(bundle["manifest"])
    manifest["files_sha256"] = checksums
    manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

    with zipfile.ZipFile(out_file, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        for fname, data in payload_files.items():
            zf.writestr(fname, data)

    if os.name == "posix":
        try:
            os.chmod(out_file, 0o600)
        except OSError:
            pass

    return {
        "output_path": str(out_file),
        "size_bytes": out_file.stat().st_size,
        "files": ["manifest.json", *payload_files.keys()],
        "overall_health_status": manifest["overall_health_status"],
        "overall_health_score": manifest["overall_health_score"],
        "redactions_applied": manifest["redactions_applied"],
    }
