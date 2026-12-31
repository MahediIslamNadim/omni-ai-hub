"""Tests for v2.26.6 — Phone Anti-Hallucination Guardrail & Unicode-Hardened Handoff."""

from __future__ import annotations

from pathlib import Path

from app import __version__, handoff, health_doctor, reply_guardrail
from app.main import create_app


def test_version_bumped_to_2266():
    assert __version__.startswith("2.26.")


def test_phone_anti_hallucination_guard_replaces_unverified_numbers():
    reply_guardrail.guardrail_metrics.reset()
    kb = [
        {
            "title": "যোগাযোগ",
            "content": "কাটখাল, মিঠামইন, কিশোরগঞ্জ। সিরিয়ালের জন্য কল করুন: 01711-223344",
        }
    ]
    # Hallucinated English phone number -> replaced with verified clinic number
    res = reply_guardrail.verify_and_sanitize_reply(
        reply_text="সিরিয়ালের জন্য কল করুন 01899-887766 নাম্বারে।",
        kb_entries=kb,
    )
    assert res.modified is True
    assert "phone_number_corrected" in res.flags
    assert "01711-223344" in res.safe_text
    assert "01899-887766" not in res.safe_text

    # Hallucinated Bengali-digit phone number -> also caught & replaced!
    res_bn = reply_guardrail.verify_and_sanitize_reply(
        reply_text="কল করুন ০১৯৫৫-৪৪৩৩২২ এই নাম্বারে।",
        kb_entries=kb,
    )
    assert res_bn.modified is True
    assert "phone_number_corrected" in res_bn.flags
    assert "01711-223344" in res_bn.safe_text
    assert "০১৯৫৫-৪৪৩৩২২" not in res_bn.safe_text

    # Verified clinic number in Bengali digits -> allowed without modification!
    res_ok = reply_guardrail.verify_and_sanitize_reply(
        reply_text="আমাদের অফিসিয়াল নাম্বার ০১৭১১-২২৩৩৪৪।",
        kb_entries=kb,
    )
    assert "phone_number_corrected" not in res_ok.flags

    # Customer's own phone number from memory -> allowed without modification!
    res_cust = reply_guardrail.verify_and_sanitize_reply(
        reply_text="আপনার নাম্বার 01612345678 সেভ করা হয়েছে।",
        kb_entries=kb,
        contact_long_term_memory={"facts": {"phone": "01612345678"}},
    )
    assert "phone_number_corrected" not in res_cust.flags

    snap = reply_guardrail.guardrail_metrics.snapshot()
    assert snap["checked_count"] == 4
    assert snap["flags"]["phone_number_corrected"] == 2


def test_handoff_unicode_nukta_and_banglish_urgent_detection():
    handoff.handoff_metrics.reset()

    # Decomposed vs precomposed Bengali nukta: রক্ত পড়ছে (ড+়) vs রক্ত পড়ছে (ড়)
    t1 = handoff.detect_handoff_trigger("বাচ্চার হালকা রক্ত প\u09a1\u09bcছে এখন কী করবো?")
    assert t1 is not None
    assert t1.category == "medical_urgent"

    # Banglish post-op emergency phrases
    for msg in (
        "bhai rokto ber hocche ektu dekhen",
        "bacchar beshi betha hocche",
        "ring khule geche ki korbo",
        "puj ber hocche kotha bolbo",
    ):
        trig = handoff.detect_handoff_trigger(msg)
        assert trig is not None, f"Expected medical_urgent for: {msg}"
        assert trig.category == "medical_urgent"

    # Banglish human request
    t_human = handoff.detect_handoff_trigger("ami manush er sathe sorasori kotha bolte chai")
    assert t_human is not None
    assert t_human.category == "human_request"

    # Normal FAQ -> no handoff
    assert handoff.detect_handoff_trigger("খৎনার খরচ কত টাকা?") is None

    hsnap = handoff.handoff_metrics.snapshot()
    assert hsnap["triggered_count"] == 6
    assert hsnap["by_category"]["medical_urgent"] == 5
    assert hsnap["by_category"]["human_request"] == 1


def test_health_doctor_reports_reply_guardrail_and_handoff(tmp_path: Path):
    app = create_app(db_path=tmp_path / "guardrail_doctor.db")
    db = app.state.db
    report = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks_by_id = {c["id"]: c for c in report["checks"]}
    assert "reply_guardrail" in checks_by_id
    assert checks_by_id["reply_guardrail"]["status"] == "ok"
    assert "phone" in checks_by_id["reply_guardrail"]["detail"].lower()
