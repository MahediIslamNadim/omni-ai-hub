"""Safe Knowledge Base & Settings JSON Export / Import Portability (v2.23.0).

Exports non-sensitive settings and Knowledge Base items into a portable JSON
bundle while strictly stripping all API keys, tokens, secrets, and passwords.
Imports validated bundles in ``merge`` or ``replace_kb`` mode with audit logging.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app import __version__
from app.database import DEFAULT_SETTINGS, SECRET_SETTING_KEYS

logger = logging.getLogger("omni.config_portability")

BUNDLE_SCHEMA_VERSION = "1.0"
_SENSITIVE_SUBSTRINGS = (
    "secret",
    "token",
    "password",
    "api_key",
    "private_key",
    "hash",
    "verify_token",
)


def is_sensitive_setting_key(key: str) -> bool:
    """Return True if a setting key must never be exported or overwritten via JSON."""
    clean = (key or "").strip().lower()
    if not clean:
        return True
    if clean in SECRET_SETTING_KEYS:
        return True
    return any(marker in clean for marker in _SENSITIVE_SUBSTRINGS)


def export_safe_bundle(db: Any) -> dict[str, Any]:
    """Export all non-secret settings and KB items as a portable JSON dict."""
    all_settings = db.get_all_settings(masked=False)
    safe_settings: dict[str, str] = {}
    redacted_count = 0

    for key, val in sorted(all_settings.items()):
        if is_sensitive_setting_key(key):
            redacted_count += 1
            continue
        safe_settings[key] = str(val or "")

    kb_items = db.list_kb(only_enabled=False)
    portable_kb = [
        {
            "title": str(item.get("title") or "").strip(),
            "category": str(item.get("category") or "General").strip() or "General",
            "keywords": str(item.get("keywords") or "").strip(),
            "content": str(item.get("content") or "").strip(),
            "enabled": bool(item.get("enabled", True)),
        }
        for item in kb_items
        if str(item.get("title") or "").strip() and str(item.get("content") or "").strip()
    ]

    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "app_version": __version__,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "redacted_secret_keys_count": redacted_count,
        "settings": safe_settings,
        "knowledge_base": portable_kb,
    }


def import_safe_bundle(
    db: Any,
    bundle: dict[str, Any],
    *,
    mode: str = "merge",
    actor: str = "admin",
) -> dict[str, Any]:
    """Validate and import non-secret settings and Knowledge Base items.

    Args:
        db: Database instance.
        bundle: Parsed JSON dict containing optional ``settings`` and/or ``knowledge_base``.
        mode: ``"merge"`` (default, deduplicates KB by title+content) or ``"replace_kb"``
              (replaces existing KB rows with imported rows).
        actor: Username performing the import for ops audit logging.
    """
    if not isinstance(bundle, dict):
        raise ValueError("Import bundle must be a JSON object.")

    clean_mode = (mode or "merge").strip().lower()
    if clean_mode not in ("merge", "replace_kb"):
        raise ValueError("Invalid import mode. Use 'merge' or 'replace_kb'.")

    raw_settings = bundle.get("settings")
    raw_kb = bundle.get("knowledge_base")
    if raw_settings is None and raw_kb is None:
        raise ValueError("Bundle must include 'settings' and/or 'knowledge_base'.")

    settings_to_apply: dict[str, str] = {}
    ignored_keys: list[str] = []

    if isinstance(raw_settings, dict):
        for key, value in raw_settings.items():
            key_str = str(key or "").strip()
            if not key_str:
                continue
            if is_sensitive_setting_key(key_str) or key_str not in DEFAULT_SETTINGS:
                ignored_keys.append(key_str)
                continue
            settings_to_apply[key_str] = str(value if value is not None else "")

    if settings_to_apply:
        db.update_settings(settings_to_apply)

    kb_added = 0
    kb_skipped = 0
    kb_deleted = 0

    if isinstance(raw_kb, list):
        existing_kb = db.list_kb(only_enabled=False)
        if clean_mode == "replace_kb":
            for item in existing_kb:
                if db.delete_kb(int(item["id"])):
                    kb_deleted += 1
            existing_signatures: set[tuple[str, str]] = set()
        else:
            existing_signatures = {
                (
                    str(item.get("title") or "").strip().lower(),
                    str(item.get("content") or "").strip().lower(),
                )
                for item in existing_kb
            }

        for entry in raw_kb:
            if not isinstance(entry, dict):
                kb_skipped += 1
                continue
            title = str(entry.get("title") or "").strip()
            content = str(entry.get("content") or "").strip()
            if not title or not content:
                kb_skipped += 1
                continue
            sig = (title.lower(), content.lower())
            if sig in existing_signatures:
                kb_skipped += 1
                continue
            category = str(entry.get("category") or "General").strip() or "General"
            keywords = str(entry.get("keywords") or "").strip()
            enabled = bool(entry.get("enabled", True))
            db.create_kb(
                title=title[:200],
                category=category[:64],
                keywords=keywords[:400],
                content=content[:8000],
                enabled=enabled,
            )
            existing_signatures.add(sig)
            kb_added += 1

    summary = {
        "mode": clean_mode,
        "settings_updated": len(settings_to_apply),
        "settings_ignored": len(ignored_keys),
        "ignored_keys": ignored_keys[:25],
        "kb_added": kb_added,
        "kb_skipped": kb_skipped,
        "kb_deleted": kb_deleted,
    }

    try:
        db.add_webhook_log(
            platform="system",
            event_type="config_bundle_imported",
            status_code=200,
            summary=(
                f"Config bundle imported by {actor} (mode={clean_mode}): "
                f"settings={summary['settings_updated']}, kb_added={kb_added}, kb_skipped={kb_skipped}"
            ),
        )
    except Exception as exc:
        logger.debug("Audit log write skipped: %s", exc)

    return summary
