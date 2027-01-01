"""RBAC Staff-Account Security Auditor & Emergency Session-Revocation Engine (v2.26.16).

Audits `admin_users` and `revoked_tokens` in SQLite for:
1. Excessive active `admin` accounts (least-privilege drift)
2. Dormant active accounts (no login / old creation beyond `dormant_days`)
3. Non-scrypt or malformed `password_hash` values on active users (without ever leaking hashes)
4. Expired `revoked_tokens` accumulation

Also provides `revoke_user_sessions(...)` for instant emergency session invalidation
via `session_version` bump + expired revoked-token pruning.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    """Parse ISO-8601 or SQLite UTC timestamp into timezone-aware UTC datetime."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_valid_scrypt_hash(password_hash: Any) -> bool:
    """Verify hash matches `scrypt$<salt_b64>$<hash_b64>` without exposing the value."""
    if not isinstance(password_hash, str):
        return False
    parts = password_hash.split("$")
    if len(parts) != 3:
        return False
    algo, salt_part, digest_part = parts
    return algo == "scrypt" and len(salt_part) >= 12 and len(digest_part) >= 16


def audit_rbac_and_sessions(
    db: Any,
    *,
    dormant_days: int = 90,
    max_recommended_admins: int = 3,
    warn_expired_revoked: int = 500,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Audit staff RBAC posture, password-hash format integrity, and revoked-token hygiene."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=max(1, int(dormant_days)))
    now_epoch = int(now.timestamp())

    with db.connect() as conn:
        user_rows = conn.execute(
            """
            SELECT id, username, password_hash, role, is_active, session_version,
                   created_at, last_login_at
            FROM admin_users
            ORDER BY id ASC
            """
        ).fetchall()

        revoked_total_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM revoked_tokens"
        ).fetchone()
        revoked_expired_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM revoked_tokens WHERE expires_at <= ?",
            (now_epoch,),
        ).fetchone()

    total_users = len(user_rows)
    active_admins: List[str] = []
    active_agents: List[str] = []
    inactive_users: List[str] = []
    dormant_active_users: List[Dict[str, Any]] = []
    weak_hash_users: List[str] = []

    for row in user_rows:
        username = str(row["username"])
        role = str(row["role"] or "agent")
        is_active = int(row["is_active"] or 0) == 1
        pwd_hash = row["password_hash"]

        if not is_active:
            inactive_users.append(username)
            continue

        if role == "admin":
            active_admins.append(username)
        else:
            active_agents.append(username)

        if not _is_valid_scrypt_hash(pwd_hash):
            weak_hash_users.append(username)

        ref_ts_raw = row["last_login_at"] or row["created_at"]
        ref_dt = _parse_iso_utc(ref_ts_raw)
        if ref_dt is not None and ref_dt < cutoff:
            inactive_days = int((now - ref_dt).total_seconds() // 86400)
            dormant_active_users.append(
                {
                    "username": username,
                    "role": role,
                    "inactive_days": inactive_days,
                    "never_logged_in": not bool(row["last_login_at"]),
                }
            )

    revoked_total = int(revoked_total_row["cnt"]) if revoked_total_row else 0
    revoked_expired = int(revoked_expired_row["cnt"]) if revoked_expired_row else 0

    issues: List[str] = []
    recommendations: List[str] = []
    status = "ok"

    if weak_hash_users:
        status = "fail"
        issues.append(
            f"{len(weak_hash_users)} active account(s) have non-scrypt or malformed password hashes: "
            + ", ".join(weak_hash_users[:5])
        )
        recommendations.append(
            "Reset passwords immediately for flagged accounts and run emergency session revocation."
        )

    if len(active_admins) > max_recommended_admins:
        if status == "ok":
            status = "warn"
        issues.append(
            f"{len(active_admins)} active admin accounts exceed recommended limit ({max_recommended_admins})."
        )
        recommendations.append(
            "Demote non-owner staff to 'agent' role to enforce least-privilege RBAC."
        )

    if dormant_active_users:
        if status == "ok":
            status = "warn"
        names = ", ".join(u["username"] for u in dormant_active_users[:5])
        issues.append(
            f"{len(dormant_active_users)} active account(s) dormant for >{dormant_days}d: {names}."
        )
        recommendations.append(
            "Deactivate unused staff accounts or revoke their sessions via scripts/vps_auth_audit.py."
        )

    if revoked_expired >= warn_expired_revoked:
        if status == "ok":
            status = "warn"
        issues.append(
            f"{revoked_expired} expired revoked JWT tokens pending cleanup (threshold: {warn_expired_revoked})."
        )
        recommendations.append(
            "Run `python3 scripts/vps_auth_audit.py --prune-expired` to clean expired revoked tokens."
        )

    summary = (
        f"RBAC & Session posture healthy ({len(active_admins)} admin, {len(active_agents)} agent, "
        f"{len(inactive_users)} inactive, {revoked_total} revoked tokens)."
        if not issues
        else "; ".join(issues)
    )

    return {
        "status": status,
        "summary": summary,
        "metrics": {
            "total_users": total_users,
            "active_admins": len(active_admins),
            "active_agents": len(active_agents),
            "inactive_users": len(inactive_users),
            "dormant_active_count": len(dormant_active_users),
            "weak_hash_count": len(weak_hash_users),
            "revoked_tokens_total": revoked_total,
            "revoked_tokens_expired": revoked_expired,
        },
        "dormant_active_users": dormant_active_users,
        "weak_hash_users": weak_hash_users,
        "issues": issues,
        "recommendations": recommendations,
    }


def revoke_user_sessions(
    db: Any,
    *,
    username: Optional[str] = None,
    revoke_all: bool = False,
    prune_expired: bool = True,
) -> Dict[str, Any]:
    """Increment `session_version` for targeted or all active users & prune expired revoked tokens."""
    if not username and not revoke_all and not prune_expired:
        raise ValueError("Specify username, revoke_all=True, or prune_expired=True.")

    now_epoch = int(time.time())
    affected_users: List[str] = []
    pruned_tokens = 0

    with db.connect() as conn:
        if revoke_all:
            rows = conn.execute(
                "SELECT username FROM admin_users WHERE is_active = 1 ORDER BY id ASC"
            ).fetchall()
            affected_users = [str(r["username"]) for r in rows]
            conn.execute(
                "UPDATE admin_users SET session_version = session_version + 1 WHERE is_active = 1"
            )
        elif username:
            clean_user = username.strip().lower()
            row = conn.execute(
                "SELECT id, username FROM admin_users WHERE LOWER(username) = ?",
                (clean_user,),
            ).fetchone()
            if row:
                affected_users = [str(row["username"])]
                conn.execute(
                    "UPDATE admin_users SET session_version = session_version + 1 WHERE id = ?",
                    (row["id"],),
                )

        if prune_expired:
            cur = conn.execute(
                "DELETE FROM revoked_tokens WHERE expires_at <= ?",
                (now_epoch,),
            )
            pruned_tokens = int(cur.rowcount or 0)

    return {
        "revoked_count": len(affected_users),
        "affected_users": affected_users,
        "pruned_expired_tokens": pruned_tokens,
    }
