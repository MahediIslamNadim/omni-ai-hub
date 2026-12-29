"""Tests for Step 19: Platform-aware outgoing message formatting, safe chunking, and live Muslim Adab pipeline."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app import etiquette, llm_client, message_formatter, meta_client, processor
from app.database import Database


def test_format_for_whatsapp_converts_markdown_natively():
    raw = (
        "### চিকিৎসা তথ্য\n\n"
        "**কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার**-এ আধুনিক সেবা পাওয়া যায়।\n"
        "- ব্যথামুক্ত __ডিভাইস পদ্ধতি__\n"
        "- দ্রুত আরোগ্য ও `Sterile` যন্ত্রপাতি\n\n"
        "বিস্তারিত: [ওয়েবসাইট](https://example.com/info)\n"
        "```text\nসকাল ৯টা – রাত ৯টা\n```"
    )
    out = message_formatter.format_for_platform(raw, "whatsapp")
    assert "*চিকিৎসা তথ্য*" in out
    assert "*কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টার*" in out
    assert "• ব্যথামুক্ত *ডিভাইস পদ্ধতি*" in out
    assert "• দ্রুত আরোগ্য ও Sterile যন্ত্রপাতি" in out
    assert "ওয়েবসাইট (https://example.com/info)" in out
    assert "সকাল ৯টা – রাত ৯টা" in out
    assert "**" not in out
    assert "###" not in out
    assert "```" not in out


def test_format_for_messenger_strips_markdown_cleanly():
    raw = (
        "## প্যাকেজ তালিকা\n\n"
        "**ডিভাইস মুসলমানি** — নিরাপদ ও আধুনিক।\n"
        "- সময় লাগে মাত্র ১০–১৫ মিনিট\n"
        "- [ম্যাপ লোকেশন](https://maps.example.com/katkhal)"
    )
    out = message_formatter.format_for_platform(raw, "messenger")
    assert "প্যাকেজ তালিকা" in out
    assert "ডিভাইস মুসলমানি — নিরাপদ ও আধুনিক।" in out
    assert "• সময় লাগে মাত্র ১০–১৫ মিনিট" in out
    assert "ম্যাপ লোকেশন (https://maps.example.com/katkhal)" in out
    assert "**" not in out
    assert "##" not in out
    assert "*" not in out


def test_format_preserves_plain_text_unchanged():
    plain = "ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ! জি ভাই, প্রতিদিন সকাল ৯টা থেকে রাত ৯টা খোলা।"
    assert message_formatter.format_for_platform(plain, "whatsapp") == plain
    assert message_formatter.format_for_platform(plain, "messenger") == plain


def test_split_message_chunks_respects_messenger_and_whatsapp_limits():
    para = "আমাদের কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টারে আধুনিক ও নিরাপদ পদ্ধতিতে সুন্নতে খাতনা করা হয়। " * 12
    long_text = "\n\n".join([para, para, para])
    assert len(long_text) > 2200

    fb_chunks = message_formatter.split_message_chunks(long_text, "messenger")
    assert len(fb_chunks) >= 2
    assert all(len(c) <= message_formatter.PLATFORM_MAX_CHARS["messenger"] for c in fb_chunks)

    wa_chunks = message_formatter.split_message_chunks(long_text, "whatsapp")
    assert len(wa_chunks) == 1
    assert len(wa_chunks[0]) <= message_formatter.PLATFORM_MAX_CHARS["whatsapp"]


def test_split_oversized_single_paragraph_on_bengali_dari():
    sentence = "ব্যথামুক্ত ডিভাইস পদ্ধতিতে দ্রুত আরোগ্য লাভ সম্ভব। "
    single_para = sentence * 60  # ~3000 chars, no blank lines
    chunks = message_formatter.split_message_chunks(single_para, "messenger")
    assert len(chunks) >= 2
    assert all(len(c) <= 1850 for c in chunks)
    # First chunk should end cleanly at a Bengali dari
    assert chunks[0].endswith("।")


def test_dispatch_injects_muslim_adab_enforces_salam_and_formats_whatsapp(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "step19_wa.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "whatsapp_enabled": "true",
            "system_prompt": "You are a helpful clinic receptionist.",
            "business_hours_enabled": "false",
            "auto_handoff_enabled": "false",
        }
    )

    captured_prompt: dict[str, str] = {}
    sent_payloads: list[dict] = []

    async def fake_mark_read(**kwargs):
        return True

    async def fake_llm(**kwargs):
        captured_prompt["system_prompt"] = kwargs["settings"]["system_prompt"]
        return llm_client.LLMResult(
            reply_text="### ফি ও সময়সূচি\n**ডিভাইস মুসলমানি** প্যাকেজ শুরু ৩,৫০০ টাকা থেকে।\n- প্রতিদিন সকাল ৯টা–রাত ৯টা",
            tokens_used=42,
            latency_ms=110,
            matched_kb_titles=[],
            provider_used="primary",
            route_used="text",
            model_used="auto",
        )

    async def fake_send_wa(**kwargs):
        sent_payloads.append(kwargs)
        return [f"wamid.out.{len(sent_payloads)}"]

    monkeypatch.setattr(meta_client, "mark_whatsapp_read", fake_mark_read)
    monkeypatch.setattr(llm_client, "generate_ai_reply", fake_llm)
    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_send_wa)

    inbound = processor.InboundMessage(
        platform="whatsapp",
        sender_id="8801711000111",
        sender_name="আরিফ ভাই",
        external_msg_id="wamid.in.19",
        text="আসসালামু আলাইকুম, মুসলমানি করতে কত টাকা লাগে?",
    )
    asyncio.run(processor.process_inbound_message(db, inbound))

    # Muslim Adab note auto-injected into system prompt
    assert etiquette.MUSLIM_ADAB_SYSTEM_NOTE in captured_prompt["system_prompt"]
    assert len(sent_payloads) == 1
    body = sent_payloads[0]["text"]
    assert body.startswith("ওয়ালাইকুমুস সালাম ওয়া রহমাতুল্লাহ!")
    assert "*ফি ও সময়সূচি*" in body
    assert "*ডিভাইস মুসলমানি*" in body
    assert "• প্রতিদিন সকাল ৯টা–রাত ৯টা" in body
    assert "**" not in body
    assert "###" not in body


def test_dispatch_chunks_long_messenger_and_whatsapp_replies(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "step19_chunks.db")
    db.update_settings(
        {
            "ai_master_enabled": "true",
            "messenger_enabled": "true",
            "whatsapp_enabled": "true",
            "business_hours_enabled": "false",
            "auto_handoff_enabled": "false",
        }
    )

    fb_sent: list[str] = []
    wa_sent: list[dict] = []

    async def fake_typing(**kwargs):
        return True

    async def fake_mark_read(**kwargs):
        return True

    async def fake_send_fb(**kwargs):
        fb_sent.append(kwargs["text"])
        return [f"m_mid_{len(fb_sent)}"]

    async def fake_send_wa(**kwargs):
        wa_sent.append(kwargs)
        return [f"wamid_chunk_{len(wa_sent)}"]

    long_fb_reply = "\n\n".join(
        [f"**ধাপ {i}:** " + ("রোগীর যত্ন ও করণীয় সম্পর্কে বিস্তারিত নির্দেশনা। " * 15) for i in range(1, 6)]
    )
    long_wa_reply = "\n\n".join(
        [f"**অধ্যায় {i}:** " + ("সুন্নতে খাতনার পর পরিষ্কার-পরিচ্ছন্নতা ও ওষুধ খাওয়ার নিয়ম। " * 25) for i in range(1, 6)]
    )

    monkeypatch.setattr(meta_client, "send_messenger_typing", fake_typing)
    monkeypatch.setattr(meta_client, "mark_whatsapp_read", fake_mark_read)
    monkeypatch.setattr(meta_client, "send_messenger_text", fake_send_fb)
    monkeypatch.setattr(meta_client, "send_whatsapp_text", fake_send_wa)

    async def fake_llm_fb(**kwargs):
        return llm_client.LLMResult(
            reply_text=long_fb_reply,
            tokens_used=100,
            latency_ms=200,
            matched_kb_titles=[],
        )

    monkeypatch.setattr(llm_client, "generate_ai_reply", fake_llm_fb)
    asyncio.run(
        processor.process_inbound_message(
            db,
            processor.InboundMessage(
                platform="messenger",
                sender_id="psid_999111",
                sender_name="FB User 999111",
                external_msg_id="mid.in.fb19",
                text="অপারেশনের পর কী কী নিয়ম মানতে হবে?",
            ),
        )
    )
    assert len(fb_sent) >= 2
    assert all(len(c) <= 1850 for c in fb_sent)
    assert all("**" not in c for c in fb_sent)

    async def fake_llm_wa(**kwargs):
        return llm_client.LLMResult(
            reply_text=long_wa_reply,
            tokens_used=150,
            latency_ms=250,
            matched_kb_titles=[],
        )

    monkeypatch.setattr(llm_client, "generate_ai_reply", fake_llm_wa)
    asyncio.run(
        processor.process_inbound_message(
            db,
            processor.InboundMessage(
                platform="whatsapp",
                sender_id="8801811222333",
                sender_name="কামাল ভাই",
                external_msg_id="wamid.in.wa19",
                text="পুরো গাইডলাইনটা পাঠান",
            ),
        )
    )
    assert len(wa_sent) >= 2
    assert all(len(c["text"]) <= 3900 for c in wa_sent)
    # Reply-to quote only on first chunk
    assert wa_sent[0]["reply_to_msg_id"] == "wamid.in.wa19"
    assert wa_sent[1]["reply_to_msg_id"] is None
