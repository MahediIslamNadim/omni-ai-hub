"""Tests for v1.34.0 — Per-Contact Long-Term Context Memory & Real Contact Identity Resolution."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx

from app import contact_profile, context_memory, llm_client, processor, whatsapp_qr_bridge
from app.database import Database


def _make_db(tmp_path: Path) -> Database:
    db = Database(str(tmp_path / "test_step34.db"))
    return db


def test_whatsapp_phone_formatting_and_name_resolution():
    assert contact_profile.format_phone_display("8801712345678@s.whatsapp.net") == "+880 1712-345678"
    assert contact_profile.format_phone_display("01624025914") == "+880 1624-025914"
    assert contact_profile.format_phone_display("14155551234:12@s.whatsapp.net") == "+14155551234"

    assert contact_profile.resolve_whatsapp_display_name("Md Hasan", "8801712345678") == "Md Hasan"
    assert contact_profile.resolve_whatsapp_display_name("রহিম উদ্দিন", "8801712345678") == "রহিম উদ্দিন"
    assert contact_profile.resolve_whatsapp_display_name("", "8801712345678") == "+880 1712-345678"
    assert contact_profile.resolve_whatsapp_display_name("...", "8801712345678") == "+880 1712-345678"
    assert contact_profile.resolve_whatsapp_display_name("8801712345678", "8801712345678") == "+880 1712-345678"


def test_qr_bridge_payload_uses_real_name_or_formatted_phone():
    evt_named = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {
            "from": "8801712345678@s.whatsapp.net",
            "push_name": "Karim Mia",
            "text": "Assalamu Alaikum",
            "message_id": "m1",
        }
    )
    assert evt_named is not None
    assert evt_named.contact_name == "Karim Mia"

    evt_unnamed = whatsapp_qr_bridge.parse_qr_webhook_payload(
        {
            "from": "8801624025914@s.whatsapp.net",
            "push_name": "",
            "text": "Fee koto?",
            "message_id": "m2",
        }
    )
    assert evt_unnamed is not None
    assert evt_unnamed.contact_name == "+880 1624-025914"


def test_existing_real_name_is_never_overwritten_by_placeholder(tmp_path: Path):
    db = _make_db(tmp_path)
    # First message establishes real name
    first = processor.InboundMessage(
        platform="messenger",
        sender_id="987654321098",
        sender_name="Tanvir Ahmed",
        external_msg_id="mid.1",
        text="Hello",
    )
    res1 = processor.ingest_inbound_message_with_record(db, first)
    assert res1 is not None
    assert res1[0]["display_name"] == "Tanvir Ahmed"

    # Subsequent Messenger webhook arrives with placeholder FB User name
    second = processor.InboundMessage(
        platform="messenger",
        sender_id="987654321098",
        sender_name="FB User 321098",
        external_msg_id="mid.2",
        text="Price koto?",
    )
    res2 = processor.ingest_inbound_message_with_record(db, second)
    assert res2 is not None
    assert res2[0]["display_name"] == "Tanvir Ahmed"


def test_facebook_profile_resolution_and_caching(tmp_path: Path):
    contact_profile.clear_profile_cache()
    db = _make_db(tmp_path)
    db.update_settings({"messenger_page_token": "EAA_TEST_TOKEN"})
    settings = db.get_all_settings(masked=False)

    contact = db.upsert_contact("messenger", "555666777888", "FB User 777888")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={"first_name": "Nusrat", "last_name": "Jahan", "name": "Nusrat Jahan"},
        )

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            updated = await contact_profile.enrich_contact_identity(db, contact, settings, http_client=client)
            assert updated["display_name"] == "Nusrat Jahan"
            assert len(calls) == 1

            # Second call should NOT hit Graph API because real name is already stored
            updated2 = await contact_profile.enrich_contact_identity(db, updated, settings, http_client=client)
            assert updated2["display_name"] == "Nusrat Jahan"
            assert len(calls) == 1

    asyncio.run(_run())


def test_facebook_profile_failure_uses_negative_ttl_cache(tmp_path: Path):
    contact_profile.clear_profile_cache()
    db = _make_db(tmp_path)
    db.update_settings({"messenger_page_token": "EAA_TEST_TOKEN"})
    settings = db.get_all_settings(masked=False)

    contact = db.upsert_contact("messenger", "111222333444", "FB User 333444")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": {"message": "Unsupported get request"}})

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            res1 = await contact_profile.enrich_contact_identity(db, contact, settings, http_client=client)
            assert res1["display_name"] == "FB User 333444"
            assert calls == 1

            # Immediately retrying should hit negative cache, not Graph API
            res2 = await contact_profile.enrich_contact_identity(db, contact, settings, http_client=client)
            assert res2["display_name"] == "FB User 333444"
            assert calls == 1

    asyncio.run(_run())


def test_per_contact_memory_isolation_rolling_summary_and_crm_context(tmp_path: Path):
    db = _make_db(tmp_path)
    contact_a = db.upsert_contact("whatsapp", "8801711111111", "Md Karim")
    contact_b = db.upsert_contact("messenger", "999888777666", "Sadia Akter")

    db.update_contact_tags(contact_a["id"], "VIP,Friday-Booking")
    db.update_contact_notes(contact_a["id"], "Confirmed for Friday 10 AM slot with Dr. Nadim.")
    contact_a = db.get_contact(contact_a["id"])
    assert contact_a is not None

    # Create a lead strictly for Contact A
    db.upsert_captured_lead(
        contact_id=contact_a["id"],
        platform="whatsapp",
        lead_type="booking",
        customer_name="Md Karim",
        phone="01711111111",
        address="Sylhet Zindabazar",
        product="Device Cosmetic Circumcision",
        notes="Child 5 years old",
    )

    # Populate 22 messages for Contact A so older turns are compressed
    db.record_message(contact_id=contact_a["id"], platform="whatsapp", direction="inbound", sender_type="customer", external_msg_id=None, content="আসসালামু আলাইকুম, আমার ছেলের বয়স ৫ বছর")
    db.record_message(contact_id=contact_a["id"], platform="whatsapp", direction="outbound", sender_type="ai", external_msg_id=None, content="ওয়ালাইকুম আসসালাম! ডিভাইস পদ্ধতিতে মাত্র ১০ মিনিটে হয়।")
    for idx in range(10):
        db.record_message(contact_id=contact_a["id"], platform="whatsapp", direction="inbound", sender_type="customer", external_msg_id=None, content=f"প্রশ্ন নম্বর {idx + 1}: শুক্রবার বিকাল কি ফাঁকা আছে?")
        db.record_message(contact_id=contact_a["id"], platform="whatsapp", direction="outbound", sender_type="ai", external_msg_id=None, content=f"জি ভাই, উত্তর {idx + 1}: শুক্রবার বিকাল ফাঁকা আছে।")

    # Populate Contact B with totally different messages
    db.record_message(contact_id=contact_b["id"], platform="messenger", direction="inbound", sender_type="customer", external_msg_id=None, content="Hi, what is your clinic address in Dhaka?")

    all_leads = db.list_leads(limit=50)
    msgs_a = db.get_contact_messages(contact_a["id"], limit=60)
    mem_a = context_memory.build_contact_memory_context(
        contact=contact_a,
        all_messages=msgs_a,
        current_user_message="তাহলে শুক্রবার কনফার্ম করে দিন",
        leads=all_leads,
        verbatim_limit=8,
    )

    assert len(mem_a.recent_history) == 8
    assert len(mem_a.older_summary_lines) >= 2
    assert mem_a.extracted_facts.get("customer_name") == "Md Karim"
    assert mem_a.extracted_facts.get("address") == "Sylhet Zindabazar"
    assert "5 বছর" in (mem_a.extracted_facts.get("mentioned_age") or "")
    assert mem_a.preferred_language == "bengali"
    assert "VIP,Friday-Booking" in mem_a.memory_block
    assert "Confirmed for Friday 10 AM" in mem_a.memory_block
    assert "Earlier Conversation Summary" in mem_a.memory_block
    assert "Sadia Akter" not in mem_a.memory_block

    # Verify Contact B has ZERO data leaked from Contact A
    msgs_b = db.get_contact_messages(contact_b["id"], limit=60)
    mem_b = context_memory.build_contact_memory_context(
        contact=contact_b,
        all_messages=msgs_b,
        current_user_message="Are you open tomorrow?",
        leads=all_leads,
        verbatim_limit=8,
    )
    assert mem_b.extracted_facts.get("customer_name") == "Sadia Akter"
    assert "Md Karim" not in mem_b.memory_block
    assert "Sylhet Zindabazar" not in mem_b.memory_block
    assert "VIP" not in mem_b.memory_block
    assert mem_b.preferred_language == "english"


def test_dispatch_ai_reply_injects_per_contact_memory_into_llm(tmp_path: Path):
    db = _make_db(tmp_path)
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "llm_base_url": "https://example.invalid/v1",
            "llm_model": "test-model",
            "system_prompt": "You are a helpful clinic assistant.",
        }
    )

    item1 = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801712345678",
        sender_name="Farhan Islam",
        external_msg_id="wamid.1",
        text="Assalamu Alaikum, amar cheler boyos 6 years.",
    )
    ingested1 = processor.ingest_inbound_message_with_record(db, item1)
    assert ingested1 is not None
    contact_id = ingested1[0]["id"]
    db.record_message(contact_id=contact_id, platform="whatsapp", direction="outbound", sender_type="ai", external_msg_id="wamid.out1", content="Walaikum Assalam! Welcome.")

    item2 = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801712345678",
        sender_name="",
        external_msg_id="wamid.2",
        text="Fee koto lagbe?",
    )
    processor.ingest_inbound_message_with_record(db, item2)

    captured_kwargs: dict[str, Any] = {}

    async def fake_generate_ai_reply(**kwargs: Any) -> llm_client.LLMResult:
        captured_kwargs.update(kwargs)
        return llm_client.LLMResult(reply_text="6 বছর বয়সের জন্য ফি ৪৫০০ টাকা।", tokens_used=42, latency_ms=120)

    async def _run() -> None:
        with (
            patch.object(processor.meta_client, "mark_whatsapp_read", new=AsyncMock()),
            patch.object(processor.meta_client, "send_whatsapp_text", new=AsyncMock(return_value=["wamid.out2"])),
            patch.object(processor.llm_client, "generate_ai_reply", new=AsyncMock(side_effect=fake_generate_ai_reply)),
        ):
            await processor.dispatch_ai_reply(db, contact_id, item2, merged_count=1)

    asyncio.run(_run())

    sys_prompt = captured_kwargs["settings"]["system_prompt"]
    assert "PER-CONTACT CONVERSATION MEMORY" in sys_prompt
    assert "Name: Farhan Islam" in sys_prompt
    assert "6 years" in sys_prompt
    assert "do NOT repeat a full opening greeting" in sys_prompt
    # Real name was preserved even though item2 had empty sender_name
    updated_contact = db.get_contact(contact_id)
    assert updated_contact is not None
    assert updated_contact["display_name"] == "Farhan Islam"
