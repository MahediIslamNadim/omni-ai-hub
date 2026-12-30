"""Pytest suite for OmniAI Hub v2.4.0 — Proactive VPS Ops Watchdog & SQLite Auto-Maintenance."""

from __future__ import annotations

import asyncio
import os
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import __version__, backup_manager, ops_watchdog
from app.database import Database
from scripts.run_v2_automations import run_cycle

_DiskUsage = namedtuple("usage", ["total", "used", "free"])


def _gb(n: float) -> int:
    return int(n * 1024 * 1024 * 1024)


def test_version_is_at_least_2_4_0() -> None:
    assert tuple(int(p) for p in __version__.split(".")) >= (2, 4, 0)


def test_healthy_vps_passes_and_runs_wal_checkpoint(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "ops_healthy.db"))
    db.update_settings({"telegram_bot_token": "123:tok", "telegram_chat_id": "999"})

    healthy_disk = lambda _p: _DiskUsage(total=_gb(40), used=_gb(10), free=_gb(30))
    with patch("app.ops_watchdog.telegram_client.send_telegram_alert", new=AsyncMock()) as mock_tg:
        res = asyncio.run(
            ops_watchdog.run_ops_watchdog(
                db,
                disk_usage_fn=healthy_disk,
                backup_dir=tmp_path / "backups",
            )
        )
        assert res["enabled"] is True
        assert res["status"] == "healthy"
        assert res["sqlite"]["integrity_ok"] is True
        assert res["alerts_triggered"] == []
        assert res["telegram_sent"] is False
        assert mock_tg.await_count == 0


def test_disk_low_alert_cooldown_and_recovery_notification(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "ops_disk.db"))
    db.update_settings(
        {
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "ops_disk_min_free_percent": "15",
            "ops_alert_cooldown_minutes": "360",
        }
    )

    t0 = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    low_disk = lambda _p: _DiskUsage(total=_gb(20), used=_gb(18.5), free=_gb(1.5))
    ok_disk = lambda _p: _DiskUsage(total=_gb(20), used=_gb(10), free=_gb(10))

    with patch("app.ops_watchdog.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        # 1. First detection triggers Telegram alert
        r1 = asyncio.run(
            ops_watchdog.run_ops_watchdog(db, now_utc=t0, disk_usage_fn=low_disk, backup_dir=tmp_path / "b")
        )
        assert r1["status"] == "degraded"
        assert r1["alerts_triggered"] == ["disk_low"]
        assert r1["telegram_sent"] is True
        assert mock_tg.await_count == 1
        assert "VPS ডিস্ক স্পেস" in mock_tg.await_args.kwargs["text"]

        # 2. 10 minutes later (within 6h cooldown) -> suppressed, no duplicate Telegram spam
        r2 = asyncio.run(
            ops_watchdog.run_ops_watchdog(
                db,
                now_utc=t0 + timedelta(minutes=10),
                disk_usage_fn=low_disk,
                backup_dir=tmp_path / "b",
            )
        )
        assert r2["alerts_triggered"] == []
        assert r2["suppressed_by_cooldown"] == 1
        assert r2["telegram_sent"] is False
        assert mock_tg.await_count == 1

        # 3. Disk freed -> sends green recovery alert
        r3 = asyncio.run(
            ops_watchdog.run_ops_watchdog(
                db,
                now_utc=t0 + timedelta(minutes=25),
                disk_usage_fn=ok_disk,
                backup_dir=tmp_path / "b",
            )
        )
        assert r3["status"] == "healthy"
        assert r3["recovered"] == ["disk_low"]
        assert r3["telegram_sent"] is True
        assert mock_tg.await_count == 2
        assert "VPS OPS RECOVERED" in mock_tg.await_args.kwargs["text"]


def test_outbound_failure_spike_and_stale_backup_detection(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "ops_spike.db"))
    db.update_settings(
        {
            "telegram_bot_token": "123:tok",
            "telegram_chat_id": "999",
            "ops_outbound_failure_spike_threshold": "3",
            "ops_backup_max_age_hours": "24",
        }
    )

    # Create a backup file and backdate its mtime by 48 hours
    bdir = tmp_path / "backups"
    snap = backup_manager.create_sqlite_backup(db.db_path, bdir, compress=True)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=48)).timestamp()
    os.utime(snap["path"], (old_ts, old_ts))

    # Record 3 recent failed outbound messages
    c = db.upsert_contact("whatsapp", "8801711888999", "Patient")
    for idx in range(3):
        db.record_message(
            contact_id=c["id"],
            platform="whatsapp",
            direction="outbound",
            sender_type="ai",
            content=f"Reply {idx}",
            status="failed",
            error_detail="502 Bad Gateway",
        )

    ok_disk = lambda _p: _DiskUsage(total=_gb(40), used=_gb(10), free=_gb(30))
    with patch("app.ops_watchdog.telegram_client.send_telegram_alert", new=AsyncMock(return_value={"ok": True})) as mock_tg:
        res = asyncio.run(
            ops_watchdog.run_ops_watchdog(db, disk_usage_fn=ok_disk, backup_dir=bdir)
        )
        assert res["status"] == "degraded"
        assert set(res["alerts_triggered"]) == {"backup_stale", "outbound_failure_spike"}
        assert res["outbound_failures_60m"] == 3
        assert res["backups"]["latest_age_hours"] >= 47.0
        assert res["telegram_sent"] is True
        assert mock_tg.await_count == 1


def test_run_cycle_includes_ops_watchdog_report(tmp_path: Path) -> None:
    db = Database(str(tmp_path / "ops_cycle.db"))
    report = asyncio.run(
        run_cycle(
            db,
            do_sync_memory=False,
            do_retry_failed=False,
            do_followups=False,
            do_digest=False,
            do_ops_watchdog=True,
        )
    )
    assert "ops_watchdog" in report
    assert report["ops_watchdog"]["enabled"] is True
    assert report["ops_watchdog"]["sqlite"]["integrity_ok"] is True
