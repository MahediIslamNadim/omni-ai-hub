"""Ubuntu VPS Cron & Systemd Operations Schedule Manager (v2.26.20).

Provides an idempotent, Docker-free automation schedule for Omni AI Hub's
production maintenance, backup, security-hygiene, DLQ-cleanup, and stale-handoff
auto-resume scripts on Ubuntu VPS (`venv` + `cron` or `systemd` timers):

- `validate_vps_paths(...)`: Verifies all referenced scripts exist on disk.
- `render_managed_crontab_block(...)`: Emits a `flock`-guarded, marker-delimited
  crontab block to prevent overlapping runs.
- `merge_crontab_text(...)` / `remove_managed_crontab_block(...)`: Idempotently
  updates or removes ONLY the managed block while preserving all user cron lines.
- `render_systemd_service_and_timer(...)`: Generates hardened `systemd` `.service`
  and `.timer` units (`NoNewPrivileges=true`, `PrivateTmp=true`).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

BLOCK_START = "# >>> OMNI-AI-HUB MANAGED CRON START >>>"
BLOCK_END = "# <<< OMNI-AI-HUB MANAGED CRON END <<<"


@dataclass(frozen=True)
class VpsScheduledJob:
    job_id: str
    description: str
    cron_expr: str
    systemd_on_calendar: str
    script_relpath: str
    args: Tuple[str, ...] = ()
    log_name: str = "ops.log"


DEFAULT_VPS_JOBS: Tuple[VpsScheduledJob, ...] = (
    VpsScheduledJob(
        job_id="daily_sqlite_backup",
        description="Daily verified SQLite backup with retention",
        cron_expr="0 3 * * *",
        systemd_on_calendar="*-*-* 03:00:00",
        script_relpath="scripts/vps_backup.py",
        args=(),
        log_name="backup.log",
    ),
    VpsScheduledJob(
        job_id="weekly_wal_maintenance",
        description="Weekly SQLite WAL checkpoint and log retention cleanup",
        cron_expr="30 3 * * 0",
        systemd_on_calendar="Sun *-*-* 03:30:00",
        script_relpath="scripts/vps_maintenance.py",
        args=(),
        log_name="maintenance.log",
    ),
    VpsScheduledJob(
        job_id="daily_handoff_resume",
        description="Daily safe auto-resume for 72h+ stale non-protected paused chats",
        cron_expr="0 4 * * *",
        systemd_on_calendar="*-*-* 04:00:00",
        script_relpath="scripts/vps_handoff_audit.py",
        args=("--stale-hours", "72", "--resume-stale"),
        log_name="handoff_audit.log",
    ),
    VpsScheduledJob(
        job_id="daily_dlq_purge",
        description="Daily purge of 30d+ resolved/exhausted delivery DLQ tracker rows",
        cron_expr="15 4 * * *",
        systemd_on_calendar="*-*-* 04:15:00",
        script_relpath="scripts/vps_delivery_audit.py",
        args=("--purge-days", "30"),
        log_name="delivery_audit.log",
    ),
    VpsScheduledJob(
        job_id="weekly_security_harden_audit",
        description="Weekly VPS file-permission and .env secret-hygiene audit",
        cron_expr="45 4 * * 1",
        systemd_on_calendar="Mon *-*-* 04:45:00",
        script_relpath="scripts/vps_harden.py",
        args=("--audit-only",),
        log_name="security_audit.log",
    ),
)

_JOBS_BY_ID: Dict[str, VpsScheduledJob] = {j.job_id: j for j in DEFAULT_VPS_JOBS}


def _select_jobs(enabled_jobs: Optional[Iterable[str]] = None) -> List[VpsScheduledJob]:
    if enabled_jobs is None:
        return list(DEFAULT_VPS_JOBS)
    selected: List[VpsScheduledJob] = []
    for raw_id in enabled_jobs:
        jid = str(raw_id).strip()
        if jid not in _JOBS_BY_ID:
            raise ValueError(f"Unknown VPS job_id: {jid!r}")
        selected.append(_JOBS_BY_ID[jid])
    return selected


def validate_vps_paths(
    project_root: str | Path,
    *,
    python_bin: Optional[str | Path] = None,
    enabled_jobs: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Validate project root, Python venv interpreter, and all scheduled script paths."""
    root = Path(project_root).resolve()
    py_path = Path(python_bin) if python_bin else (root / "venv" / "bin" / "python")
    jobs = _select_jobs(enabled_jobs)

    missing_scripts: List[str] = []
    verified_scripts: List[str] = []
    for job in jobs:
        script_path = root / job.script_relpath
        if script_path.is_file():
            verified_scripts.append(job.script_relpath)
        else:
            missing_scripts.append(job.script_relpath)

    return {
        "valid": root.is_dir() and len(missing_scripts) == 0,
        "project_root": str(root),
        "python_bin": str(py_path),
        "python_bin_exists": py_path.is_file(),
        "job_count": len(jobs),
        "verified_scripts": verified_scripts,
        "missing_scripts": missing_scripts,
    }


def render_managed_crontab_block(
    project_root: str | Path,
    *,
    python_bin: Optional[str | Path] = None,
    log_dir: Optional[str | Path] = None,
    enabled_jobs: Optional[Iterable[str]] = None,
) -> str:
    """Render an idempotent, flock-guarded crontab block for Ubuntu VPS."""
    root = Path(project_root).resolve()
    py_path = Path(python_bin) if python_bin else (root / "venv" / "bin" / "python")
    logs = Path(log_dir) if log_dir else (root / "data" / "logs")
    jobs = _select_jobs(enabled_jobs)

    lines: List[str] = [
        BLOCK_START,
        "# Managed by scripts/vps_cron_setup.py — do not edit inside markers manually",
    ]
    for job in jobs:
        script_abs = root / job.script_relpath
        lock_file = f"/tmp/omni_ai_hub_{job.job_id}.lock"
        log_file = logs / job.log_name
        cmd_parts = [shlex.quote(str(py_path)), shlex.quote(str(script_abs))]
        cmd_parts.extend(shlex.quote(a) for a in job.args)
        inner_cmd = " ".join(cmd_parts)
        mkdir_logs = f"mkdir -p {shlex.quote(str(logs))}"
        full_cmd = (
            f"{mkdir_logs} && /usr/bin/flock -n {shlex.quote(lock_file)} "
            f"{inner_cmd} >> {shlex.quote(str(log_file))} 2>&1"
        )
        lines.append(f"# {job.job_id}: {job.description}")
        lines.append(f"{job.cron_expr} {full_cmd}")
    lines.append(BLOCK_END)
    return "\n".join(lines) + "\n"


def remove_managed_crontab_block(existing_crontab: str) -> str:
    """Strip only the Omni AI Hub managed crontab block, preserving all user lines."""
    pattern = re.compile(
        rf"(?m)^{re.escape(BLOCK_START)}\n.*?^{re.escape(BLOCK_END)}\n?",
        re.DOTALL,
    )
    cleaned = pattern.sub("", existing_crontab or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return (cleaned + "\n") if cleaned else ""


def merge_crontab_text(existing_crontab: str, managed_block: str) -> str:
    """Idempotently replace or append the managed crontab block without touching user entries."""
    base = remove_managed_crontab_block(existing_crontab)
    block = managed_block.strip() + "\n"
    if not base:
        return block
    return base.rstrip("\n") + "\n\n" + block


def render_systemd_service_and_timer(
    job_id: str,
    project_root: str | Path,
    *,
    user: str = "ubuntu",
    python_bin: Optional[str | Path] = None,
) -> Tuple[str, str]:
    """Generate a hardened (service_text, timer_text) pair for systemd on Ubuntu VPS."""
    if job_id not in _JOBS_BY_ID:
        raise ValueError(f"Unknown VPS job_id: {job_id!r}")
    job = _JOBS_BY_ID[job_id]
    root = Path(project_root).resolve()
    py_path = Path(python_bin) if python_bin else (root / "venv" / "bin" / "python")
    script_abs = root / job.script_relpath
    exec_parts = [str(py_path), str(script_abs), *job.args]
    exec_start = " ".join(shlex.quote(p) for p in exec_parts)

    service_text = (
        "[Unit]\n"
        f"Description=Omni AI Hub — {job.description}\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"User={user}\n"
        f"WorkingDirectory={root}\n"
        f"ExecStart={exec_start}\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "ProtectSystem=strict\n"
        f"ReadWritePaths={root / 'data'}\n"
    )

    timer_text = (
        "[Unit]\n"
        f"Description=Timer for Omni AI Hub — {job.description}\n\n"
        "[Timer]\n"
        f"OnCalendar={job.systemd_on_calendar}\n"
        "Persistent=true\n"
        "RandomizedDelaySec=60\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service_text, timer_text
