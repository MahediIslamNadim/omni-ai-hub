"""Tests for v2.26.48 — Smart FAQ Cache Privacy/Hit-Rate & Cross-Lingual KB Retriever Hardening."""

from __future__ import annotations

from app import __version__, kb_retriever, reply_cache


def test_v22648_version_and_greeting_prefix_cache_normalization():
    assert __version__ >= "2.26.48"

    # Greeting/salutation prefixes normalize to the same FAQ query
    q_base = reply_cache.normalize_cache_query("ঠিকানা কোথায়?")
    q_greet_bn = reply_cache.normalize_cache_query("আসসালামু আলাইকুম ভাইয়া ঠিকানা কোথায়?")
    q_greet_en = reply_cache.normalize_cache_query("Assalamu alaikum bhaiya ঠিকানা কোথায়?")
    assert q_base == q_greet_bn == q_greet_en

    # Pure greeting is preserved and NOT stripped to empty
    assert reply_cache.normalize_cache_query("আসসালামু আলাইকুম") == "আসসালামু আলাইকুম"
    assert reply_cache.normalize_cache_query("Assalamu alaikum") == "assalamu alaikum"

    # Zero-width characters inside FAQ query normalize cleanly
    assert reply_cache.normalize_cache_query("দাম\u200b কত?") == reply_cache.normalize_cache_query("দাম কত?")


def test_reply_cache_blocks_spaced_and_bengali_digit_phones_and_banglish_clinical():
    # Spaced/hyphenated English & Bengali phone numbers must trigger pii_detected
    for pii_msg in (
        "দাম কত? কল দিন 01711-223-344",
        "ঠিকানা কোথায় ০১৭১১ ২২৩ ৩৪৪",
        "কল করবেন 018\u200b12-345-678",
    ):
        ok, reason = reply_cache.is_cacheable_query(
            user_message=pii_msg,
            history=[],
            media_items=[],
            temperature=0.3,
        )
        assert ok is False
        assert reason == "pii_detected"

    # Banglish clinical / booking / personal queries must never be cached
    for personal_msg in (
        "amar bacchar boyosh 5 bochor, rokto porche",
        "sirial lagbe shukrobar",
        "prosrab atke geche ki korbo",
    ):
        ok, reason = reply_cache.is_cacheable_query(
            user_message=personal_msg,
            history=[],
            media_items=[],
            temperature=0.3,
        )
        assert ok is False
        assert reason == "personal_or_booking"


def test_reply_cache_tracks_bypass_reasons_in_snapshot():
    cache = reply_cache.SmartReplyCache(max_entries=16, default_ttl_seconds=120)
    cache.record_bypass("pii_detected")
    cache.record_bypass("pii_detected")
    cache.record_bypass("personal_or_booking")

    snap = cache.snapshot()
    assert snap["bypassed"] == 3
    assert snap["bypass_reasons"]["pii_detected"] == 2
    assert snap["bypass_reasons"]["personal_or_booking"] == 1

    cache.reset()
    assert cache.snapshot()["bypass_reasons"] == {}


def test_kb_retriever_zero_width_and_katkhal_post_op_synonyms():
    kb_entries = [
        {
            "title": "Clinic Location",
            "keywords": "location,address,map",
            "content": "কাটখাল, মিঠামইন, কিশোরগঞ্জ।",
        },
        {
            "title": "Post-Op Care",
            "keywords": "care,healing,recovery",
            "content": "ব্যান্ডেজ ও রিং খোলার পর করণীয়।",
        },
        {
            "title": "Pricing",
            "keywords": "price,fee,package",
            "content": "ডিভাইস কসমেটিক খতনা প্যাকেজ।",
        },
    ]

    # Zero-width inside Bengali query still matches Pricing cleanly
    res_zw = kb_retriever.retrieve_relevant_kb("খত\u200bনার খরচ কত?", kb_entries, top_k=1)
    assert res_zw[0]["title"] == "Pricing"

    # Banglish post-op "bandage" / "prosrab" matches Post-Op Care
    res_care = kb_retriever.retrieve_relevant_kb("bandage khule gele ki korbo?", kb_entries, top_k=1)
    assert res_care[0]["title"] == "Post-Op Care"

    # Banglish "katkhal clinic" matches Clinic Location
    res_loc = kb_retriever.retrieve_relevant_kb("katkhal clinic kothay?", kb_entries, top_k=1)
    assert res_loc[0]["title"] == "Clinic Location"
