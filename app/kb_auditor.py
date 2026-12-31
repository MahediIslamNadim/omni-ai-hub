"""Knowledge Base Quality, Duplicate, Secret-Leak & Price-Conflict Auditor (v2.26.12).

Audits active Knowledge Base entries to keep cross-lingual Bangla/Banglish/English
RAG responses accurate and token-efficient on Ubuntu VPS deployments:
  1. Flags accidental secret/API-key leaks inside KB entries (severity='fail')
     without ever returning raw secret values.
  2. Detects exact duplicate titles and high-overlap near-duplicate entries
     that waste LLM context tokens and confuse RAG ranking.
  3. Flags thin/empty content, missing keywords, and oversized entries (>4000 chars).
  4. Detects potential BDT/Taka price/fee conflicts across entries in the same
     category so clinic/shop admins can prune stale pricing immediately.
"""

from __future__ import annotations

import re
from typing import Any

from app import security
from app.database import Database

DEFAULT_MAX_ENTRY_CHARS = 4000
DEFAULT_MIN_CONTENT_CHARS = 15
DEFAULT_DUPLICATE_JACCARD = 0.80

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_WORD_RE = re.compile(r"[\w\u0980-\u09ff]+", re.UNICODE)
_PRICE_RE = re.compile(
    r"(?:(?:৳|tk\.?|bdt|taka)\s*([0-9][0-9,]{1,6})|([0-9][0-9,]{1,6})\s*(?:৳|টাকা|tk\.?|bdt|taka))",
    re.IGNORECASE,
)


def _normalize_title(title: str) -> str:
    tokens = _WORD_RE.findall((title or "").lower())
    return " ".join(tokens)


def _tokenize(text: str) -> set[str]:
    return {t for t in _WORD_RE.findall((text or "").lower()) if len(t) >= 2}


def _extract_bdt_prices(text: str) -> set[int]:
    """Extract normalized integer BDT/Taka fee amounts from Bangla/English text."""
    normalized = (text or "").translate(_BN_DIGITS)
    prices: set[int] = set()
    for m in _PRICE_RE.finditer(normalized):
        raw_num = (m.group(1) or m.group(2) or "").replace(",", "").strip()
        if raw_num.isdigit():
            val = int(raw_num)
            if 50 <= val <= 500_000:
                prices.add(val)
    return prices


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def audit_knowledge_base(
    db: Database,
    *,
    max_entry_chars: int = DEFAULT_MAX_ENTRY_CHARS,
    min_content_chars: int = DEFAULT_MIN_CONTENT_CHARS,
    duplicate_jaccard_threshold: float = DEFAULT_DUPLICATE_JACCARD,
) -> dict[str, Any]:
    """Run read-only quality, duplicate, secret-leak, and price-conflict checks on enabled KB items."""
    items = db.list_kb(only_enabled=True)
    total_entries = len(items)
    total_chars = sum(len((it.get("title") or "")) + len((it.get("content") or "")) for it in items)
    estimated_tokens = total_chars // 4

    issues: list[dict[str, Any]] = []
    if total_entries == 0:
        return {
            "status": "ok",
            "total_entries": 0,
            "total_chars": 0,
            "estimated_tokens": 0,
            "issue_counts": {"fail": 0, "warn": 0, "info": 0},
            "issues": [],
            "detail": "No enabled Knowledge Base entries to audit (0 conflicts).",
            "fix_hint": "",
        }

    seen_titles: dict[str, int] = {}
    token_sets: list[tuple[int, str, set[str]]] = []
    category_prices: dict[str, list[tuple[int, str, set[int]]]] = {}

    for it in items:
        item_id = int(it.get("id") or 0)
        title = (it.get("title") or "").strip()
        category = (it.get("category") or "General").strip() or "General"
        keywords = (it.get("keywords") or "").strip()
        content = (it.get("content") or "").strip()

        # 1. Secret leak check (never expose raw secret in issue payload)
        combined = f"{title}\n{keywords}\n{content}"
        if security.redact_secrets(combined) != combined:
            issues.append(
                {
                    "id": item_id,
                    "title": title[:80],
                    "type": "secret_leak",
                    "severity": "fail",
                    "message": f"KB #{item_id} ('{title[:48]}') appears to contain an API key, token, or secret.",
                }
            )

        # 2. Thin / empty content
        if len(content) < int(min_content_chars):
            issues.append(
                {
                    "id": item_id,
                    "title": title[:80],
                    "type": "thin_content",
                    "severity": "warn",
                    "message": f"KB #{item_id} ('{title[:48]}') has very short content ({len(content)} chars).",
                }
            )

        # 3. Missing keywords (hurts Banglish/Bangla RAG recall)
        if not keywords:
            issues.append(
                {
                    "id": item_id,
                    "title": title[:80],
                    "type": "missing_keywords",
                    "severity": "warn",
                    "message": f"KB #{item_id} ('{title[:48]}') has no search keywords configured.",
                }
            )

        # 4. Oversized entry token bloat
        if len(content) > int(max_entry_chars):
            issues.append(
                {
                    "id": item_id,
                    "title": title[:80],
                    "type": "oversized_entry",
                    "severity": "warn",
                    "message": f"KB #{item_id} ('{title[:48]}') is oversized ({len(content)} chars > {max_entry_chars}).",
                }
            )

        # 5. Exact duplicate normalized title
        norm_title = _normalize_title(title)
        if norm_title:
            if norm_title in seen_titles:
                issues.append(
                    {
                        "id": item_id,
                        "title": title[:80],
                        "type": "duplicate_title",
                        "severity": "warn",
                        "message": f"KB #{item_id} duplicates title of KB #{seen_titles[norm_title]} ('{title[:48]}').",
                    }
                )
            else:
                seen_titles[norm_title] = item_id

        # Collect token set for near-duplicate detection
        toks = _tokenize(content)
        if len(toks) >= 6:
            token_sets.append((item_id, title, toks))

        # Collect BDT prices grouped by normalized category
        prices = _extract_bdt_prices(f"{title} {content}")
        if prices:
            cat_key = category.lower()
            category_prices.setdefault(cat_key, []).append((item_id, title, prices))

    # 6. Near-duplicate content detection (O(n^2) capped safely for typical KB sizes)
    flagged_pairs: set[tuple[int, int]] = set()
    limit_n = min(len(token_sets), 250)
    for i in range(limit_n):
        id_a, title_a, toks_a = token_sets[i]
        for j in range(i + 1, limit_n):
            id_b, title_b, toks_b = token_sets[j]
            sim = _jaccard(toks_a, toks_b)
            if sim >= float(duplicate_jaccard_threshold):
                pair = (min(id_a, id_b), max(id_a, id_b))
                if pair not in flagged_pairs:
                    flagged_pairs.add(pair)
                    issues.append(
                        {
                            "id": id_a,
                            "title": title_a[:80],
                            "type": "near_duplicate",
                            "severity": "warn",
                            "message": (
                                f"KB #{id_a} ('{title_a[:36]}') and KB #{id_b} ('{title_b[:36]}') "
                                f"have {round(sim * 100)}% overlapping content."
                            ),
                        }
                    )

    # 7. Same-category conflicting price advisory (when two entries share title tokens but quote different prices)
    for cat_key, entries in category_prices.items():
        if len(entries) < 2:
            continue
        for i in range(len(entries)):
            id_a, title_a, prices_a = entries[i]
            toks_a = _tokenize(title_a)
            for j in range(i + 1, len(entries)):
                id_b, title_b, prices_b = entries[j]
                toks_b = _tokenize(title_b)
                if prices_a != prices_b and (toks_a & toks_b):
                    issues.append(
                        {
                            "id": id_a,
                            "title": title_a[:80],
                            "type": "price_conflict",
                            "severity": "warn",
                            "message": (
                                f"Potential fee conflict in '{cat_key}': KB #{id_a} ({sorted(prices_a)} BDT) "
                                f"vs KB #{id_b} ({sorted(prices_b)} BDT)."
                            ),
                        }
                    )

    fail_count = sum(1 for x in issues if x["severity"] == "fail")
    warn_count = sum(1 for x in issues if x["severity"] == "warn")
    info_count = sum(1 for x in issues if x["severity"] == "info")

    if fail_count > 0:
        status = "fail"
        first_fail = next(x["message"] for x in issues if x["severity"] == "fail")
        detail = f"{fail_count} critical KB hygiene issue(s) across {total_entries} entries: {first_fail}"
        fix_hint = "Remove API keys/secrets from Knowledge Base entries immediately and rotate exposed credentials."
    elif warn_count > 0:
        status = "warn"
        detail = (
            f"{warn_count} KB quality warning(s) across {total_entries} entries "
            f"(~{estimated_tokens} est. tokens): {issues[0]['message']}"
        )
        fix_hint = "Run 'venv/bin/python scripts/vps_kb_audit.py' or deduplicate/update entries in Knowledge Base."
    else:
        status = "ok"
        detail = (
            f"All {total_entries} active KB entries clean "
            f"(0 duplicates, 0 secret leaks, 0 fee conflicts; ~{estimated_tokens} est. tokens)."
        )
        fix_hint = ""

    return {
        "status": status,
        "total_entries": total_entries,
        "total_chars": total_chars,
        "estimated_tokens": estimated_tokens,
        "issue_counts": {"fail": fail_count, "warn": warn_count, "info": info_count},
        "issues": issues,
        "detail": detail,
        "fix_hint": fix_hint,
    }
