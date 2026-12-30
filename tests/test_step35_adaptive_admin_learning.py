"""Tests for v1.35.0 — Self-Improving 3-Tier Adaptive Memory & Admin Reply Learning."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from app import adaptive_memory, llm_client, processor
from app.database import Database


def _make_db(tmp_path: Path) -> Database:
    return Database(str(tmp_path / "test_step35.db"))


def test_price_extraction_bengali_and_english():
    assert "3500 টাকা" in adaptive_memory.extract_prices("ভাইয়া ডিভাইস পদ্ধতিতে খরচ ৩৫০০ টাকা পড়বে।")
    assert "4500 টাকা" in adaptive_memory.extract_prices("Total fee is 4,500 tk with medicine.")
    assert "3000 টাকা" in adaptive_memory.extract_prices("আপনার জন্য ডিসকাউন্ট দিয়ে ফি ৳3000 রাখবো।")
    # Phone numbers must NOT be mistaken for prices
    assert adaptive_memory.extract_prices("আমার নাম্বার 01712345678") == []


def test_admin_reply_tracing_locks_commitments_and_learns_global_qa(tmp_path: Path):
    db = _make_db(tmp_path)
    contact_a = db.upsert_contact("whatsapp", "8801711111111", "Md Rahim")
    contact_b = db.upsert_contact("messenger", "555666777888", "Kamrul Hasan")

    # Contact A asks about price & location, Admin replies directly (human)
    db.record_message(
        contact_id=contact_a["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id=None,
        content="ভাইয়া কাটখাল মিঠামইন কিশোরগঞ্জে ডিভাইস মুসলমানির খরচ কত?",
    )
    db.record_message(
        contact_id=contact_a["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id=None,
        content="ওয়ালাইকুম আসসালাম! জি ভাই, কাটখাল বাজার মিঠামইন কিশোরগঞ্জে আমাদের সেন্টার। আপনার ছেলের জন্য বিশেষ ছাড়ে ৩৫০০ টাকা রাখবো, শুক্রবার সকাল ১০টায় চলে আসবেন ইনশাআল্লাহ।",
    )
    db.record_message(
        contact_id=contact_a["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id=None,
        content="ব্যথা কি বেশি হয়?",
    )
    db.record_message(
        contact_id=contact_a["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id=None,
        content="জি ভাই, একদমই ব্যথা হয় না ইনশাআল্লাহ, সেলাই ছাড়াই ১০ মিনিটে হয়ে যায়।",
    )

    processed = adaptive_memory.sync_adaptive_memory(db)
    assert processed == 4
    # Second incremental sync processes 0 duplicates
    assert adaptive_memory.sync_adaptive_memory(db) == 0

    # Contact A's persistent lifetime memory locked Admin's quoted price & Friday commitment
    mem_a = adaptive_memory.get_contact_long_term_memory(db, contact_a["id"])
    assert mem_a["total_admin_msgs"] == 2
    assert mem_a["facts"].get("admin_quoted_price") == "3500 টাকা"
    assert any("3500 টাকা" in c for c in mem_a["admin_commitments"])

    # Contact B has ZERO personal commitments leaked from Contact A
    mem_b = adaptive_memory.get_contact_long_term_memory(db, contact_b["id"])
    assert mem_b["admin_commitments"] == []

    # Admin Style Profile learned Nadim's authentic Bengali phrasing
    style = adaptive_memory.build_admin_style_profile(db)
    assert style.sample_count == 2
    assert style.preferred_script == "bengali"
    assert any("জি ভাই" in h for h in style.signature_habits)
    assert any("ইনশাআল্লাহ" in h for h in style.signature_habits)

    # Contact B asks a similar pricing/location question -> retrieves Admin's real Q&A example!
    section_b = adaptive_memory.build_adaptive_memory_section(
        db,
        contact_id=contact_b["id"],
        current_user_message="কাটখাল মিঠামইনে খরচ কত পড়বে ভাই?",
    )
    assert "SELF-IMPROVING ADAPTIVE MEMORY" in section_b
    assert "Learned Admin Communication Style" in section_b
    assert "Self-Learned Real Admin Q&A Memory" in section_b
    assert "3500 টাকা" in section_b
    # Contact A's personal promise section must NOT appear as Contact B's personal commitment
    assert "Admin's Direct Quotes & Commitments to THIS Customer" not in section_b


def test_dispatch_ai_reply_uses_admin_commitments_and_learned_style(tmp_path: Path):
    db = _make_db(tmp_path)
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "llm_base_url": "https://example.invalid/v1",
            "llm_model": "test-model",
            "system_prompt": "You are the assistant for Katkhal Device Cosmetic Circumcision Center (Katkhal, Mithamain, Kishoreganj).",
        }
    )

    c = db.upsert_contact("whatsapp", "8801799999999", "Tariqul Islam")
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        external_msg_id="m.1",
        content="ভাইয়া খরচ কত রাখবেন?",
    )
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id="m.2",
        content="জি ভাই, আপনার জন্য ৩২০০ টাকা ফাইনাল রাখলাম, শনিবার সকাল ১১টায় কাটখাল বাজারে চলে আসবেন।",
    )
    db.record_message(
        contact_id=c["id"],
        platform="whatsapp",
        direction="outbound",
        sender_type="human",
        external_msg_id="m.3",
        content="আসসালামু আলাইকুম, জি ভাই কোনো সমস্যা নেই ইনশাআল্লাহ।",
    )

    item = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801799999999",
        sender_name="Tariqul Islam",
        external_msg_id="m.4",
        text="ভাই আমাকে কত টাকা নিয়ে আসতে হবে?",
    )
    processor.ingest_inbound_message_with_record(db, item)

    captured_kwargs: dict[str, Any] = {}

    async def fake_generate_ai_reply(**kwargs: Any) -> llm_client.LLMResult:
        captured_kwargs.update(kwargs)
        return llm_client.LLMResult(reply_text="জি ভাই, ৩২০০ টাকা নিয়ে শনিবার সকাল ১১টায় কাটখাল বাজারে চলে আসবেন।", tokens_used=55, latency_ms=110)

    async def _run() -> None:
        with (
            patch.object(processor.meta_client, "mark_whatsapp_read", new=AsyncMock()),
            patch.object(processor.meta_client, "send_whatsapp_text", new=AsyncMock(return_value=["m.5"])),
            patch.object(processor.llm_client, "generate_ai_reply", new=AsyncMock(side_effect=fake_generate_ai_reply)),
        ):
            await processor.dispatch_ai_reply(db, c["id"], item, merged_count=1)

    asyncio.run(_run())

    sys_prompt = captured_kwargs["settings"]["system_prompt"]
    assert "SELF-IMPROVING ADAPTIVE MEMORY" in sys_prompt
    assert "Admin's Direct Quotes & Commitments to THIS Customer" in sys_prompt
    assert "3200 টাকা" in sys_prompt
    assert "Learned Admin Communication Style" in sys_prompt
