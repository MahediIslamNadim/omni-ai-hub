"""Async OpenAI-compatible LLM client with KB retrieval, Multimodal support, Smart Model Routing, and Multi-LLM auto-fallback."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from . import kb_retriever, price_redirect, prompt_shield, quota_guard, reply_cache, security
from .model_registry import llm_circuit_breaker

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
    route_used: str = "text"  # "text" | "multimodal" | "vision" | "audio_stt" | "audio_direct" | "video" | "faq_cache"
    transcript: str = ""
    cache_hit: bool = False


_TOKEN_SPLIT = re.compile(r"[^\w\u0980-\u09FF]+", re.UNICODE)
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_AUDIO_MIME_TO_FORMAT = {
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mp4": "mp4",
    "audio/m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",
    "audio/amr": "amr",
}


def _tokenize(text: str) -> set[str]:
    return kb_retriever.tokenize(text)


def retrieve_relevant_kb(
    user_message: str,
    kb_entries: list[dict[str, Any]],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Rank enabled KB entries using cross-lingual Bengali/Banglish/English matching."""
    return kb_retriever.retrieve_relevant_kb(user_message, kb_entries, top_k=top_k)


def build_reply_language_directive(reply_language: str | None) -> str:
    """Return strict reply-language instruction for 'bn' or 'en', or empty string for 'auto'."""
    mode = (reply_language or "auto").strip().lower()
    if mode == "bn":
        return (
            "STRICT REPLY LANGUAGE RULE: Always reply exclusively in clear, natural, polite Bengali (বাংলা লিপি), "
            "even if the customer writes in English, Banglish, or mixed text. "
            "Keep phone numbers, medical terms, and brand names clear and readable."
        )
    if mode == "en":
        return (
            "STRICT REPLY LANGUAGE RULE: Always reply exclusively in clear, natural, polite English, "
            "regardless of the customer's input language."
        )
    return ""


def build_system_prompt(
    base_prompt: str,
    business_name: str,
    relevant_kb: list[dict[str, Any]],
    reply_language: str = "auto",
    price_call_directive: str = "",
) -> str:
    sections = [
        f"Business Name: {business_name}",
        base_prompt.strip(),
    ]
    lang_directive = build_reply_language_directive(reply_language)
    if lang_directive:
        sections.append(lang_directive)
    if price_call_directive:
        sections.append(price_call_directive)
    if relevant_kb:
        kb_lines = ["\n### Verified Business Knowledge Base (Use these facts strictly):"]
        for item in relevant_kb:
            kb_lines.append(f"- [{item.get('category', 'General')}] {item['title']}: {item['content']}")
        sections.append("\n".join(kb_lines))
    return prompt_shield.harden_system_prompt("\n\n".join(s for s in sections if s))


LLM_PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "gemini",
        "name": "Google Gemini (AI Studio)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api_key_url": "https://aistudio.google.com/apikey",
        "models": {
            "primary": "gemini-3.5-flash-lite",
            "fallback": "gemini-3.8-flash",
            "vision": "gemini-3.5-flash-lite",
            "video": "gemini-3.5-flash-lite",
            "audio_direct": "gemini-3.5-flash-lite",
        },
        "note": "Use your Google AI Studio API key. Supports text, vision, audio, and video via OpenAI-compatible /v1beta/openai.",
    },
    {
        "id": "groq",
        "name": "Groq Cloud",
        "base_url": "https://api.groq.com/openai/v1",
        "api_key_url": "https://console.groq.com/keys",
        "models": {
            "primary": "openai/gpt-oss-120b",
            "fallback": "llama-3.1-8b-instant",
            "vision": "meta-llama/llama-4-scout-17b-16e-instruct",
            "audio_stt": "whisper-large-v3-turbo",
        },
        "note": "Free-tier ultra-fast LPU text LLM (gpt-oss / llama-3.1) and Whisper voice-note transcription.",
    },
    {
        "id": "grok",
        "name": "xAI Grok",
        "base_url": "https://api.grok.com/v1",
        "api_key_url": "https://console.x.ai/",
        "models": {
            "primary": "grok-4.7",
            "fallback": "grok-4.7",
            "vision": "grok-4.7",
        },
        "note": "Official xAI Grok API (requires SpaceXSI / xAI Console credits).",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_url": "https://openrouter.ai/keys",
        "models": {
            "primary": "openrouter/free",
            "fallback": "openrouter/free",
            "vision": "openrouter/free",
        },
        "note": "Unified gateway to free and paid models via a single API key.",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key_url": "https://platform.deepseek.com/api_keys",
        "models": {
            "primary": "deepseek-chat",
            "fallback": "deepseek-chat",
        },
        "note": "Cost-effective OpenAI-compatible text chat model.",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "api_key_url": "https://platform.openai.com/api-keys",
        "models": {
            "primary": "gpt-4o-mini",
            "fallback": "gpt-4o-mini",
            "vision": "gpt-4o-mini",
            "audio_stt": "whisper-1",
        },
        "note": "Official OpenAI Chat Completions and Whisper endpoints.",
    },
    {
        "id": "custom",
        "name": "Custom / FreeLLMAPI",
        "base_url": "http://127.0.0.1:8000/v1",
        "api_key_url": "",
        "models": {
            "primary": "auto",
            "fallback": "auto",
        },
        "note": "Self-hosted or third-party OpenAI-compatible proxy endpoint (defaults to 'auto' routing).",
    },
]

_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _sanitize_http_error(status_code: int, body: str, endpoint: str) -> str:
    """Turn raw HTML or noisy JSON upstream errors into concise, actionable diagnostics."""
    raw = (body or "").strip()
    lower = raw.lower()
    if lower.startswith("<!doctype") or "<html" in lower[:200] or "<title>" in lower[:400]:
        title_match = _HTML_TITLE_RE.search(raw)
        title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
        if not title:
            stripped = re.sub(r"\s+", " ", _HTML_TAG_RE.sub(" ", raw)).strip()
            title = stripped[:120] or "HTML error page"
        hint = (
            " — verify the Base URL points to an OpenAI-compatible endpoint "
            "(for Google Gemini use https://generativelanguage.googleapis.com/v1beta/openai)."
            if status_code == 404
            else ""
        )
        return f"HTTP {status_code} ({title}) from {endpoint}{hint}"

    if raw.startswith("{") or raw.startswith("["):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                parsed = parsed[0]
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and err.get("message"):
                    return f"HTTP {status_code}: {str(err['message']).strip()[:200]}"
                if isinstance(err, str) and err.strip():
                    return f"HTTP {status_code}: {err.strip()[:200]}"
                for key in ("detail", "message"):
                    if parsed.get(key):
                        return f"HTTP {status_code}: {str(parsed[key]).strip()[:200]}"
        except ValueError:
            pass

    compact = re.sub(r"\s+", " ", raw)
    return f"HTTP {status_code}: {compact[:200]}" if compact else f"HTTP {status_code} from {endpoint}"


def _normalize_endpoint(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/chat/completions"):
        return cleaned

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").rstrip("/")

    # Auto-fix common provider base URL mistakes (e.g. Gemini native /v1beta without /openai)
    if host == "generativelanguage.googleapis.com":
        if "/openai" not in path:
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/v1beta/openai/chat/completions"
        return f"{cleaned}/chat/completions"

    if host == "api.groq.com":
        if path in {"", "/openai", "/v1"}:
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/openai/v1/chat/completions"
    elif host == "api.openai.com":
        if path == "":
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/v1/chat/completions"
    elif host == "openrouter.ai":
        if path in {"", "/api"}:
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/api/v1/chat/completions"
    elif host == "api.deepseek.com":
        if path == "":
            return f"{parsed.scheme or 'https'}://{parsed.netloc}/v1/chat/completions"

    return f"{cleaned}/chat/completions"


def _normalize_transcription_endpoint(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/audio/transcriptions"):
        return cleaned
    if cleaned.endswith("/chat/completions"):
        return cleaned[: -len("/chat/completions")] + "/audio/transcriptions"
    return f"{cleaned}/audio/transcriptions"


def _normalize_models_endpoint(base_url: str) -> str:
    """Resolve the OpenAI-compatible /models discovery URL for any provider base URL."""
    chat_url = _normalize_endpoint(base_url)
    if not chat_url:
        return ""
    if chat_url.endswith("/chat/completions"):
        return chat_url[: -len("/chat/completions")] + "/models"
    return chat_url.rstrip("/") + "/models"


async def fetch_available_models(
    base_url: str,
    api_key: str = "",
    timeout_seconds: float = 10.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch and sort available model IDs from an OpenAI-compatible GET /models endpoint."""
    endpoint = _normalize_models_endpoint(base_url)
    if not endpoint:
        return {
            "ok": False,
            "endpoint": "",
            "models": [],
            "error": "Base URL is empty.",
        }
    url_ok, url_reason = security.validate_outbound_url(endpoint, allow_loopback=True)
    if not url_ok:
        return {
            "ok": False,
            "endpoint": endpoint,
            "models": [],
            "error": f"Blocked unsafe endpoint URL: {url_reason}",
        }

    headers: dict[str, str] = {"Accept": "application/json"}
    clean_key = (api_key or "").strip()
    if clean_key:
        headers["Authorization"] = f"Bearer {clean_key}"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=min(max(float(timeout_seconds), 2.0), 30.0))
    try:
        resp = await client.get(endpoint, headers=headers)
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "endpoint": endpoint,
            "models": [],
            "error": f"Connection failed: {exc}",
        }
    finally:
        if owns_client:
            await client.aclose()

    if resp.status_code >= 400:
        return {
            "ok": False,
            "endpoint": endpoint,
            "models": [],
            "error": _sanitize_http_error(resp.status_code, resp.text, endpoint),
        }

    try:
        payload = resp.json()
    except ValueError:
        return {
            "ok": False,
            "endpoint": endpoint,
            "models": [],
            "error": _sanitize_http_error(resp.status_code, resp.text, endpoint),
        }

    raw_items: list[Any] = []
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        raw_items = payload["data"]
    elif isinstance(payload, list):
        raw_items = payload

    seen: set[str] = set()
    models: list[str] = []
    for item in raw_items:
        model_id = ""
        if isinstance(item, dict):
            model_id = str(item.get("id") or item.get("name") or "").strip()
        elif isinstance(item, str):
            model_id = item.strip()
        if model_id and model_id not in seen:
            seen.add(model_id)
            models.append(model_id)
    models.sort()
    return {
        "ok": True,
        "endpoint": endpoint,
        "models": models,
        "error": "",
    }


def _parse_timeout_seconds(raw_val: str | None) -> float:
    try:
        val = float(raw_val or "20")
    except ValueError:
        val = 20.0
    return max(3.0, min(60.0, val))


def _audio_format_from_mime(mime_type: str) -> str:
    cleaned = (mime_type or "").split(";")[0].strip().lower()
    if cleaned in _AUDIO_MIME_TO_FORMAT:
        return _AUDIO_MIME_TO_FORMAT[cleaned]
    if "/" in cleaned:
        sub = cleaned.split("/", 1)[1]
        if sub:
            return sub
    return "ogg"


def build_user_content(
    user_message: str,
    media_items: list[dict[str, Any]] | None = None,
) -> str | list[dict[str, Any]]:
    """Build plain text or OpenAI/Gemini-compatible multimodal content parts (image, audio, video)."""
    text = (user_message or "").strip()
    if not media_items:
        return text

    has_image = any(m.get("kind") == "image" for m in media_items)
    has_audio = any(m.get("kind") == "audio" for m in media_items)
    has_video = any(m.get("kind") == "video" for m in media_items)
    if not text:
        if has_video:
            text = "The customer sent a video. Examine it carefully and reply helpfully in their language."
        elif has_image and has_audio:
            text = "The customer sent an image and a voice note. Understand both and reply helpfully in their language."
        elif has_audio:
            text = "The customer sent a voice note. Listen to it carefully and reply helpfully in the same language."
        else:
            text = "The customer sent an image. Examine it carefully and reply helpfully in their language."

    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for item in media_items:
        raw_bytes: bytes = item.get("data_bytes") or b""
        if not raw_bytes:
            continue
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        kind = item.get("kind")
        mime_type = (item.get("mime_type") or "").split(";")[0].strip().lower()
        if kind == "image":
            img_mime = mime_type if mime_type.startswith("image/") else "image/jpeg"
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{img_mime};base64,{b64}"},
                }
            )
        elif kind == "audio":
            audio_fmt = _audio_format_from_mime(mime_type or "audio/ogg")
            parts.append(
                {
                    "type": "input_audio",
                    "input_audio": {"data": b64, "format": audio_fmt},
                }
            )
        elif kind == "video":
            vid_mime = mime_type if mime_type.startswith("video/") else "video/mp4"
            parts.append(
                {
                    "type": "video_url",
                    "video_url": {"url": f"data:{vid_mime};base64,{b64}"},
                }
            )

    return parts if len(parts) > 1 else text


async def transcribe_audio_whisper(
    *,
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    api_key: str,
    audio_bytes: bytes,
    mime_type: str,
    timeout_seconds: float,
    max_attempts: int = 2,
) -> str:
    """Transcribe a voice note using an OpenAI/Groq-compatible /audio/transcriptions Whisper endpoint."""
    endpoint = _normalize_transcription_endpoint(base_url)
    if not endpoint:
        raise ValueError("Audio STT Base URL is not configured.")
    url_ok, url_reason = security.validate_outbound_url(endpoint, allow_loopback=True)
    if not url_ok:
        raise ValueError(f"Blocked unsafe Audio STT URL: {url_reason}")

    clean_mime = (mime_type or "audio/ogg").split(";")[0].strip().lower() or "audio/ogg"
    ext = _audio_format_from_mime(clean_mime)
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            resp = await client.post(
                endpoint,
                headers=headers,
                files={"file": (f"voice.{ext}", audio_bytes, clean_mime)},
                data={"model": model or "whisper-large-v3-turbo"},
                timeout=timeout_seconds,
            )
            if resp.status_code in _RETRYABLE_STATUS_CODES:
                last_error = RuntimeError(f"STT HTTP {resp.status_code} from {endpoint}")
                if attempt < max_attempts - 1:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                raise last_error
            if resp.status_code >= 400:
                raise RuntimeError(f"STT {_sanitize_http_error(resp.status_code, resp.text, endpoint)}")

            try:
                data = resp.json()
                transcript = (data.get("text") or "").strip() if isinstance(data, dict) else str(data).strip()
            except ValueError:
                transcript = (resp.text or "").strip()

            if not transcript:
                raise RuntimeError("Whisper STT returned an empty transcript.")
            return transcript
        except Exception as exc:
            last_error = exc
            if isinstance(exc, RuntimeError) and str(exc).startswith("STT HTTP 4") and not str(exc).startswith("STT HTTP 429"):
                raise
            if attempt < max_attempts - 1:
                await asyncio.sleep(0.5 * (attempt + 1))

    raise RuntimeError(f"{last_error}")


async def _call_openai_compatible(
    *,
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    api_key: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    timeout_seconds: float,
    max_attempts: int = 2,
    retry_base_delay: float = 0.6,
) -> tuple[str, int]:
    endpoint = _normalize_endpoint(base_url)
    if not endpoint:
        raise ValueError("LLM Base URL is not configured.")
    url_ok, url_reason = security.validate_outbound_url(endpoint, allow_loopback=True)
    if not url_ok:
        raise ValueError(f"Blocked unsafe LLM endpoint URL: {url_reason}")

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
                raise RuntimeError(_sanitize_http_error(resp.status_code, resp.text, endpoint))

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


def _build_messages(
    *,
    system_text: str,
    history: list[dict[str, Any]],
    user_message: str,
    media_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_text}]
    for msg in history:
        role = "user" if msg.get("direction") == "inbound" else "assistant"
        content = (msg.get("content") or "").strip()
        if content:
            messages.append({"role": role, "content": content})

    user_content = build_user_content(user_message, media_items)
    if media_items:
        messages.append({"role": "user", "content": user_content})
    elif not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != user_message.strip():
        messages.append({"role": "user", "content": user_content})
    return messages


async def generate_ai_reply(
    *,
    settings: dict[str, str],
    kb_entries: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    media_items: list[dict[str, Any]] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> LLMResult:
    """Call OpenAI-compatible LLM with Smart Model Routing (Text/Vision/Audio-STT/Video) and auto-failover."""
    base_url = (settings.get("llm_base_url") or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("LLM Base URL is not configured.")

    model = (settings.get("llm_model") or "").strip() or "gemini-3.5-flash-lite"
    api_key = settings.get("llm_api_key") or ""
    temperature = float(settings.get("llm_temperature") or "0.3")
    max_tokens = int(settings.get("llm_max_tokens") or "512")
    timeout_seconds = _parse_timeout_seconds(settings.get("llm_timeout_seconds"))

    fallback_enabled = settings.get("llm_fallback_enabled") == "true"
    fallback_base_url = (settings.get("llm_fallback_base_url") or "").strip().rstrip("/")
    fallback_model = (settings.get("llm_fallback_model") or "").strip() or model
    fallback_api_key = settings.get("llm_fallback_api_key") or ""
    has_fallback = fallback_enabled and bool(fallback_base_url)

    smart_routing = settings.get("smart_routing_enabled") == "true"
    vision_base_url = (settings.get("llm_vision_base_url") or "").strip().rstrip("/")
    vision_model = (settings.get("llm_vision_model") or "").strip() or model
    vision_api_key = settings.get("llm_vision_api_key") or ""

    audio_mode = (settings.get("llm_audio_mode") or "stt_to_text").strip().lower()
    audio_base_url = (settings.get("llm_audio_base_url") or "").strip().rstrip("/")
    audio_model = (settings.get("llm_audio_model") or "").strip() or "whisper-large-v3-turbo"
    audio_api_key = settings.get("llm_audio_api_key") or ""

    video_base_url = (settings.get("llm_video_base_url") or "").strip().rstrip("/")
    video_model = (settings.get("llm_video_model") or "").strip() or model
    video_api_key = settings.get("llm_video_api_key") or ""

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
    started = time.perf_counter()

    try:
        effective_user_message, shield_res = prompt_shield.sanitize_untrusted_user_message(user_message)
        if shield_res.flagged:
            logger.warning(
                "Prompt-injection attempt detected (severity=%s, score=%d, categories=%s)",
                shield_res.severity,
                shield_res.risk_score,
                ",".join(shield_res.categories),
            )
        effective_media_items = media_items
        transcript_text = ""
        stt_fallback_note = ""

        has_video = bool(media_items and any(m.get("kind") == "video" for m in media_items))
        has_image = bool(media_items and any(m.get("kind") == "image" for m in media_items))
        has_audio = bool(media_items and any(m.get("kind") == "audio" for m in media_items))

        # Step 1: Smart Routing — Whisper STT -> Text Model (saves multimodal quota on voice notes)
        route_used = "text" if not media_items else "multimodal"
        target_candidates: list[tuple[str, str, str, str]] = []  # (base_url, model, api_key, provider_tag)

        if smart_routing and has_audio and not has_image and not has_video and audio_mode == "stt_to_text" and audio_base_url:
            transcripts: list[str] = []
            try:
                for item in media_items or []:
                    if item.get("kind") != "audio" or not item.get("data_bytes"):
                        continue
                    tr = await transcribe_audio_whisper(
                        client=client,
                        base_url=audio_base_url,
                        model=audio_model,
                        api_key=audio_api_key,
                        audio_bytes=item["data_bytes"],
                        mime_type=item.get("mime_type") or "audio/ogg",
                        timeout_seconds=timeout_seconds,
                    )
                    if tr:
                        transcripts.append(tr)
            except Exception as stt_exc:
                stt_fallback_note = f"Whisper STT failed ({str(stt_exc)[:140]})"
                logger.warning("%s; falling back to direct multimodal LLM", stt_fallback_note)
                transcripts = []

            if transcripts:
                transcript_text = " ".join(transcripts).strip()
                prefix = effective_user_message.strip()
                effective_user_message = (
                    f"{prefix}\n[Voice Note Transcript]: {transcript_text}"
                    if prefix
                    else f"[Voice Note Transcript]: {transcript_text}"
                )
                effective_media_items = None
                route_used = "audio_stt"
                target_candidates.append((base_url, model, api_key, "primary"))

        # Step 2: Smart Routing — Dedicated Video / Vision / Direct Audio endpoints
        if not target_candidates and smart_routing and effective_media_items:
            if has_video and video_base_url:
                route_used = "video"
                target_candidates.append((video_base_url, video_model, video_api_key, "primary"))
            elif has_image and vision_base_url:
                route_used = "vision"
                target_candidates.append((vision_base_url, vision_model, vision_api_key, "primary"))
            elif has_audio and audio_mode == "direct_audio" and audio_base_url:
                route_used = "audio_direct"
                target_candidates.append((audio_base_url, audio_model, audio_api_key, "primary"))

            # If a dedicated media model was chosen, add Primary LLM as first fallback if different
            if target_candidates:
                ded_url, ded_model, _, _ = target_candidates[0]
                if (ded_url, ded_model) != (base_url, model):
                    target_candidates.append((base_url, model, api_key, "fallback"))

        # Step 3: Default Primary LLM (text or unrouted multimodal)
        if not target_candidates:
            target_candidates.append((base_url, model, api_key, "primary"))

        # Step 4: Append Secondary Fallback LLM if enabled and not already in chain
        if has_fallback:
            already = {(u, m) for u, m, _, _ in target_candidates}
            if (fallback_base_url, fallback_model) not in already:
                target_candidates.append((fallback_base_url, fallback_model, fallback_api_key, "fallback"))

        relevant_kb = retrieve_relevant_kb(effective_user_message, kb_entries)
        system_text = build_system_prompt(
            settings.get("system_prompt", ""),
            settings.get("business_name", "Business"),
            relevant_kb,
            reply_language=settings.get("reply_language", "auto"),
            price_call_directive=price_redirect.build_price_call_directive(settings),
        )
        messages = _build_messages(
            system_text=system_text,
            history=history,
            user_message=effective_user_message,
            media_items=effective_media_items,
        )

        cache_enabled = (settings.get("reply_cache_enabled") or "true").strip().lower() != "false"
        cache_ttl = reply_cache.parse_cache_ttl(settings.get("reply_cache_ttl_seconds"))
        cache_allowed, cache_reason = reply_cache.is_cacheable_query(
            user_message=effective_user_message,
            history=history,
            media_items=effective_media_items,
            temperature=temperature,
            enabled=cache_enabled,
        )
        cache_key = ""
        if cache_allowed and target_candidates:
            prim_url, prim_model, _, _ = target_candidates[0]
            cache_key = reply_cache.build_cache_key(
                user_message=effective_user_message,
                system_text=system_text,
                base_url=prim_url,
                model=prim_model,
                max_tokens=max_tokens,
            )
            cached = reply_cache.faq_reply_cache.get(cache_key)
            if cached is not None:
                latency_ms = int((time.perf_counter() - started) * 1000)
                return LLMResult(
                    reply_text=cached.reply_text,
                    tokens_used=0,
                    latency_ms=latency_ms,
                    matched_kb_titles=list(cached.matched_kb_titles),
                    provider_used="cache",
                    model_used=cached.model_used or prim_model,
                    fallback_reason="",
                    route_used="faq_cache",
                    transcript=transcript_text,
                    cache_hit=True,
                )
        elif cache_enabled:
            reply_cache.faq_reply_cache.record_bypass(cache_reason)

        budget_decision = quota_guard.daily_quota_guard.check_budget(settings)
        if not budget_decision.allowed:
            quota_guard.daily_quota_guard.record_blocked(budget_decision.reason)
            logger.warning("Daily LLM quota budget exceeded: %s", budget_decision.reason)
            latency_ms = int((time.perf_counter() - started) * 1000)
            return LLMResult(
                reply_text=budget_decision.fallback_reply,
                tokens_used=0,
                latency_ms=latency_ms,
                matched_kb_titles=[item["title"] for item in relevant_kb],
                provider_used="quota_guard",
                model_used="budget_cap",
                fallback_reason=budget_decision.reason[:240],
                route_used="quota_guard",
                transcript=transcript_text,
                cache_hit=False,
            )

        failure_reasons: list[str] = []
        if stt_fallback_note:
            failure_reasons.append(stt_fallback_note)

        has_chain_fallback = len(target_candidates) > 1
        for idx, (cand_url, cand_model, cand_key, provider_tag) in enumerate(target_candidates):
            is_first = idx == 0
            has_next = idx < len(target_candidates) - 1
            skip, skip_reason = llm_circuit_breaker.should_skip(
                cand_url, cand_model, has_backup=has_next
            )
            if skip:
                failure_reasons.append(skip_reason)
                logger.warning(
                    "Skipping LLM target %s (%s): %s",
                    cand_url,
                    cand_model,
                    skip_reason,
                )
                continue
            try:
                text, tokens_used = await _call_openai_compatible(
                    client=client,
                    base_url=cand_url,
                    model=cand_model,
                    api_key=cand_key,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout_seconds=timeout_seconds,
                    max_attempts=(2 if has_chain_fallback else 3) if is_first else 2,
                    retry_base_delay=(0.5 if has_chain_fallback else 1.0) if is_first else 0.5,
                )
                llm_circuit_breaker.record_success(cand_url, cand_model)
                latency_ms = int((time.perf_counter() - started) * 1000)
                used_provider = "fallback" if (not is_first or bool(stt_fallback_note)) else provider_tag
                quota_guard.daily_quota_guard.record_usage(
                    tokens_used, provider=used_provider, model=cand_model
                )
                matched_titles = [item["title"] for item in relevant_kb]
                if cache_allowed and cache_key:
                    reply_cache.faq_reply_cache.put(
                        cache_key,
                        reply_text=text,
                        tokens_used=tokens_used,
                        matched_kb_titles=matched_titles,
                        model_used=cand_model,
                        ttl_seconds=cache_ttl,
                    )
                return LLMResult(
                    reply_text=text,
                    tokens_used=tokens_used,
                    latency_ms=latency_ms,
                    matched_kb_titles=[item["title"] for item in relevant_kb],
                    provider_used=used_provider,
                    model_used=cand_model,
                    fallback_reason="; ".join(failure_reasons)[:240] if used_provider == "fallback" else "",
                    route_used=route_used,
                    transcript=transcript_text,
                )
            except Exception as exc:
                reason = str(exc)[:240]
                llm_circuit_breaker.record_failure(cand_url, cand_model, reason)
                failure_reasons.append(reason)
                if idx < len(target_candidates) - 1:
                    next_url, next_model, _, _ = target_candidates[idx + 1]
                    logger.warning(
                        "LLM target %s (%s) failed (%s); failing over to %s (%s)",
                        cand_url,
                        cand_model,
                        reason,
                        next_url,
                        next_model,
                    )
                    continue
                if len(target_candidates) == 1:
                    raise RuntimeError(f"LLM request failed after retries: {exc}") from exc
                raise RuntimeError(
                    f"Primary LLM failed ({failure_reasons[0]}); Fallback LLM also failed ({reason})"
                ) from exc

        raise RuntimeError("No LLM targets available.")
    finally:
        if owns_client:
            await client.aclose()


async def check_llm_target_health(
    *,
    client: httpx.AsyncClient,
    target_id: str,
    label: str,
    base_url: str,
    model: str,
    api_key: str,
    enabled: bool = True,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Run a lightweight single-attempt ping against one configured OpenAI-compatible LLM target."""
    clean_url = (base_url or "").strip()
    resolved = _normalize_endpoint(clean_url)
    base_result: dict[str, Any] = {
        "id": target_id,
        "label": label,
        "configured": bool(clean_url),
        "enabled": enabled,
        "model": model,
        "base_url": clean_url,
        "resolved_endpoint": resolved,
        "status": "unconfigured",
        "latency_ms": 0,
        "tokens_used": 0,
        "error": "",
    }
    if not clean_url:
        return base_result

    started = time.perf_counter()
    try:
        _, tokens = await _call_openai_compatible(
            client=client,
            base_url=clean_url,
            model=model,
            api_key=api_key,
            messages=[{"role": "user", "content": "Reply with OK."}],
            temperature=0.0,
            max_tokens=16,
            timeout_seconds=min(max(3.0, timeout_seconds), 12.0),
            max_attempts=1,
            retry_base_delay=0.1,
        )
        base_result["status"] = "ok"
        base_result["latency_ms"] = int((time.perf_counter() - started) * 1000)
        base_result["tokens_used"] = tokens
    except Exception as exc:
        base_result["status"] = "error"
        base_result["latency_ms"] = int((time.perf_counter() - started) * 1000)
        base_result["error"] = str(exc)[:280]
    return base_result


async def check_all_llm_targets_health(
    settings: dict[str, str],
    targets: list[str] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Run parallel health checks across all configured LLM slots and return structured diagnostics."""
    timeout_seconds = _parse_timeout_seconds(settings.get("llm_timeout_seconds"))
    default_model = (settings.get("llm_model") or "").strip() or "gemini-3.5-flash-lite"
    fallback_enabled = settings.get("llm_fallback_enabled") == "true"
    audio_mode = (settings.get("llm_audio_mode") or "stt_to_text").strip().lower()

    specs: list[dict[str, Any]] = [
        {
            "target_id": "primary",
            "label": "Primary (Text Model)",
            "base_url": (settings.get("llm_base_url") or "").strip(),
            "model": default_model,
            "api_key": settings.get("llm_api_key") or "",
            "enabled": True,
        },
        {
            "target_id": "fallback",
            "label": "Fallback Model",
            "base_url": (settings.get("llm_fallback_base_url") or "").strip(),
            "model": (settings.get("llm_fallback_model") or "").strip() or default_model,
            "api_key": settings.get("llm_fallback_api_key") or "",
            "enabled": fallback_enabled,
        },
        {
            "target_id": "vision",
            "label": "Vision / Image Model",
            "base_url": (settings.get("llm_vision_base_url") or "").strip(),
            "model": (settings.get("llm_vision_model") or "").strip() or default_model,
            "api_key": settings.get("llm_vision_api_key") or "",
            "enabled": settings.get("smart_routing_enabled") == "true",
        },
        {
            "target_id": "video",
            "label": "Video Model",
            "base_url": (settings.get("llm_video_base_url") or "").strip(),
            "model": (settings.get("llm_video_model") or "").strip() or default_model,
            "api_key": settings.get("llm_video_api_key") or "",
            "enabled": settings.get("smart_routing_enabled") == "true",
        },
    ]
    if audio_mode == "direct_audio":
        specs.append(
            {
                "target_id": "audio_direct",
                "label": "Audio Direct Model",
                "base_url": (settings.get("llm_audio_base_url") or "").strip(),
                "model": (settings.get("llm_audio_model") or "").strip() or default_model,
                "api_key": settings.get("llm_audio_api_key") or "",
                "enabled": settings.get("smart_routing_enabled") == "true",
            }
        )

    if targets:
        wanted = {t.strip().lower() for t in targets if t and t.strip()}
        specs = [spec for spec in specs if spec["target_id"] in wanted]

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=min(timeout_seconds, 12.0))
    try:
        results = await asyncio.gather(
            *[
                check_llm_target_health(
                    client=client,
                    timeout_seconds=timeout_seconds,
                    **spec,
                )
                for spec in specs
            ]
        )
    finally:
        if owns_client:
            await client.aclose()

    configured_count = sum(1 for r in results if r["configured"])
    healthy_count = sum(1 for r in results if r["status"] == "ok")
    failed_count = sum(1 for r in results if r["status"] == "error")
    return {
        "results": list(results),
        "summary": {
            "total": len(results),
            "configured": configured_count,
            "healthy": healthy_count,
            "failed": failed_count,
        },
    }
