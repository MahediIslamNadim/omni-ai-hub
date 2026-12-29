"""Platform-aware outgoing message formatting and safe chunking for WhatsApp & Messenger."""

from __future__ import annotations

import re

PLATFORM_MAX_CHARS: dict[str, int] = {
    "whatsapp": 3900,   # Hard Meta WhatsApp Cloud API limit is 4096 chars
    "messenger": 1850,  # Hard Meta Messenger Send API limit is 2000 chars
}

_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?(.*?)```", re.DOTALL)
_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*$", re.MULTILINE)
_BOLD_STAR_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_BOLD_UNDER_RE = re.compile(r"__(.+?)__", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BULLET_RE = re.compile(r"^[ \t]*[-*][ \t]+", re.MULTILINE)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def format_for_platform(text: str, platform: str) -> str:
    """Normalize LLM Markdown into clean native text for WhatsApp or Facebook Messenger.

    Plain text without Markdown syntax is returned unchanged (trimmed).
    """
    cleaned = (text or "").replace("\r\n", "\n").strip()
    if not cleaned:
        return ""

    plat = (platform or "").strip().lower()

    # Unwrap fenced code blocks cleanly
    cleaned = _CODE_FENCE_RE.sub(lambda m: m.group(1).strip(), cleaned)

    # Convert Markdown links [Label](https://...) -> Label (https://...)
    cleaned = _MD_LINK_RE.sub(r"\1 (\2)", cleaned)

    # Convert inline code `foo` -> foo
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)

    # Convert Markdown bullets (- or *) to crisp Unicode bullets
    cleaned = _BULLET_RE.sub("• ", cleaned)

    if plat == "whatsapp":
        # WhatsApp supports *bold* natively
        cleaned = _HEADING_RE.sub(r"*\1*", cleaned)
        cleaned = _BOLD_STAR_RE.sub(r"*\1*", cleaned)
        cleaned = _BOLD_UNDER_RE.sub(r"*\1*", cleaned)
    else:
        # Messenger does not render Markdown bold/headings — strip markers cleanly
        cleaned = _HEADING_RE.sub(r"\1", cleaned)
        cleaned = _BOLD_STAR_RE.sub(r"\1", cleaned)
        cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)

    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned).strip()
    return cleaned


def _split_oversized_block(block: str, max_len: int) -> list[str]:
    """Split a single paragraph/block that exceeds max_len at sentence or word boundaries."""
    chunks: list[str] = []
    remaining = block.strip()
    while len(remaining) > max_len:
        window = remaining[:max_len]
        # Prefer sentence boundary (Bengali dari ।, period, ?, !) or newline
        cut = max(
            window.rfind("\n"),
            window.rfind("। "),
            window.rfind(". "),
            window.rfind("? "),
            window.rfind("! "),
        )
        if cut >= max_len // 3:
            split_at = cut + 1
        else:
            space_cut = window.rfind(" ")
            split_at = space_cut if space_cut >= max_len // 3 else max_len

        piece = remaining[:split_at].strip()
        if piece:
            chunks.append(piece)
        remaining = remaining[split_at:].strip()

    if remaining:
        chunks.append(remaining)
    return chunks


def split_message_chunks(
    text: str,
    platform: str,
    max_chars: int | None = None,
) -> list[str]:
    """Split a message into Meta-safe chunks without breaking paragraphs or words."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    plat = (platform or "").strip().lower()
    limit = max_chars if (max_chars is not None and max_chars > 0) else PLATFORM_MAX_CHARS.get(plat, 1850)
    if len(cleaned) <= limit:
        return [cleaned]

    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    for para in paragraphs:
        if len(para) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_oversized_block(para, limit))
            continue

        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = para

    if current:
        chunks.append(current)

    return chunks
