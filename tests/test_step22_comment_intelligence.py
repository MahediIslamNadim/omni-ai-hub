"""Tests for Step 22: Comment-to-DM Muslim Adab, Messenger formatting, wildcard safety guard, and FB comment lead capture."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app import comment_automation, meta_client, telegram_client
from app.database import Database


def test_comment_to_dm_enforces_salam_and_strips_markdown_in_dm(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "step22_salam.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "comment_automation_enabled": "true",
            "messenger_page_token": "FB_PAGE_TOKEN",
            "auto_handoff_enabled": "true",
        }
    )
    db.create_comment_rule(
        name="Price Inquiry",
        keywords="দাম,খরচ,ফি",
        public_reply="ধন্যবাদ {name}! আপনার ইনবক্স চেক করুন।",
        private_dm="**কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার**\n- আধুনিক ব্যথামুক্ত পদ্ধতি\n- প্রতিদিন সকাল ৯টা–রাত ৯টা",
        enabled=True,
    )

    sent_public: list[str] = []
    sent_dm: list[str] = []

    async def fake_public(**kwargs):
        sent_public.append(kwargs["message"])
        return "pub_22"

    async def fake_dm(**kwargs):
        sent_dm.append(kwargs["text"])
        return "dm_22"

    monkeypatch.setattr(meta_client, "reply_to_facebook_comment", fake_public)
    monkeypatch.setattr(meta_client, "send_messenger_private_reply", fake_dm)

    comment = comment_automation.InboundComment(
        page_id="page_100",
        post_id="page_100_post_1",
        comment_id="c_salam_22",
        parent_id="page_100_post_1",
        sender_id="fb_user_22",
        sender_name="মাহমুদ ভাই",
        message="আসসালামু আলাইকুম, মুসলমানি করতে কত খরচ?",
    )
    ok = asyncio.run(comment_automation.process_facebook_comment(db, comment))
    assert ok is True
    assert len(sent_public) == 1
    assert len(sent_dm) == 1
    assert sent_public[0].startswith("ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ!")
    assert "মাহমুদ ভাই" in sent_public[0]
    assert sent_dm[0].startswith("ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ!")
    assert "• আধুনিক ব্যথামুক্ত পদ্ধতি" in sent_dm[0]
    assert "**" not in sent_dm[0]


def test_wildcard_comment_rule_skips_promo_and_alerts_telegram_on_medical_urgent(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "step22_guard.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "comment_automation_enabled": "true",
            "messenger_page_token": "FB_PAGE_TOKEN",
            "auto_handoff_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_alerts_enabled": "true",
            "telegram_alert_on_handoff": "true",
            "telegram_bot_token": "123456:TEST_TOKEN",
            "telegram_chat_id": "999888",
        }
    )
    db.create_comment_rule(
        name="Catch-All Promo",
        keywords="*",
        public_reply="ইনবক্সে মেসেজ দিয়েছি {name}!",
        private_dm="আমাদের অফার দেখতে রিপ্লাই দিন।",
        enabled=True,
    )

    public_called = {"count": 0}
    dm_called = {"count": 0}
    alerts: list[str] = []

    async def fake_public(**kwargs):
        public_called["count"] += 1
        return "pub"

    async def fake_dm(**kwargs):
        dm_called["count"] += 1
        return "dm"

    async def fake_tg(**kwargs):
        alerts.append(kwargs["text"])
        return {"ok": True}

    monkeypatch.setattr(meta_client, "reply_to_facebook_comment", fake_public)
    monkeypatch.setattr(meta_client, "send_messenger_private_reply", fake_dm)
    monkeypatch.setattr(telegram_client, "send_telegram_alert", fake_tg)

    comment = comment_automation.InboundComment(
        page_id="page_100",
        post_id="page_100_post_2",
        comment_id="c_urgent_22",
        parent_id="page_100_post_2",
        sender_id="fb_user_urgent",
        sender_name="নাজমুল ভাই",
        message="মুসলমানির পর আজকে হালকা রক্ত পড়ছে, দ্রুত ডাক্তারের নাম্বার দিন!",
    )
    ok = asyncio.run(comment_automation.process_facebook_comment(db, comment))
    assert ok is False
    assert public_called["count"] == 0
    assert dm_called["count"] == 0
    assert len(alerts) == 1
    assert "🩺🚨 [URGENT MEDICAL HANDOFF]" in alerts[0]
    assert "FB Comment:" in alerts[0]


def test_comment_captures_appointment_lead_and_alerts_telegram_even_without_rule(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "step22_lead.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "comment_automation_enabled": "true",
            "lead_capture_enabled": "true",
            "business_name": "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার",
            "telegram_alerts_enabled": "true",
            "telegram_alert_on_order": "true",
            "telegram_bot_token": "123456:TEST_TOKEN",
            "telegram_chat_id": "999888",
        }
    )

    alerts: list[str] = []

    async def fake_tg(**kwargs):
        alerts.append(kwargs["text"])
        return {"ok": True}

    monkeypatch.setattr(telegram_client, "send_telegram_alert", fake_tg)

    comment = comment_automation.InboundComment(
        page_id="page_100",
        post_id="page_100_post_3",
        comment_id="c_lead_22",
        parent_id="page_100_post_3",
        sender_id="fb_user_lead",
        sender_name="জাহিদুল ইসলাম",
        message="সিরিয়াল লাগবে, ছেলের বয়স ৪ বছর, শুক্রবার, কাটখাল মিঠামইন, 01711998877",
    )
    asyncio.run(comment_automation.process_facebook_comment(db, comment))

    leads = db.list_leads(limit=10)
    assert len(leads) == 1
    assert leads[0]["lead_type"] == "appointment"
    assert leads[0]["phone"] == "01711998877"
    assert "কাটখাল" in leads[0]["address"]
    assert "[FB Comment]" in leads[0]["notes"]
    assert len(alerts) == 1
    assert "🩺 [NEW APPOINTMENT]" in alerts[0]
