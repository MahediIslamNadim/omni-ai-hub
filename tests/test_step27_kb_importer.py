"""Step 27 tests: KB Importer auto-delimiter, deduplication, formula-injection guard, and Bengali PDF chunking."""

from app.kb_importer import (
    _chunk_text,
    build_sample_csv_template,
    export_kb_entries_to_csv,
    parse_csv_catalog,
    sanitize_csv_export_cell,
)


def test_parse_csv_auto_detects_semicolon_and_tab_delimiters():
    semicolon_csv = (
        "title;category;keywords;content\n"
        "ডিভাইস খাতনা;Service;খাতনা, ডিভাইস;আধুনিক ডিভাইস পদ্ধতিতে ব্যথামুক্ত খাতনা।\n"
    ).encode("utf-8")
    entries_semi = parse_csv_catalog(semicolon_csv)
    assert len(entries_semi) == 1
    assert entries_semi[0].title == "ডিভাইস খাতনা"
    assert entries_semi[0].category == "Service"

    tsv_data = (
        "title\tcategory\tcontent\n"
        "ঠিকানা\tLocation\tকাটখাল বাজার, কিশোরগঞ্জ।\n"
    ).encode("utf-8")
    entries_tsv = parse_csv_catalog(tsv_data)
    assert len(entries_tsv) == 1
    assert entries_tsv[0].title == "ঠিকানা"
    assert "কাটখাল" in entries_tsv[0].content


def test_parse_csv_deduplicates_repeated_rows_and_strips_invisible_chars():
    csv_data = (
        "title,category,content\n"
        "ডিভাইস\u200b খাতনা,Service,ব্যথামুক্ত\x00 কসমেটিক খাতনা।\n"
        "ডিভাইস খাতনা,Service,ব্যথামুক্ত   কসমেটিক খাতনা।\n"
        "পোস্ট-অপ কেয়ার,Aftercare,অপারেশনের পর পরিষ্কার-পরিচ্ছন্নতা বজায় রাখুন।\n"
    ).encode("utf-8")
    entries = parse_csv_catalog(csv_data)
    assert len(entries) == 2
    assert "\u200b" not in entries[0].title
    assert "\x00" not in entries[0].content
    assert entries[1].title == "পোস্ট-অপ কেয়ার"


def test_csv_formula_injection_neutralization_on_export():
    assert sanitize_csv_export_cell("=CMD|' /C calc'!A0").startswith("'=")
    assert sanitize_csv_export_cell("+1+1").startswith("'+")
    assert sanitize_csv_export_cell("-2+3").startswith("'-")
    assert sanitize_csv_export_cell("@SUM(A1:A5)").startswith("'@")
    assert sanitize_csv_export_cell("সাধারণ বাংলা টেক্সট") == "সাধারণ বাংলা টেক্সট"

    exported = export_kb_entries_to_csv(
        [
            {
                "title": "=HYPERLINK(\"http://evil.example\")",
                "category": "FAQ",
                "keywords": "test",
                "content": "নিরাপদ তথ্য",
                "enabled": True,
            }
        ]
    )
    decoded = exported.decode("utf-8-sig")
    assert "'=HYPERLINK" in decoded
    assert "নিরাপদ তথ্য" in decoded


def test_chunk_text_preserves_bengali_sentence_and_word_boundaries():
    sentence_a = "কাটখাল ডিভাইস কসমেটিক মুসলমানি সেন্টারে আধুনিক পদ্ধতিতে খাতনা করা হয়।"
    sentence_b = "অপারেশনের পর রোগী দ্রুত সুস্থ হয়ে ওঠে এবং ব্যথা খুব কম হয়।"
    sentence_c = "সিরিয়াল দিতে আপনার নাম ও মোবাইল নম্বর আমাদের ইনবক্সে পাঠিয়ে দিন।"
    full_text = f"{sentence_a} {sentence_b} {sentence_c}"

    chunks = _chunk_text(full_text, max_chars=95)
    assert len(chunks) >= 2
    # Each chunk must end cleanly on a sentence boundary (।) rather than slicing mid-word
    for chunk in chunks:
        assert len(chunk) <= 95
        assert chunk.endswith("।")


def test_sample_csv_template_roundtrips_cleanly():
    template_bytes = build_sample_csv_template()
    assert template_bytes.startswith(b"\xef\xbb\xbf")
    entries = parse_csv_catalog(template_bytes)
    assert len(entries) == 3
    assert any("কাটখাল" in e.content for e in entries)
