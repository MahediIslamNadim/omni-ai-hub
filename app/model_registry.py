"""LLM Model Deprecation Guard & Provider Circuit-Breaker (v2.27.0).

Protects production WhatsApp/Messenger auto-replies from two silent failure modes:
1. Deprecated/shut-down upstream model IDs (e.g. Gemini 2.5 or Groq llama-3.3-70b-versatile)
   by flagging them in Health Doctor & Intelligence Hub with verified replacements.
2. Repeated 15-30s timeout stalls when a primary LLM endpoint is down or rate-limited,
   via a lightweight in-memory circuit-breaker that fails over to the secondary LLM in 0ms.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


# Known deprecated/retired model IDs (exact lowercase match or prefix match)
_EXACT_DEPRECATIONS: dict[str, tuple[str, str]] = {
    "gemini-2.5-flash": (
        "Gemini 2.5 Flash was deprecated on Nov 2, 2026.",
        "gemini-3.5-flash-lite",
    ),
    "gemini-2.5-pro": (
        "Gemini 2.5 Pro was deprecated on Nov 2, 2026.",
        "gemini-3.8-flash",
    ),
    "gemini-2.5-flash-lite": (
        "Gemini 2.5 Flash-Lite was superseded by the Gemini 3.5 series.",
        "gemini-3.5-flash-lite",
    ),
    "gemini-4-argon": (
        "Gemini 4 Argon was deprecated on Dec 15, 2026.",
        "gemini-4-carbon",
    ),
    "llama-3.3-70b-versatile": (
        "Groq retired llama-3.3-70b-versatile from free/developer tiers on Aug 16, 2026.",
        "openai/gpt-oss-120b",
    ),
    "llama-3.1-70b-versatile": (
        "Groq decommissioned llama-3.1-70b-versatile.",
        "openai/gpt-oss-120b",
    ),
    "llama3-70b-8192": (
        "Groq decommissioned llama3-70b-8192.",
        "llama-3.1-8b-instant",
    ),
    "mixtral-8x7b-32768": (
        "Groq decommissioned mixtral-8x7b-32768.",
        "openai/gpt-oss-20b",
    ),
    "google/gemini-2.0-flash-exp:free": (
        "Gemini 2.0 Flash experimental free route was retired.",
        "openrouter/free",
    ),
    "gpt-3.5-turbo": (
        "gpt-3.5-turbo is a legacy OpenAI model.",
        "gpt-4o-mini",
    ),
    "gpt-4-vision-preview": (
        "gpt-4-vision-preview was retired by OpenAI.",
        "gpt-4o-mini",
    ),
}

_PREFIX_DEPRECATIONS: tuple[tuple[str, str, str], ...] = (
    ("gemini-1.0-", "Gemini 1.0 models were shut down.", "gemini-3.5-flash-lite"),
    ("gemini-1.5-", "Gemini 1.5 models were shut down.", "gemini-3.5-flash-lite"),
    ("gemini-2.0-", "Gemini 2.0 models were deprecated.", "gemini-3.5-flash-lite"),
    ("gemini-2.5-", "Gemini 2.5 models were deprecated in Nov 2026.", "gemini-3.5-flash-lite"),
)


def normalize_model_id(model_id: str) -> str:
    """Normalize a model identifier (strips Google's optional 'models/' prefix)."""
    cleaned = (model_id or "").strip()
    if cleaned.lower().startswith("models/"):
        cleaned = cleaned[7:].strip()
    return cleaned


def check_model_deprecation(model_id: str) -> dict[str, Any]:
    """Check whether a configured model ID is known to be deprecated or retired."""
    normalized = normalize_model_id(model_id)
    lower = normalized.lower()
    if not lower or lower == "auto":
        return {
            "deprecated": False,
            "model": normalized or "auto",
            "reason": "",
            "recommended": "",
        }

    if lower in _EXACT_DEPRECATIONS:
        reason, recommended = _EXACT_DEPRECATIONS[lower]
        return {
            "deprecated": True,
            "model": normalized,
            "reason": reason,
            "recommended": recommended,
        }

    for prefix, reason, recommended in _PREFIX_DEPRECATIONS:
        if lower.startswith(prefix):
            return {
                "deprecated": True,
                "model": normalized,
                "reason": reason,
                "recommended": recommended,
            }

    return {
        "deprecated": False,
        "model": normalized,
        "reason": "",
        "recommended": "",
    }


def audit_configured_models(settings: dict[str, str]) -> list[dict[str, Any]]:
    """Inspect all active LLM slots in settings and return deprecated model warnings."""
    slots: list[tuple[str, str, bool]] = [
        ("primary", "llm_model", True),
        (
            "fallback",
            "llm_fallback_model",
            (settings.get("llm_fallback_enabled") or "false").lower() == "true",
        ),
        (
            "vision",
            "llm_vision_model",
            (settings.get("smart_routing_enabled") or "false").lower() == "true"
            and bool((settings.get("llm_vision_base_url") or "").strip()),
        ),
        (
            "audio",
            "llm_audio_model",
            (settings.get("smart_routing_enabled") or "false").lower() == "true"
            and bool((settings.get("llm_audio_base_url") or "").strip()),
        ),
        (
            "video",
            "llm_video_model",
            (settings.get("smart_routing_enabled") or "false").lower() == "true"
            and bool((settings.get("llm_video_base_url") or "").strip()),
        ),
    ]

    warnings: list[dict[str, Any]] = []
    for slot_name, setting_key, is_active in slots:
        if not is_active:
            continue
        model_val = (settings.get(setting_key) or "").strip()
        if not model_val:
            continue
        result = check_model_deprecation(model_val)
        if result["deprecated"]:
            warnings.append(
                {
                    "slot": slot_name,
                    "setting_key": setting_key,
                    "model": result["model"],
                    "reason": result["reason"],
                    "recommended": result["recommended"],
                }
            )
    return warnings


@dataclass
class _CircuitEntry:
    key: str
    base_url: str
    model: str
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    total_short_circuits: int = 0
    opened_at: float = 0.0
    last_failure_at: float = 0.0
    last_success_at: float = 0.0
    last_error: str = ""


class ProviderCircuitBreaker:
    """Thread-safe in-memory circuit-breaker for OpenAI-compatible LLM endpoints."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldown_seconds: float = 120.0,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(5.0, float(cooldown_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, _CircuitEntry] = {}

    @staticmethod
    def make_key(base_url: str, model: str) -> str:
        norm_url = (base_url or "").strip().rstrip("/").lower()
        norm_model = normalize_model_id(model).lower()
        return f"{norm_url}::{norm_model}"

    def _compute_state(self, entry: _CircuitEntry, now: float) -> tuple[str, int]:
        if entry.opened_at <= 0.0:
            return "closed", 0
        elapsed = now - entry.opened_at
        if elapsed < self.cooldown_seconds:
            remaining = max(1, int(round(self.cooldown_seconds - elapsed)))
            return "open", remaining
        return "half_open", 0

    def should_skip(
        self,
        base_url: str,
        model: str,
        *,
        has_backup: bool,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """Return (True, reason) when target is OPEN and a backup candidate exists."""
        if not has_backup:
            return False, ""
        key = self.make_key(base_url, model)
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if not entry:
                return False, ""
            state, remaining = self._compute_state(entry, ts)
            if state == "open":
                entry.total_short_circuits += 1
                return (
                    True,
                    f"Circuit open for {entry.model} ({remaining}s cooldown left; fast failover)",
                )
            return False, ""

    def record_success(
        self,
        base_url: str,
        model: str,
        *,
        now: float | None = None,
    ) -> None:
        key = self.make_key(base_url, model)
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = _CircuitEntry(
                    key=key,
                    base_url=(base_url or "").strip().rstrip("/"),
                    model=normalize_model_id(model),
                )
                self._entries[key] = entry
            entry.consecutive_failures = 0
            entry.opened_at = 0.0
            entry.total_successes += 1
            entry.last_success_at = ts
            entry.last_error = ""

    def record_failure(
        self,
        base_url: str,
        model: str,
        reason: str,
        *,
        now: float | None = None,
    ) -> str:
        """Record an upstream failure and return the resulting state ('closed' or 'open')."""
        key = self.make_key(base_url, model)
        ts = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = _CircuitEntry(
                    key=key,
                    base_url=(base_url or "").strip().rstrip("/"),
                    model=normalize_model_id(model),
                )
                self._entries[key] = entry
            entry.consecutive_failures += 1
            entry.total_failures += 1
            entry.last_failure_at = ts
            entry.last_error = (reason or "")[:200]
            if entry.consecutive_failures >= self.failure_threshold:
                entry.opened_at = ts
                return "open"
            return "closed"

    def reset(self, key: str | None = None) -> int:
        """Reset one circuit key or all tracked circuits; returns number cleared."""
        with self._lock:
            if key:
                norm = key.strip().lower()
                if norm in self._entries:
                    del self._entries[norm]
                    return 1
                return 0
            count = len(self._entries)
            self._entries.clear()
            return count

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        """Return a JSON-serializable summary of all tracked LLM provider circuits."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            items: list[dict[str, Any]] = []
            open_count = 0
            half_open_count = 0
            closed_count = 0
            total_short_circuits = 0

            for entry in self._entries.values():
                state, remaining = self._compute_state(entry, ts)
                if state == "open":
                    open_count += 1
                elif state == "half_open":
                    half_open_count += 1
                else:
                    closed_count += 1
                total_short_circuits += entry.total_short_circuits
                items.append(
                    {
                        "key": entry.key,
                        "base_url": entry.base_url,
                        "model": entry.model,
                        "state": state,
                        "cooldown_remaining_s": remaining,
                        "consecutive_failures": entry.consecutive_failures,
                        "total_failures": entry.total_failures,
                        "total_successes": entry.total_successes,
                        "total_short_circuits": entry.total_short_circuits,
                        "last_error": entry.last_error,
                    }
                )

            items.sort(
                key=lambda x: (
                    0 if x["state"] == "open" else (1 if x["state"] == "half_open" else 2),
                    -x["consecutive_failures"],
                    x["key"],
                )
            )
            return {
                "failure_threshold": self.failure_threshold,
                "cooldown_seconds": int(self.cooldown_seconds),
                "open_count": open_count,
                "half_open_count": half_open_count,
                "closed_count": closed_count,
                "total_short_circuits": total_short_circuits,
                "targets": items,
            }


# Process-wide singleton used by app/llm_client.py, app/health_doctor.py & intelligence_hub.py
llm_circuit_breaker = ProviderCircuitBreaker(failure_threshold=3, cooldown_seconds=120.0)
