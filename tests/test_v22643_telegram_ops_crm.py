"""Tests for v2.26.43 — Telegram Remote Ops (/hours, /backup) & CRM Tag/Note (/tag, /note)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__, backup_manager, telegram_commands
from app.database import Database
from app.main import create_app


def test_v22643_version_catalog_help_and_api(tmp_path: Path):
    assert __version__ >= "2.26.43"
    cmds = [item["cmd"] for item in telegram_commands.get_command_catalog()]
    assert "/hours [on|off|holiday <date>]" in cmds
    assert "/backup [now]" in cmds
    assert "/tag <id> <tags|clear>" in cmds
    assert "/note <id> <text|clear>" in cmds

    db = Database(tmp_path / "tg43_help.db")
    act, reply = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert act == "help"
    assert "/hours" in reply
    assert "/backup" in reply
    assert "/tag" in reply
    assert "/note" in reply

    app = create_app(db_path=tmp_path / "tg43_api.db")
    client = TestClient(app)
    assert client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    ).status_code == 200
    r = client.get("/api/telegram/commands")
    assert r.status_code == 200
    api_cmds = [item["cmd"] for item in r.json()["commands"]]
    assert "/hours [on|off|holiday <date>]" in api_cmds
    assert "/backup [now]" in api_cmds
    assert "/tag <id> <tags|clear>" in api_cmds
    assert "/note <id> <text|clear>" in api_cmds


def test_telegram_hours_and_holiday_controls(tmp_path: Path):
    db = Database(tmp_path / "tg43_hours.db")

    # Status readout
    act0, txt0 = asyncio.run(telegram_commands.handle_admin_command(db, "/hours"))
    assert act0 == "hours_status"
    assert "[অফিস সময়সূচী]" in txt0

    # Toggle on & off
    act_on, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/hours on"))
    assert act_on == "hours_on"
    assert db.get_all_settings(masked=False)["business_hours_enabled"] == "true"

    act_off, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/hours off"))
    assert act_off == "hours_off"
    assert db.get_all_settings(masked=False)["business_hours_enabled"] == "false"

    # Invalid subcommand & invalid date
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/hours bogus"))[0] == "hours_invalid"
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/hours holiday"))[0] == "hours_invalid"
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/hours holiday 2027-99-99"))[0] == "hours_invalid"

    # Add explicit holiday & today holiday
    act_h1, txt_h1 = asyncio.run(telegram_commands.handle_admin_command(db, "/hours holiday 2027-03-20"))
    assert act_h1 == "hours_holiday_added"
    assert "2027-03-20" in txt_h1
    cfg = db.get_all_settings(masked=False)
    assert cfg["business_hours_enabled"] == "true"
    assert "2027-03-20" in cfg["business_hours_closed_dates"]

    act_ht, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/hours holiday today"))
    assert act_ht == "hours_holiday_added"

    # Status displays configured holidays
    act_st, txt_st = asyncio.run(telegram_commands.handle_admin_command(db, "/hours"))
    assert act_st == "hours_status"
    assert "2027-03-20" in txt_st

    # Clear holiday
    act_clr, txt_clr = asyncio.run(telegram_commands.handle_admin_command(db, "/hours clear_holiday 2027-03-20"))
    assert act_clr == "hours_holiday_cleared"
    assert "মুছে ফেলা হয়েছে" in txt_clr
    assert "2027-03-20" not in db.get_all_settings(masked=False)["business_hours_closed_dates"]


def test_telegram_backup_list_and_create(tmp_path: Path):
    db = Database(tmp_path / "tg43_backup.db")

    # Empty list initially
    act0, txt0 = asyncio.run(telegram_commands.handle_admin_command(db, "/backup"))
    assert act0 == "backup_list"
    assert "/backup now" in txt0

    # Invalid subcommand
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/backup unknown"))[0] == "backup_invalid"

    # Create on-demand verified SQLite backup
    act_now, txt_now = asyncio.run(telegram_commands.handle_admin_command(db, "/backup now"))
    assert act_now == "backup_created"
    assert "omni_ai_hub_" in txt_now
    assert "SHA256:" in txt_now

    # Backup file exists & /backup lists it
    bdir = backup_manager.get_backup_dir(db.db_path)
    backups = backup_manager.list_backups(bdir)
    assert len(backups) == 1
    assert backups[0]["filename"].endswith(".db.gz")

    act1, txt1 = asyncio.run(telegram_commands.handle_admin_command(db, "/backup"))
    assert act1 == "backup_list"
    assert backups[0]["filename"] in txt1


def test_telegram_tag_and_note_crm_commands(tmp_path: Path):
    db = Database(tmp_path / "tg43_crm.db")
    wa = db.upsert_contact("whatsapp", "8801711223344", "Kamrul Hasan")

    # /tag validation & missing contact
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/tag"))[0] == "tag_invalid"
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/tag 9999 VIP"))[0] == "tag_not_found"

    # Set tags (deduplicated & normalized)
    act_t1, txt_t1 = asyncio.run(telegram_commands.handle_admin_command(db, f"/tag {wa['id']} VIP, Friday, vip"))
    assert act_t1 == "tag_updated"
    assert "VIP,Friday" in txt_t1
    assert db.get_contact(wa["id"])["tags"] == "VIP,Friday"

    # Clear tags
    act_t2, txt_t2 = asyncio.run(telegram_commands.handle_admin_command(db, f"/tag {wa['id']} clear"))
    assert act_t2 == "tag_updated"
    assert "সব ট্যাগ মুছে" in txt_t2
    assert db.get_contact(wa["id"])["tags"] == ""

    # /note validation & missing contact
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/note"))[0] == "note_invalid"
    assert asyncio.run(telegram_commands.handle_admin_command(db, "/note 9999 hello"))[0] == "note_not_found"

    # Set & clear note
    act_n1, txt_n1 = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/note {wa['id']} শুক্রবার বিকাল ৪টায় অপারেশন কনফার্ম")
    )
    assert act_n1 == "note_updated"
    assert "শুক্রবার বিকাল ৪টায়" in txt_n1
    assert "শুক্রবার বিকাল ৪টায়" in db.get_contact(wa["id"])["notes"]

    act_n2, txt_n2 = asyncio.run(telegram_commands.handle_admin_command(db, f"/note {wa['id']} clear"))
    assert act_n2 == "note_updated"
    assert "নোট মুছে" in txt_n2
    assert db.get_contact(wa["id"])["notes"] == ""
