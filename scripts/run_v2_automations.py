#!/usr/bin/env python3
"""Docker-free CLI automation runner for OmniAI Hub v2.12+.

Intended to be invoked periodically by Ubuntu systemd timer (omni-ai-hub-followup.timer)
or manually from SSH to:
  1. Poll & execute authorized two-way Telegram Admin remote commands.
  2. Sync self-improving Admin adaptive memory from recent chats.
  3. Auto-retry recent failed outbound AI messages with exponential backoff.
  4. Dispatch due Warm/Hot autonomous follow-ups (respecting quiet night hours).
  5. Dispatch pre-visit appointment reminders & morning Telegram roster.
  6. Dispatch post-visit care check-ins for recently completed appointments/orders.
  7. Monitor Human-Takeover SLA wait times & auto-resume stale resolved pauses.
  8. Scan for recurring Knowledge-Base gaps & alert Admin on Telegram.
  9. Send the daily evening Bengali Executive Digest to Telegram (once per day).
 10. Send the weekly Friday Bengali Growth & Conversion Report to Telegram (once per week).
 11. Run the proactive VPS Ops Watchdog & SQLite passive WAL checkpoint.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import (
    adaptive_memory,
    appointment_reminders,
    config,
    daily_digest,
    followup_engine,
    knowledge_gaps,
    ops_watchdog,
    post_visit_care,
    retry_queue,
    sla_monitor,
    telegram_commands,
    weekly_report,
)
from app.database import Database


async def run_cycle(
    db: Database,
    *,
    do_telegram_commands: bool = True,
    do_sync_memory: bool = True,
    do_retry_failed: bool = True,
    do_followups: bool = True,
    do_appointment_reminders: bool = True,
    do_post_visit_care: bool = True,
    do_sla_monitor: bool = True,
    do_knowledge_gaps: bool = True,
    do_digest: bool = True,
    do_weekly_report: bool = True,
    do_ops_watchdog: bool = True,
    force_digest: bool = False,
    force_weekly_report: bool = False,
    ignore_quiet_hours: bool = False,
) -> dict[str, Any]:
    """Execute one non-blocking automation cycle and return a structured JSON report."""
    report: dict[str, Any] = {}

    if do_telegram_commands:
        report["telegram_commands"] = await telegram_commands.process_telegram_commands(db)

    if do_sync_memory:
        report["adaptive_memory_synced"] = adaptive_memory.sync_adaptive_memory(db)

    if do_retry_failed:
        report["failed_retries"] = await retry_queue.process_failed_outbound_retries(db)

    if do_followups:
        report["followups"] = await followup_engine.process_due_followups(
            db,
            ignore_quiet_hours=ignore_quiet_hours,
        )

    if do_appointment_reminders:
        report["appointment_reminders"] = await appointment_reminders.process_appointment_reminders(
            db,
            ignore_quiet_hours=ignore_quiet_hours,
        )

    if do_post_visit_care:
        report["post_visit_care"] = await post_visit_care.process_post_visit_care(
            db,
            ignore_quiet_hours=ignore_quiet_hours,
        )

    if do_sla_monitor:
        report["sla_monitor"] = await sla_monitor.run_sla_monitor(db)

    if do_knowledge_gaps:
        report["knowledge_gaps"] = await knowledge_gaps.scan_and_alert_knowledge_gaps(db)

    if do_digest or force_digest:
        report["daily_digest"] = await daily_digest.send_daily_digest_if_due(
            db,
            force=force_digest,
        )

    if do_weekly_report or force_weekly_report:
        report["weekly_report"] = await weekly_report.send_weekly_report_if_due(
            db,
            force=force_weekly_report,
        )

    if do_ops_watchdog:
        report["ops_watchdog"] = await ops_watchdog.run_ops_watchdog(db)

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OmniAI Hub v2.12 Autonomous Scheduler, Telegram Commands, Knowledge-Gap Detector, SLA Watchdog & Reports"
    )
    parser.add_argument("--db-path", default=str(config.DB_PATH), help="Path to SQLite database file")
    parser.add_argument("--all", action="store_true", help="Run all autonomous background jobs")
    parser.add_argument("--telegram-commands", action="store_true", help="Poll and execute authorized Telegram Admin commands")
    parser.add_argument("--sync-memory", action="store_true", help="Sync self-improving Admin adaptive memory")
    parser.add_argument("--retry-failed", action="store_true", help="Auto-retry recent failed outbound AI messages")
    parser.add_argument("--followups", action="store_true", help="Dispatch due autonomous follow-ups")
    parser.add_argument("--appointment-reminders", action="store_true", help="Dispatch due pre-visit appointment reminders & morning roster")
    parser.add_argument("--post-visit-care", action="store_true", help="Dispatch post-visit care check-ins for completed leads")
    parser.add_argument("--sla-monitor", action="store_true", help="Check Human-Takeover SLA wait times & auto-resume stale pauses")
    parser.add_argument("--knowledge-gaps", action="store_true", help="Scan for recurring unanswered questions & alert Admin")
    parser.add_argument("--digest", action="store_true", help="Send daily executive digest if due")
    parser.add_argument("--weekly-report", action="store_true", help="Send weekly executive growth report if due")
    parser.add_argument("--ops-watchdog", action="store_true", help="Run proactive VPS ops watchdog & SQLite WAL maintenance")
    parser.add_argument("--force-digest", action="store_true", help="Force-send daily digest immediately")
    parser.add_argument("--force-weekly-report", action="store_true", help="Force-send weekly growth report immediately")
    parser.add_argument("--ignore-quiet-hours", action="store_true", help="Bypass 10 PM-8 AM quiet-hours guard")
    args = parser.parse_args(argv)

    run_all = args.all or not any(
        (
            args.telegram_commands,
            args.sync_memory,
            args.retry_failed,
            args.followups,
            args.appointment_reminders,
            args.post_visit_care,
            args.sla_monitor,
            args.knowledge_gaps,
            args.digest,
            args.weekly_report,
            args.ops_watchdog,
            args.force_digest,
            args.force_weekly_report,
        )
    )
    db = Database(args.db_path)

    report = asyncio.run(
        run_cycle(
            db,
            do_telegram_commands=run_all or args.telegram_commands,
            do_sync_memory=run_all or args.sync_memory,
            do_retry_failed=run_all or args.retry_failed,
            do_followups=run_all or args.followups,
            do_appointment_reminders=run_all or args.appointment_reminders,
            do_post_visit_care=run_all or args.post_visit_care,
            do_sla_monitor=run_all or args.sla_monitor,
            do_knowledge_gaps=run_all or args.knowledge_gaps,
            do_digest=run_all or args.digest,
            do_weekly_report=run_all or args.weekly_report,
            do_ops_watchdog=run_all or args.ops_watchdog,
            force_digest=args.force_digest,
            force_weekly_report=args.force_weekly_report,
            ignore_quiet_hours=args.ignore_quiet_hours,
        )
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
