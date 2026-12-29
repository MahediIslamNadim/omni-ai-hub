"""CSV and PDF catalog importer for OmniAI Hub Knowledge Base."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PDF_PAGES = 100
MAX_CSV_ROWS = 1000
PDF_CHUNK_CHARS = 1500

_TITLE_COLS = {"title", "name", "product", "product_name", "service", "item", "heading", "নাম", "প্রোডাক্ট", "পণ্য"}
_CATEGORY_COLS = {"category", "type", "group", "section", "ক্যাটাগরি"}
_KEYWORD_COLS = {"keywords", "keyword", "tags", "tag", "কিওয়ার্ড"}
_CONTENT_COLS = {"content", "description", "details", "answer", "info", "body", "বিস্তারিত", "বিবরণ"}

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "have", "has", "will", "your", "our", "all", "not", "but", "can", "per",
    "page", "item", "price", "bdt", "taka", "tk", "এবং", "জন্য", "থেকে", "করা", "হবে", "আছে",
}


@dataclass
class ImportedKBEntry:
    title: str
    category: str
    keywords: str
    content: str
    enabled: bool = True


def _extract_auto_keywords(text: str, limit: int = 8) -> str:
    """Extract top informative Bengali/English tokens for KB keyword retrieval."""
    tokens = re.findall(r"[\w\u0980-\u09FF]{3,}", (text or "").lower())
    filtered = [t for t in tokens if t not in _STOPWORDS and not t.isdigit()]
    if not filtered:
        return ""
    most_common = [word for word, _ in Counter(filtered).most_common(limit)]
    return ", ".join(most_common)


def _decode_csv_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Unable to decode CSV file text.")


def parse_csv_catalog(data: bytes, default_category: str = "Catalog") -> list[ImportedKBEntry]:
    """Parse a CSV product/FAQ catalog into structured Knowledge Base entries."""
    if not data:
        raise ValueError("Uploaded CSV file is empty.")
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError("CSV file exceeds the 10 MB upload limit.")

    text = _decode_csv_bytes(data).strip()
    if not text:
        raise ValueError("Uploaded CSV file contains no rows.")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV file must include a header row.")

    clean_headers = [h.strip() for h in reader.fieldnames if h and h.strip()]
    if not clean_headers:
        raise ValueError("CSV header row is empty.")

    entries: list[ImportedKBEntry] = []
    safe_default_cat = (default_category or "Catalog").strip()[:80] or "Catalog"

    for row_idx, raw_row in enumerate(reader, start=1):
        if row_idx > MAX_CSV_ROWS:
            break
        normalized: dict[str, str] = {}
        for k, v in raw_row.items():
            if k is None:
                continue
            key_clean = k.strip()
            val_clean = (v or "").strip()
            if key_clean and val_clean:
                normalized[key_clean] = val_clean

        if not normalized:
            continue

        title = ""
        category = safe_default_cat
        keywords = ""
        content_parts: list[str] = []
        extra_parts: list[str] = []

        for col, val in normalized.items():
            low = col.lower()
            if not title and low in _TITLE_COLS:
                title = val
            elif low in _CATEGORY_COLS:
                category = val[:80]
            elif low in _KEYWORD_COLS:
                keywords = val[:400]
            elif low in _CONTENT_COLS:
                content_parts.append(val)
            else:
                extra_parts.append(f"{col}: {val}")

        if not title:
            first_val = next(iter(normalized.values()))
            title = first_val[:120]

        combined_content = "\n".join(content_parts)
        if extra_parts:
            extra_block = " | ".join(extra_parts)
            combined_content = f"{combined_content}\n{extra_block}".strip() if combined_content else extra_block

        if not combined_content:
            combined_content = title

        if not keywords:
            keywords = _extract_auto_keywords(f"{title} {combined_content}")

        entries.append(
            ImportedKBEntry(
                title=title[:200],
                category=category[:80] or safe_default_cat,
                keywords=keywords[:400],
                content=combined_content[:8000],
                enabled=True,
            )
        )

    if not entries:
        raise ValueError("No valid product or FAQ rows found in the CSV file.")
    return entries


def _chunk_text(text: str, max_chars: int = PDF_CHUNK_CHARS) -> list[str]:
    """Split long text into clean paragraph/line chunks for accurate KB retrieval."""
    cleaned = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    current = ""
    for para in paragraphs:
        if len(para) > max_chars:
            lines = [ln.strip() for ln in para.split("\n") if ln.strip()]
            for ln in lines:
                if current and len(current) + len(ln) + 1 > max_chars:
                    chunks.append(current.strip())
                    current = ln
                else:
                    current = f"{current}\n{ln}".strip() if current else ln
                while len(current) > max_chars:
                    chunks.append(current[:max_chars].strip())
                    current = current[max_chars:].strip()
        elif current and len(current) + len(para) + 2 > max_chars:
            chunks.append(current.strip())
            current = para
        else:
            current = f"{current}\n\n{para}".strip() if current else para

    if current.strip():
        chunks.append(current.strip())
    return chunks


def parse_pdf_catalog(
    data: bytes,
    filename: str = "catalog.pdf",
    default_category: str = "PDF Catalog",
) -> list[ImportedKBEntry]:
    """Extract selectable text from a PDF catalog/brochure into Knowledge Base chunks."""
    if not data:
        raise ValueError("Uploaded PDF file is empty.")
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError("PDF file exceeds the 10 MB upload limit.")

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted PDF file: {exc}") from exc

    base_name = Path(filename or "catalog.pdf").stem.strip() or "Catalog"
    safe_cat = (default_category or "PDF Catalog").strip()[:80] or "PDF Catalog"
    entries: list[ImportedKBEntry] = []

    for page_idx, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception:
            page_text = ""
        if not page_text:
            continue

        chunks = _chunk_text(page_text, max_chars=PDF_CHUNK_CHARS)
        for part_idx, chunk in enumerate(chunks, start=1):
            suffix = f"Page {page_idx}" if len(chunks) == 1 else f"Page {page_idx} (Part {part_idx})"
            title = f"{base_name} — {suffix}"[:200]
            keywords = _extract_auto_keywords(f"{base_name} {chunk}")
            entries.append(
                ImportedKBEntry(
                    title=title,
                    category=safe_cat,
                    keywords=keywords[:400],
                    content=chunk[:8000],
                    enabled=True,
                )
            )

    if not entries:
        raise ValueError("No selectable text found in this PDF. Please upload a text-based PDF or CSV catalog.")
    return entries


def build_sample_csv_template() -> bytes:
    """Return a UTF-8 BOM CSV catalog template that opens cleanly in Excel with Bengali support."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["title", "category", "keywords", "price", "content"])
    writer.writerow(
        [
            "Samsung A52 Original Display",
            "Pricing",
            "samsung, a52, display, screen, ডিসপ্লে, দাম",
            "3500 BDT",
            "অরিজিনাল Samsung A52 ডিসপ্লে পরিবর্তনের চার্জ ৩,৫০০ টাকা। ৬ মাসের ওয়ারেন্টিসহ ১ ঘণ্টায় ডেলিভারি।",
        ]
    )
    writer.writerow(
        [
            "Home Delivery Policy",
            "Policy",
            "delivery, courier, shipping, ডেলিভারি, চার্জ",
            "60-120 BDT",
            "সিলেট ও ঢাকার ভেতরে ডেলিভারি চার্জ ৬০ টাকা এবং সারা বাংলাদেশে কুরিয়ার চার্জ ১২০ টাকা।",
        ]
    )
    return buf.getvalue().encode("utf-8")
