"""Async OpenAI-compatible LLM client with Knowledge Base retrieval and Multi-LLM auto-fallback."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger("omni_ai_hub.llm")


@dataclass
class LLMResult:
    reply_text: str
    tokens_used: int
    latency_ms: int
    matched_kb_titles: list[str]
    provider_used: str = "primary"  # "primary" | "fallback"
    model_used: str = ""
    fallback_reason: str = ""


_TOKEN_SPLIT = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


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
    # If query is generic (e.g., greeting), still include up to 3 core KB entries as context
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


def _normalize_endpoint(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("/chat/completions") else f"{cleaned}/chat/completions"


def _parse_timeout_seconds(raw_val: str | None) -> float:
    try:
        val = float(raw_val or "20")
    except ValueError:
        val = 20.0
    return max(3.0, min(60.0, val))


async def _call_openai_compatible(
    *,
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    api_key: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    timeout_seconds: float,
    max_attempts: int = 2,
    retry_base_delay: float = 0.6,
) -> tuple[str, int]:
    endpoint = _normalize_endpoint(base_url)
    if not endpoint:
        raise ValueError("LLM Base URL is not configured.")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            resp = await client.post(endpoint, headers=headers, json=payload, timeout=timeout_seconds)
            if resp.status_code in _RETRYABLE_STATUS_CODES:
                last_error = RuntimeError(f"HTTP {resp.status_code} from {endpoint}")
                if attempt < max_attempts - 1:
                    await asyncio.sleep(retry_base_delay * (attempt + 1))
                    continue
                raise last_error
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")

            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            text = ((choice.get("message") or {}).get("content") or "").strip()
            if not text:
                raise RuntimeError("LLM returned an empty response.")
            usage = data.get("usage") or {}
            tokens_used = int(usage.get("total_tokens") or 0)
            return text, tokens_used
        except httpx.HTTPStatusError as exc:
            last_error = exc
            if exc.response.status_code not in _RETRYABLE_STATUS_CODES:
                raise
            if attempt < max_attempts - 1:
                await asyncio.sleep(retry_base_delay * (attempt + 1))
        except Exception as exc:
            last_error = exc
            # Fail fast on non-retryable 4xx errors raised above
            if isinstance(exc, RuntimeError) and str(exc).startswith("HTTP 4") and not str(exc).startswith("HTTP 429"):
                raise
            if attempt < max_attempts - 1:
                await asyncio.sleep(retry_base_delay * (attempt + 1))

    raise RuntimeError(f"{last_error}")


async def generate_ai_reply(
    *,
    settings: dict[str, str],
    kb_entries: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    http_client: httpx.AsyncClient | None = None,
) -> LLMResult:
    """Call primary OpenAI-compatible LLM and automatically fail over to secondary endpoint if configured."""
    base_url = (settings.get("llm_base_url") or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("LLM Base URL is not configured.")

    model = (settings.get("llm_model") or "").strip() or "gemini-2.5-flash"
    api_key = settings.get("llm_api_key") or ""
    temperature = float(settings.get("llm_temperature") or "0.3")
    max_tokens = int(settings.get("llm_max_tokens") or "512")
    timeout_seconds = _parse_timeout_seconds(settings.get("llm_timeout_seconds"))

    fallback_enabled = settings.get("llm_fallback_enabled") == "true"
    fallback_base_url = (settings.get("llm_fallback_base_url") or "").strip().rstrip("/")
    fallback_model = (settings.get("llm_fallback_model") or "").strip() or model
    fallback_api_key = settings.get("llm_fallback_api_key") or ""
    has_fallback = fallback_enabled and bool(fallback_base_url)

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

    # Avoid duplicating the latest message if already in history tail
    if not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != user_message.strip():
        messages.append({"role": "user", "content": user_message.strip()})

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
    started = time.perf_counter()

    try:
        try:
            text, tokens_used = await _call_openai_compatible(
                client=client,
                base_url=base_url,
                model=model,
                api_key=api_key,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_seconds=timeout_seconds,
                max_attempts=2 if has_fallback else 3,
                retry_base_delay=0.5 if has_fallback else 1.0,
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            return LLMResult(
                reply_text=text,
                tokens_used=tokens_used,
                latency_ms=latency_ms,
                matched_kb_titles=[item["title"] for item in relevant_kb],
                provider_used="primary",
                model_used=model,
                fallback_reason="",
            )
        except Exception as primary_exc:
            if not has_fallback:
                raise RuntimeError(f"LLM request failed after retries: {primary_exc}") from primary_exc

            reason = str(primary_exc)[:240]
            logger.warning("Primary LLM failed (%s); failing over to %s (%s)", reason, fallback_base_url, fallback_model)
            try:
                text, tokens_used = await _call_openai_compatible(
                    client=client,
                    base_url=fallback_base_url,
                    model=fallback_model,
                    api_key=fallback_api_key,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout_seconds=timeout_seconds,
                    max_attempts=2,
                    retry_base_delay=0.5,
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                return LLMResult(
                    reply_text=text,
                    tokens_used=tokens_used,
                    latency_ms=latency_ms,
                    matched_kb_titles=[item["title"] for item in relevant_kb],
                    provider_used="fallback",
                    model_used=fallback_model,
                    fallback_reason=reason,
                )
            except Exception as fallback_exc:
                raise RuntimeError(
                    f"Primary LLM failed ({reason}); Fallback LLM also failed ({fallback_exc})"
                ) from fallback_exc
    finally:
        if owns_client:
            await client.aclose()
