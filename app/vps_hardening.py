"""Ubuntu VPS File-Permission & Secret-Hygiene Hardening Engine (v2.26.11).

Audits POSIX file permissions on sensitive runtime assets (.env, Fernet
.instance_secret, SQLite database & WAL/SHM sidecars, backups directory) and
detects weak/placeholder secret entries in .env without ever exposing raw
secret values. Also provides a safe --dry-run / --apply permission tightener
for Docker-free Ubuntu VPS deployments (venv + systemd + Nginx).
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

_SENSITIVE_ENV_KEYS = frozenset(
    {
        "APP_SECRET_KEY",
        "BRIDGE_SECRET",
        "WHATSAPP_QR_BRIDGE_SECRET",
        "META_APP_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "LLM_API_KEY",
    }
)

_WEAK_SECRET_LITERALS = frozenset(
    {
        "changeme",
        "change_me",
        "change-me",
        "secret",
        "mysecret",
        "password",
        "123456",
        "12345678",
        "test",
        "example",
        "placeholder",
        "replace_me",
        "replace-me",
        "your_secret_here",
    }
)


def _octal(mode: int) -> str:
    return f"0o{stat.S_IMODE(mode):03o}"


def _is_weak_secret_value(key: str, raw_value: str) -> str | None:
    """Return a non-sensitive reason string if a secret value looks weak/placeholder."""
    val = raw_value.strip().strip('"').strip("'").strip()
    if not val:
        return None
    low = val.lower()
    if low in _WEAK_SECRET_LITERALS:
        return "uses weak/default literal"
    if (val.startswith("<") and val.endswith(">")) or low.startswith("your_") or low.startswith("your-"):
        return "uses unfilled template placeholder"
    if key == "APP_SECRET_KEY" and len(val) < 16:
        return "is shorter than 16 characters"
    return None


def _audit_env_hygiene(env_path: Path) -> list[dict[str, str]]:
    """Inspect .env for weak/placeholder secrets without ever returning raw values."""
    findings: list[dict[str, str]] = []
    if not env_path.is_file():
        return findings
    try:
        lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return findings

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, val = stripped.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if key not in _SENSITIVE_ENV_KEYS:
            continue
        reason = _is_weak_secret_value(key, val)
        if reason:
            findings.append(
                {
                    "path": str(env_path.name),
                    "severity": "fail",
                    "issue": f"{key} {reason}",
                    "recommended": "Replace with a cryptographically random 32+ character secret",
                }
            )
    return findings


def _check_mode(
    path: Path,
    *,
    label: str,
    target_mode: int,
    world_read_is_fail: bool,
) -> dict[str, str] | None:
    if not path.exists():
        return None
    try:
        st_mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None

    world_write = bool(st_mode & stat.S_IWOTH)
    world_read = bool(st_mode & stat.S_IROTH)
    world_exec = bool(st_mode & stat.S_IXOTH)
    group_write = bool(st_mode & stat.S_IWGRP)
    group_read = bool(st_mode & stat.S_IRGRP)

    if world_write:
        return {
            "path": label,
            "severity": "fail",
            "issue": f"world-writable ({_octal(st_mode)})",
            "recommended": _octal(target_mode),
        }
    if world_read_is_fail and world_read:
        return {
            "path": label,
            "severity": "fail",
            "issue": f"world-readable secret ({_octal(st_mode)})",
            "recommended": _octal(target_mode),
        }
    if world_read or (path.is_dir() and world_exec) or group_write or (world_read_is_fail and group_read):
        return {
            "path": label,
            "severity": "warn",
            "issue": f"overly broad permissions ({_octal(st_mode)})",
            "recommended": _octal(target_mode),
        }
    return None


def audit_vps_security_posture(
    *,
    project_root: Path,
    db_path: Path,
    secret_file: Path,
) -> dict[str, Any]:
    """Read-only audit of VPS file permissions and .env secret hygiene."""
    findings: list[dict[str, str]] = []
    checked_paths: list[str] = []

    env_file = project_root / ".env"
    backups_dir = db_path.parent / "backups"
    wal_file = Path(f"{db_path}-wal")
    shm_file = Path(f"{db_path}-shm")

    targets: list[tuple[Path, str, int, bool]] = [
        (env_file, ".env", 0o600, True),
        (secret_file, secret_file.name, 0o600, True),
        (db_path, db_path.name, 0o600, False),
        (wal_file, wal_file.name, 0o600, False),
        (shm_file, shm_file.name, 0o600, False),
        (backups_dir, "backups/", 0o700, False),
    ]

    if os.name == "posix":
        for path, label, target_mode, strict_secret in targets:
            if path.exists():
                checked_paths.append(label)
                finding = _check_mode(
                    path,
                    label=label,
                    target_mode=target_mode,
                    world_read_is_fail=strict_secret,
                )
                if finding:
                    findings.append(finding)

    findings.extend(_audit_env_hygiene(env_file))

    fail_items = [f for f in findings if f["severity"] == "fail"]
    warn_items = [f for f in findings if f["severity"] == "warn"]

    if fail_items:
        status = "fail"
        summary = "; ".join(f"{f['path']} ({f['issue']})" for f in fail_items[:3])
        detail = f"{len(fail_items)} critical VPS permission/secret issue(s): {summary}."
        fix_hint = "Run 'venv/bin/python scripts/vps_harden.py --apply' and rotate any weak .env secrets."
    elif warn_items:
        status = "warn"
        summary = "; ".join(f"{f['path']} ({f['issue']})" for f in warn_items[:3])
        detail = f"{len(warn_items)} permission hardening warning(s): {summary}."
        fix_hint = "Run 'venv/bin/python scripts/vps_harden.py --apply' to tighten permissions to 0600/0700."
    else:
        status = "ok"
        detail = f"All {len(checked_paths)} checked VPS secret/DB asset(s) have tight permissions & clean .env hygiene."
        fix_hint = ""

    return {
        "status": status,
        "checked_count": len(checked_paths),
        "checked_paths": checked_paths,
        "findings": findings,
        "detail": detail,
        "fix_hint": fix_hint,
    }


def apply_safe_vps_hardening(
    *,
    project_root: Path,
    db_path: Path,
    secret_file: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Tighten existing sensitive VPS files to 0o600 and backup directory to 0o700."""
    env_file = project_root / ".env"
    backups_dir = db_path.parent / "backups"
    wal_file = Path(f"{db_path}-wal")
    shm_file = Path(f"{db_path}-shm")

    targets: list[tuple[Path, str, int]] = [
        (env_file, ".env", 0o600),
        (secret_file, secret_file.name, 0o600),
        (db_path, db_path.name, 0o600),
        (wal_file, wal_file.name, 0o600),
        (shm_file, shm_file.name, 0o600),
        (backups_dir, "backups/", 0o700),
    ]

    changes: list[dict[str, Any]] = []
    if os.name == "posix":
        for path, label, target_mode in targets:
            if not path.exists():
                continue
            try:
                current_mode = stat.S_IMODE(path.stat().st_mode)
            except OSError:
                continue
            if current_mode != target_mode:
                applied = False
                if not dry_run:
                    os.chmod(path, target_mode)
                    applied = True
                changes.append(
                    {
                        "path": label,
                        "old_mode": _octal(current_mode),
                        "new_mode": _octal(target_mode),
                        "applied": applied,
                    }
                )

    post_audit = audit_vps_security_posture(
        project_root=project_root,
        db_path=db_path,
        secret_file=secret_file,
    )
    return {
        "ok": post_audit["status"] != "fail",
        "dry_run": dry_run,
        "changed_count": len(changes),
        "changes": changes,
        "post_audit": post_audit,
    }
