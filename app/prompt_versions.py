"""AI System Prompt Version History, Diff Inspector & 1-Click Rollback (v2.25.0).

Automatically snapshots changes to `system_prompt` and `ai_fallback_message` in SQLite
with SHA-256 deduplication, bounded retention, unified diffs, and Admin-only 1-click
rollback—so Admins can safely iterate on clinic/business AI prompts without SSH.
"""

from __future__ import annotations

import difflib
import hashlib
from datetime import datetime, timezone
from typing import Any

DEFAULT_MAX_VERSIONS = 50


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_content_hash(system_prompt: str, ai_fallback_message: str = "") -> str:
    payload = f"{(system_prompt or '').strip()}\x00{(ai_fallback_message or '').strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def ensure_tables(repo: Any) -> None:
    """Idempotently create the prompt_versions table in SQLite."""
    with repo.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prompt_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                actor TEXT NOT NULL DEFAULT 'admin',
                system_prompt TEXT NOT NULL,
                ai_fallback_message TEXT NOT NULL DEFAULT '',
                content_hash TEXT NOT NULL,
                char_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_prompt_versions_created ON prompt_versions(id DESC)"
        )


def _prune_old_versions(conn: Any, max_versions: int = DEFAULT_MAX_VERSIONS) -> int:
    safe_max = max(5, min(500, int(max_versions or DEFAULT_MAX_VERSIONS)))
    cur = conn.execute(
        """
        DELETE FROM prompt_versions
        WHERE id NOT IN (
            SELECT id FROM prompt_versions ORDER BY id DESC LIMIT ?
        )
        """,
        (safe_max,),
    )
    return int(cur.rowcount or 0)


def capture_prompt_version(
    repo: Any,
    *,
    system_prompt: str,
    ai_fallback_message: str = "",
    label: str = "",
    source: str = "manual",
    actor: str = "admin",
    deduplicate: bool = True,
    max_versions: int = DEFAULT_MAX_VERSIONS,
) -> dict[str, Any]:
    """Save a prompt version snapshot into SQLite."""
    ensure_tables(repo)
    prompt_text = str(system_prompt or "")
    fallback_text = str(ai_fallback_message or "")
    clean_label = str(label or "").strip()[:120]
    clean_source = str(source or "manual").strip()[:40] or "manual"
    clean_actor = str(actor or "admin").strip()[:60] or "admin"
    content_hash = compute_content_hash(prompt_text, fallback_text)
    char_count = len(prompt_text)

    with repo.connect() as conn:
        if deduplicate and not clean_label:
            latest = conn.execute(
                "SELECT * FROM prompt_versions ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if latest and latest["content_hash"] == content_hash:
                row_dict = dict(latest)
                row_dict["deduplicated"] = True
                return row_dict

        created_at = _utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO prompt_versions
                (label, source, actor, system_prompt, ai_fallback_message, content_hash, char_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_label or f"Snapshot ({clean_source})",
                clean_source,
                clean_actor,
                prompt_text,
                fallback_text,
                content_hash,
                char_count,
                created_at,
            ),
        )
        new_id = int(cur.lastrowid)
        _prune_old_versions(conn, max_versions=max_versions)
        row = conn.execute("SELECT * FROM prompt_versions WHERE id = ?", (new_id,)).fetchone()

    result = dict(row)
    result["deduplicated"] = False
    return result


def capture_if_changed(
    repo: Any,
    previous_settings: dict[str, Any],
    updated_settings: dict[str, Any],
    *,
    source: str = "settings_save",
    actor: str = "admin",
    label: str = "",
) -> dict[str, Any] | None:
    """Record a new snapshot only if system_prompt or ai_fallback_message actually changed."""
    prev_prompt = str((previous_settings or {}).get("system_prompt") or "")
    prev_fb = str((previous_settings or {}).get("ai_fallback_message") or "")
    next_prompt = str((updated_settings or {}).get("system_prompt") or "")
    next_fb = str((updated_settings or {}).get("ai_fallback_message") or "")

    prev_hash = compute_content_hash(prev_prompt, prev_fb)
    next_hash = compute_content_hash(next_prompt, next_fb)
    if prev_hash == next_hash:
        return None

    ensure_tables(repo)
    # Preserve the initial baseline prompt before the very first recorded edit
    with repo.connect() as conn:
        count = int(conn.execute("SELECT COUNT(*) AS c FROM prompt_versions").fetchone()["c"])
    if count == 0 and prev_prompt.strip():
        capture_prompt_version(
            repo,
            system_prompt=prev_prompt,
            ai_fallback_message=prev_fb,
            label="Initial baseline prompt",
            source="baseline",
            actor=actor,
            deduplicate=False,
        )

    return capture_prompt_version(
        repo,
        system_prompt=next_prompt,
        ai_fallback_message=next_fb,
        label=label,
        source=source,
        actor=actor,
        deduplicate=True,
    )


def list_prompt_versions(repo: Any, *, limit: int = 25) -> dict[str, Any]:
    """Return recent prompt snapshots annotated with active state & metrics."""
    ensure_tables(repo)
    safe_limit = max(1, min(100, int(limit or 25)))
    settings = repo.get_all_settings(masked=False)
    active_prompt = str(settings.get("system_prompt") or "")
    active_fb = str(settings.get("ai_fallback_message") or "")
    active_hash = compute_content_hash(active_prompt, active_fb)

    with repo.connect() as conn:
        total = int(conn.execute("SELECT COUNT(*) AS c FROM prompt_versions").fetchone()["c"])
        rows = conn.execute(
            """
            SELECT id, label, source, actor, system_prompt, ai_fallback_message,
                   content_hash, char_count, created_at
            FROM prompt_versions
            ORDER BY id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    versions: list[dict[str, Any]] = []
    for r in rows:
        sp = r["system_prompt"] or ""
        preview = " ".join(sp.split())[:160]
        versions.append(
            {
                "id": r["id"],
                "label": r["label"],
                "source": r["source"],
                "actor": r["actor"],
                "char_count": int(r["char_count"] or len(sp)),
                "line_count": len(sp.splitlines()) if sp else 0,
                "is_active": r["content_hash"] == active_hash,
                "content_hash": r["content_hash"][:12],
                "preview": preview,
                "system_prompt": sp,
                "ai_fallback_message": r["ai_fallback_message"] or "",
                "created_at": r["created_at"],
            }
        )

    return {
        "active_hash": active_hash[:12],
        "active_char_count": len(active_prompt),
        "total_versions": total,
        "versions": versions,
    }


def diff_prompt_version(repo: Any, version_id: int) -> dict[str, Any]:
    """Compute a unified diff comparing a saved version against the active prompt."""
    ensure_tables(repo)
    with repo.connect() as conn:
        row = conn.execute(
            "SELECT * FROM prompt_versions WHERE id = ?",
            (int(version_id),),
        ).fetchone()
    if not row:
        raise KeyError(f"Prompt version #{version_id} not found.")

    settings = repo.get_all_settings(masked=False)
    active_prompt = str(settings.get("system_prompt") or "")
    saved_prompt = str(row["system_prompt"] or "")

    diff_lines = list(
        difflib.unified_diff(
            active_prompt.splitlines(),
            saved_prompt.splitlines(),
            fromfile="active_system_prompt",
            tofile=f"version_{row['id']}",
            lineterm="",
            n=2,
        )
    )
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))

    return {
        "version_id": row["id"],
        "label": row["label"],
        "source": row["source"],
        "created_at": row["created_at"],
        "identical": active_prompt == saved_prompt,
        "added_lines": added,
        "removed_lines": removed,
        "unified_diff": "\n".join(diff_lines),
    }


def rollback_to_version(
    repo: Any,
    version_id: int,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    """Restore `system_prompt` (and fallback message) from a saved snapshot."""
    ensure_tables(repo)
    with repo.connect() as conn:
        row = conn.execute(
            "SELECT * FROM prompt_versions WHERE id = ?",
            (int(version_id),),
        ).fetchone()
    if not row:
        raise KeyError(f"Prompt version #{version_id} not found.")

    updates: dict[str, str] = {"system_prompt": str(row["system_prompt"] or "")}
    if row["ai_fallback_message"]:
        updates["ai_fallback_message"] = str(row["ai_fallback_message"])

    repo.update_settings(updates)
    snapshot = capture_prompt_version(
        repo,
        system_prompt=updates["system_prompt"],
        ai_fallback_message=str(row["ai_fallback_message"] or ""),
        label=f"Rollback to #{row['id']} ({row['label']})"[:120],
        source="rollback",
        actor=actor,
        deduplicate=False,
    )
    if hasattr(repo, "add_webhook_log"):
        repo.add_webhook_log(
            "system",
            "prompt_rollback",
            200,
            f"{actor} rolled back system_prompt to version #{row['id']} ('{row['label']}')",
        )
    return {
        "restored_from_id": int(row["id"]),
        "new_version_id": int(snapshot["id"]),
        "label": row["label"],
        "char_count": len(updates["system_prompt"]),
    }


def delete_prompt_version(repo: Any, version_id: int) -> bool:
    """Delete a specific prompt version snapshot."""
    ensure_tables(repo)
    with repo.connect() as conn:
        cur = conn.execute("DELETE FROM prompt_versions WHERE id = ?", (int(version_id),))
        return bool(cur.rowcount)
