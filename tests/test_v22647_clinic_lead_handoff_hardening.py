"""Tests for v2.26.47 — Banglish Clinic Lead Extraction & Post-Op Urgent Handoff Hardening."""

from __future__ import annotations

from app import __version__, handoff, lead_extractor


def test_v22647_version_and_banglish_clinic_appointment_extraction():
    assert __version__ == "2.26.47"

    lead = lead_extractor.extract_lead_from_chat(
        current_message=(
            "Amar nam Kamal Mia. Cheler device khotna korabo, boyosh 6 bochor. "
            "Shukrobar ashte chai. Austagram bazar theke bolchi. Phone: +880 1711.223.344"
        )
    )
    assert lead is not None
    assert lead.lead_type == "appointment"
    assert lead.customer_name == "Kamal Mia"
    assert lead.phone == "01711223344"
    assert "Austagram" in lead.address
    assert "বয়স: 6 bochor" in lead.product
    assert "তারিখ: Shukrobar" in lead.product


def test_lead_extractor_messy_and_zero_width_bd_phones_and_haor_upazilas():
    assert lead_extractor.extract_phone("Call me at (018) 12-34-56-78") == "01812345678"
    assert lead_extractor.extract_phone("Number: 017\u200b11-223-344") == "01711223344"
    assert lead_extractor.extract_phone("+8801911223344") == "01911223344"

    lead = lead_extractor.extract_lead_from_chat(
        current_message="Kodomchal bazar theke bolchi, khotna serial lagbe 01755667788"
    )
    assert lead is not None
    assert lead.lead_type == "appointment"
    assert lead.phone == "01755667788"
    assert "Kodomchal" in lead.address


def test_handoff_post_op_pediatric_red_flags_zero_width_and_priority():
    handoff.handoff_metrics.reset()

    urgent_samples = [
        "বাচ্চার প্রস্রাব আটকে গেছে, খুব কান্না করছে",
        "Bhaiya prosrab hocche na r bandage khule geche",
        "খতনার জায়গাটা কালো হয়ে গেছে আর রক্ত জমাট বেঁধেছে",
        "রক্ত\u200bপাত হচ্ছে এখন কী করবো?",
    ]
    for msg in urgent_samples:
        trig = handoff.detect_handoff_trigger(msg)
        assert trig is not None
        assert trig.category == "medical_urgent"
        assert handoff.get_handoff_priority(trig) == "P0-URGENT"

    angry_trig = handoff.detect_handoff_trigger("খুব বাজে সার্ভিস আপনাদের")
    assert angry_trig is not None
    assert handoff.get_handoff_priority(angry_trig) == "P1-HIGH"

    human_trig = handoff.detect_handoff_trigger("সরাসরি কথা বলতে চাই")
    assert human_trig is not None
    assert handoff.get_handoff_priority(human_trig) == "P2-NORMAL"

    none_trig = handoff.detect_handoff_trigger("কাটখাল ক্লিনিক কবে খোলা থাকে?")
    assert none_trig is None
    assert handoff.get_handoff_priority(none_trig) == "NONE"
