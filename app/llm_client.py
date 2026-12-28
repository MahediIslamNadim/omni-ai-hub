"""Async OpenAI-compatible LLM client with Knowledge Base relevance retrieval."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class LLMResult:
    reply_text: str
    tokens_used: int
    latency_ms: int
    matched_kb_titles: list[str]


_TOKEN_SPLIT = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)


def _tokenize(text: str) -> set[str]:
    return {tok.lower() for tok in _TOKEN_SPLIT.split(text) if len(tok) >= 2}


def retrieve_relevant_kb(
    user_message: str,
    kb_entries: list[dict[str, Any]],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Rank enabled KB entries by keyword and Bengali/English lexical overlap."""
    if not kb_entries:
        return []
    query_tokens = _tokenize(user_message)
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in kb_entries:
        title_tokens = _tokenize(entry.get("title", ""))
        kw_tokens = _tokenize(entry.get("keywords", ""))
        body_tokens = _tokenize(entry.get("content", ""))
        score = (
            3.0 * len(query_tokens & kw_tokens)
            + 2.0 * len(query_tokens & title_tokens)
            + 1.0 * len(query_tokens & body_tokens)
        )
        scored.append((score, entry))

    scored.sort(key=lambda item: item[0], reverse=True)
    relevant = [entry for score, entry in scored if score > 0][:top_k]
    if relevant:
        return relevant
    return [entry for _, entry in scored[: min(3, len(scored))]]


def build_system_prompt(
    base_prompt: str,
    business_name: str,
    relevant_kb: list[dict[str, Any]],
) -> str:
    sections = [
        f"Business Name: {business_name}",
        base_prompt.strip(),
    ]
    if relevant_kb:
        kb_lines = ["\n### Verified Business Knowledge Base (Use these facts strictly):"]
        for item in relevant_kb:
            kb_lines.append(f"- [{item.get('category', 'General')}] {item['title']}: {item['content']}")
        sections.append("\n".join(kb_lines))
    return "\n\n".join(s for s in sections if s)


async def generate_ai_reply(
    *,
    settings: dict[str, str],
    kb_entries: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    http_client: httpx.AsyncClient | None = None,
) -> LLMResult:
    """Call any OpenAI-compatible chat completions endpoint (freellmapi, Gemini, OpenAI, Groq)."""
    base_url = (settings.get("llm_base_url") or "").rstrip("/")
    if not base_url:
        raise ValueError("LLM Base URL is not configured.")
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"

    model = settings.get("llm_model") or "gemini-2.5-flash"
    api_key = settings.get("llm_api_key") or ""
    temperature = float(settings.get("llm_temperature") or "0.3")
    max_tokens = int(settings.get("llm_max_tokens") or "512")

    relevant_kb = retrieve_relevant_kb(user_message, kb_entries)
    system_text = build_system_prompt(
        settings.get("system_prompt", ""),
        settings.get("business_name", "Business"),
        relevant_kb,
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system_text}]
    for msg in history:
        role = "user" if msg.get("direction") == "inbound" else "assistant"
        content = (msg.get("content") or "").strip()
        if content:
            messages.append({"role": role, "content": content})

    if not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != user_message.strip():
        messages.append({"role": "user", "content": user_message.strip()})

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=35.0)
    started = time.perf_counter()
    last_error: Exception | None = None

    try:
        for attempt in range(3):
            try:
                resp = await client.post(endpoint, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    await asyncio.sleep(1.2 * (attempt + 1))
                    continue
                resp.raise_for_status()
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                text = ((choice.get("message") or {}).get("content") or "").strip()
                if not text:
                    raise RuntimeError("LLM returned an empty response.")
                usage = data.get("usage") or {}
                tokens_used = int(usage.get("total_tokens") or 0)
                latency_ms = int((time.perf_counter() - started) * 1000)
                return LLMResult(
                    reply_text=text,
                    tokens_used=tokens_used,
                    latency_ms=latency_ms,
                    matched_kb_titles=[item["title"] for item in relevant_kb],
                )
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(1.0 * (attempt + 1))
        raise RuntimeError(f"LLM request failed after retries: {last_error}")
    finally:
        if owns_client:
            await client.aclose()
