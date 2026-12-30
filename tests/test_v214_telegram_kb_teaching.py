"""Tests for v2.14.0 Two-Way Telegram Knowledge-Gap Remediation & Quick KB Teaching."""

from __future__ import annotations

import asyncio

from app import __version__, knowledge_gaps, telegram_commands
from app.database import Database


def _seed_gap(db: Database, question: str, ai_reply: str) -> int:
    contact = db.upsert_contact("whatsapp", "8801711000214", "Sajjad Hossain")
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        content=question,
    )
    db.record_message(
        contact_id=contact["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        content=ai_reply,
    )
    asyncio.run(knowledge_gaps.scan_and_alert_knowledge_gaps(db))
    gaps = knowledge_gaps.list_open_knowledge_gaps(db, min_occurrences=1, limit=10)
    assert gaps
    return gaps[0]["id"]


def test_version_at_least_2_14_0():
    parts = tuple(int(p) for p in __version__.split("."))
    assert parts >= (2, 14, 0)


def test_telegram_gaps_and_teach_promotes_to_kb(tmp_path):
    db = Database(tmp_path / "test_v214_teach.db")
    gap_id = _seed_gap(
        db,
        "শনিবার সকালে কি খতনার সিরিয়াল দেওয়া যাবে?",
        "দুঃখিত, এই বিষয়ে আমার সঠিক তথ্য জানা নেই।",
    )

    # /status includes open knowledge gaps count
    action_st, reply_st = asyncio.run(telegram_commands.handle_admin_command(db, "/status"))
    assert action_st == "status"
    assert "ওপেন Knowledge Gaps: 1" in reply_st

    # /gaps lists the open gap with ID
    action_g, reply_g = asyncio.run(telegram_commands.handle_admin_command(db, "/gaps"))
    assert action_g == "gaps"
    assert f"#{gap_id}" in reply_g
    assert "/teach" in reply_g

    # Invalid /teach format rejected cleanly
    bad_action, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/teach abc"))
    assert bad_action == "teach_invalid"

    # Valid /teach promotes multi-line Bengali answer directly into Knowledge Base
    ans = "হ্যাঁ, শনিবার সকাল ৯টা থেকে দুপুর ১টা পর্যন্ত সিরিয়াল দেওয়া যায়।\nঠিকানা: কাটখাল, মিঠামইন, কিশোরগঞ্জ।"
    action_t, reply_t = asyncio.run(
        telegram_commands.handle_admin_command(db, f"/teach {gap_id} {ans}")
    )
    assert action_t == "teach"
    assert f"Gap #{gap_id}" in reply_t

    # Queue is now empty and KB entry is persisted
    assert knowledge_gaps.list_open_knowledge_gaps(db) == []
    kb_items = db.list_kb(only_enabled=True)
    assert any("কাটখাল, মিঠামইন, কিশোরগঞ্জ" in item["content"] for item in kb_items)


def test_telegram_dismiss_and_not_found(tmp_path):
    db = Database(tmp_path / "test_v214_dismiss.db")
    gap_id = _seed_gap(
        db,
        "আপনাদের কি এম্বুলেন্স আছে?",
        "এই তথ্যটি আমার জানা নেই, সরাসরি কল করুন।",
    )

    bad_action, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/dismiss"))
    assert bad_action == "dismiss_invalid"

    action_d, reply_d = asyncio.run(telegram_commands.handle_admin_command(db, f"/dismiss {gap_id}"))
    assert action_d == "dismiss"
    assert f"#{gap_id}" in reply_d
    assert knowledge_gaps.list_open_knowledge_gaps(db) == []

    miss_action, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/dismiss 99999"))
    assert miss_action == "dismiss_not_found"


def test_telegram_quick_kb_add_and_help(tmp_path):
    db = Database(tmp_path / "test_v214_kb.db")

    # Missing pipe separator rejected
    bad_action, _ = asyncio.run(telegram_commands.handle_admin_command(db, "/kb শুধু টাইটেল"))
    assert bad_action == "kb_invalid"

    # Valid /kb creates enabled KB entry with auto-extracted keywords
    action_kb, reply_kb = asyncio.run(
        telegram_commands.handle_admin_command(
            db,
            "/kb বুকিং কনফার্মেশন | কনফার্ম করতে বাবুর নাম, বয়স ও মোবাইল নম্বর পাঠিয়ে দিন।",
        )
    )
    assert action_kb == "kb_added"
    assert "বুকিং কনফার্মেশন" in reply_kb

    kb_items = db.list_kb(only_enabled=True)
    matched = [k for k in kb_items if k["title"] == "বুকিং কনফার্মেশন"]
    assert len(matched) == 1
    assert matched[0]["category"] == "Telegram-QuickKB"
    assert matched[0]["keywords"]

    # /help documents all new commands
    action_h, reply_h = asyncio.run(telegram_commands.handle_admin_command(db, "/help"))
    assert action_h == "help"
    for cmd in ("/gaps", "/teach", "/dismiss", "/kb"):
        assert cmd in reply_h
