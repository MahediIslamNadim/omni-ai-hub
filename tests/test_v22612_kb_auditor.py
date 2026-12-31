"""Tests for v2.26.12 — Knowledge Base Quality, Duplicate, Secret-Leak & Price-Conflict Auditor."""

from __future__ import annotations

import json
from pathlib import Path

from app import __version__, health_doctor, kb_auditor
from app.database import Database
from app.main import create_app
from scripts import vps_kb_audit


def test_version_bumped_to_22612():
    assert __version__.startswith("2.26.")


def test_kb_auditor_empty_and_clean_kb(tmp_path: Path):
    db = Database(db_path=tmp_path / "kb_clean.db")
    r_empty = kb_auditor.audit_knowledge_base(db)
    assert r_empty["status"] == "ok"
    assert r_empty["total_entries"] == 0

    db.create_kb(
        title="ডিভাইস খৎনা ফি",
        category="Pricing",
        keywords="fee,price,খৎনা,টাকা",
        content="কসমেটিক ডিভাইস খৎনার মোট প্যাকেজ ফি ৪৫০০ টাকা (ড্রেসিং ও ফলো-আপ সহ)।",
    )
    db.create_kb(
        title="ক্লিনিক সময়সূচী",
        category="Schedule",
        keywords="time,schedule,সময়,খোলা",
        content="প্রতিদিন সকাল ৯টা থেকে রাত ৮টা পর্যন্ত ক্লিনিক খোলা থাকে।",
    )
    r_clean = kb_auditor.audit_knowledge_base(db)
    assert r_clean["status"] == "ok"
    assert r_clean["total_entries"] == 2
    assert r_clean["issue_counts"]["fail"] == 0
    assert r_clean["issue_counts"]["warn"] == 0


def test_kb_auditor_detects_duplicates_thin_oversized_and_price_conflicts(tmp_path: Path):
    db = Database(db_path=tmp_path / "kb_issues.db")

    # Duplicate titles + same-category price conflict (Bangla digits vs English digits)
    db.create_kb(
        title="ডিভাইস খৎনা ফি",
        category="Pricing",
        keywords="fee,খৎনা",
        content="ডিভাইস খৎনা করার খরচ ৩৫০০ টাকা এবং এটি নিরাপদ ও ব্যথামুক্ত আধুনিক পদ্ধতি।",
    )
    db.create_kb(
        title="ডিভাইস খৎনা ফি",
        category="Pricing",
        keywords="price,খৎনা",
        content="ডিভাইস খৎনা করার খরচ ৪৫০০ টাকা এবং এটি নিরাপদ ও ব্যথামুক্ত আধুনিক পদ্ধতি।",
    )
    # Thin content + missing keywords
    db.create_kb(
        title="Short Note",
        category="General",
        keywords="",
        content="Hi",
    )
    # Oversized entry
    db.create_kb(
        title="Huge Manual",
        category="Guide",
        keywords="manual,guide",
        content="A" * 4500,
    )

    rep = kb_auditor.audit_knowledge_base(db)
    assert rep["status"] == "warn"
    issue_types = {iss["type"] for iss in rep["issues"]}
    assert "duplicate_title" in issue_types
    assert "near_duplicate" in issue_types
    assert "price_conflict" in issue_types
    assert "thin_content" in issue_types
    assert "missing_keywords" in issue_types
    assert "oversized_entry" in issue_types


def test_kb_auditor_flags_leaked_secret_without_exposing_it(tmp_path: Path):
    db = Database(db_path=tmp_path / "kb_secret.db")
    leaked_key = "sk-proj-VerySecretOpenAIKey1234567890abcdef"
    db.create_kb(
        title="Internal API Note",
        category="Ops",
        keywords="api,key",
        content=f"Do not share this key: {leaked_key}",
    )

    rep = kb_auditor.audit_knowledge_base(db)
    assert rep["status"] == "fail"
    assert rep["issue_counts"]["fail"] == 1
    serialized = json.dumps(rep)
    assert leaked_key not in serialized
    assert "secret_leak" in serialized


def test_vps_kb_audit_cli_and_health_doctor_integration(tmp_path: Path, capsys):
    db_file = tmp_path / "kb_cli.db"
    app = create_app(db_path=db_file)
    db = app.state.db
    db.create_kb(
        title="ঠিকানা ও লোকেশন",
        category="Location",
        keywords="address,location,ঠিকানা",
        content="কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ — প্রতিদিন সকাল ৯টা থেকে রাত ৮টা।",
    )

    rc = vps_kb_audit.main(["--db", str(db_file), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["total_entries"] == 1

    doctor = health_doctor.run_production_doctor(db, probe_bridge=False)
    checks = {c["id"]: c for c in doctor["checks"]}
    assert "kb_quality_audit" in checks
    assert checks["kb_quality_audit"]["status"] == "ok"
