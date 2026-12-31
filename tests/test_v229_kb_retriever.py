"""Tests for v2.26.3 — Cross-Lingual Bengali / Banglish / English Knowledge Base Retriever."""

from __future__ import annotations

from pathlib import Path

from app import __version__, health_doctor, kb_retriever, llm_client
from app.main import create_app


SAMPLE_KB = [
    {
        "id": 1,
        "title": "ডিভাইস কসমেটিক মুসলমানির খরচ ও প্যাকেজ",
        "category": "Pricing",
        "keywords": "খরচ, দাম, ফি, প্যাকেজ",
        "content": "আধুনিক ডিভাইস পদ্ধতিতে সেলাইবিহীন কসমেটিক খতনার প্যাকেজ সম্পর্কে বিস্তারিত তথ্য।",
    },
    {
        "id": 2,
        "title": "ঠিকানা ও যোগাযোগের সময়সূচি",
        "category": "Location",
        "keywords": "ঠিকানা, কোথায়, খোলা, বন্ধ, সময়",
        "content": "কাটখাল, মিঠামইন, কিশোরগঞ্জ। প্রতিদিন সকাল ৯টা থেকে রাত ৮টা পর্যন্ত খোলা থাকে।",
    },
    {
        "id": 3,
        "title": "সিরিয়াল ও অ্যাপয়েন্টমেন্ট বুকিং নিয়ম",
        "category": "Appointment",
        "keywords": "সিরিয়াল, বুকিং, তারিখ",
        "content": "অভিভাবকের নাম, বাচ্চার বয়স, মোবাইল নম্বর ও পছন্দের তারিখ পাঠিয়ে সিরিয়াল কনফার্ম করুন।",
    },
    {
        "id": 4,
        "title": "অপারেশন পরবর্তী যত্ন ও ওষুধ",
        "category": "Care",
        "keywords": "ব্যথা, রক্তপাত, জ্বর, ওষুধ, ডাক্তার",
        "content": "যেকোনো জটিলতায় সরাসরি আমাদের চিকিৎসকের সাথে যোগাযোগ করুন।",
    },
]


def test_version_bumped_to_2263():
    assert __version__.startswith("2.26.")


def test_banglish_queries_match_bengali_kb_entries():
    price_hits = kb_retriever.retrieve_relevant_kb("dam koto? khoroch koto?", SAMPLE_KB, top_k=2)
    assert price_hits[0]["id"] == 1

    loc_hits = kb_retriever.retrieve_relevant_kb("thikana kothay? kokhon khola?", SAMPLE_KB, top_k=2)
    assert loc_hits[0]["id"] == 2

    serial_hits = kb_retriever.retrieve_relevant_kb("sirial boking korte chai", SAMPLE_KB, top_k=2)
    assert serial_hits[0]["id"] == 3


def test_english_queries_match_bengali_kb_entries():
    cost_hits = llm_client.retrieve_relevant_kb("What is the circumcision fee and cost?", SAMPLE_KB, top_k=2)
    assert cost_hits[0]["id"] == 1

    hours_hits = llm_client.retrieve_relevant_kb("What are your opening hours and address?", SAMPLE_KB, top_k=2)
    assert hours_hits[0]["id"] == 2

    care_hits = llm_client.retrieve_relevant_kb("My baby has fever and pain after surgery", SAMPLE_KB, top_k=2)
    assert care_hits[0]["id"] == 4


def test_bengali_unicode_nukta_normalization():
    # Precomposed vs decomposed forms must normalize identically
    t1 = kb_retriever.tokenize("সিরিয়াল কোথায় বয়স")
    t2 = kb_retriever.tokenize("সিরিয়াল কোথায় বয়স")
    assert t1 == t2


def test_direct_match_outranks_synonym_only_match():
    entries = [
        {"id": 1, "title": "Price info", "keywords": "price", "content": "Cost details."},
        {"id": 2, "title": "খরচ ও দাম", "keywords": "খরচ, দাম", "content": "টাকার বিবরণ।"},
    ]
    scored = kb_retriever.score_kb_entries("price", entries)
    assert scored[0][1]["id"] == 1
    assert scored[0][0] > scored[1][0]


def test_empty_and_greeting_fallback():
    assert kb_retriever.retrieve_relevant_kb("hello", []) == []
    fallback = kb_retriever.retrieve_relevant_kb("আসসালামু আলাইকুম", SAMPLE_KB, top_k=5)
    assert len(fallback) == 3


def test_health_doctor_reports_cross_lingual_rag(tmp_path: Path):
    app = create_app(db_path=tmp_path / "rag_doctor.db")
    db = app.state.db
    db.create_kb(
        title="ক্লিনিক ঠিকানা",
        category="Location",
        keywords="ঠিকানা, লোকেশন",
        content="কাটখাল, মিঠামইন, কিশোরগঞ্জ।",
        enabled=True,
    )
    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks_by_id = {c["id"]: c for c in report["checks"]}
    assert checks_by_id["knowledge_base"]["status"] == "ok"
    assert "cross-lingual" in checks_by_id["knowledge_base"]["detail"].lower()
