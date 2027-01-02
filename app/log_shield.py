"""Global Secret-Redacting Logging Shield & Correlation Context (v2.26.49).

Prevents accidental leakage of API keys, Meta/WhatsApp access tokens, Telegram
bot tokens, Bearer headers, query-string secrets, and ANSI terminal-injection
sequences into systemd journald or application log files across omni_ai_hub,
uvicorn, and httpx loggers — including live `exc_info` tracebacks.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
import logging
import re
import secrets
import threading
import traceback
from typing import Any, Iterator

from app.security import redact_secrets

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{4,64}$")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

request_id_var: ContextVar[str] = ContextVar("omni_request_id", default="-")

DEFAULT_PROTECTED_LOGGERS: tuple[str, ...] = (
    "",
    "omni_ai_hub",
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "httpx",
    "httpcore",
)


def _scrub_log_text(text: str) -> str:
    """Redact secrets and strip ANSI terminal-control escape sequences."""
    cleaned = _ANSI_ESCAPE_RE.sub("", text)
    return redact_secrets(cleaned)


def generate_request_id() -> str:
    return secrets.token_hex(6)


def sanitize_request_id(raw: str | None) -> str:
    """Validate a caller-supplied X-Request-ID or generate a fresh correlation ID."""
    clean = (raw or "").strip()
    if clean and _SAFE_REQ_ID_RE.match(clean):
        return clean
    return generate_request_id()


def get_request_id() -> str:
    return request_id_var.get()


def set_request_id(request_id: str | None) -> Token[str]:
    return request_id_var.set(sanitize_request_id(request_id))


def reset_request_id(token: Token[str]) -> None:
    request_id_var.reset(token)


@contextmanager
def correlation_context(request_id: str | None = None) -> Iterator[str]:
    """Bind a sanitized correlation ID to the current async/thread execution context."""
    rid = sanitize_request_id(request_id)
    token = request_id_var.set(rid)
    try:
        yield rid
    finally:
        request_id_var.reset(token)


class LogShieldMetrics:
    """Thread-safe telemetry for secret-redacting log filter activity."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records_processed = 0
        self._records_redacted = 0
        self._installed_loggers: set[str] = set()

    def record(self, redacted: bool) -> None:
        with self._lock:
            self._records_processed += 1
            if redacted:
                self._records_redacted += 1

    def mark_installed(self, logger_name: str) -> None:
        with self._lock:
            self._installed_loggers.add(logger_name or "root")

    def reset(self) -> None:
        with self._lock:
            self._records_processed = 0
            self._records_redacted = 0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "records_processed": self._records_processed,
                "records_redacted": self._records_redacted,
                "installed_loggers": sorted(self._installed_loggers),
            }


log_shield_metrics = LogShieldMetrics()


def _redact_value(val: Any) -> tuple[Any, bool]:
    """Redact secrets and ANSI escapes inside a log value; returns (val, was_changed)."""
    if isinstance(val, str):
        cleaned = _scrub_log_text(val)
        return cleaned, cleaned != val
    if isinstance(val, Exception):
        raw = str(val)
        cleaned = _scrub_log_text(raw)
        if cleaned != raw:
            return cleaned, True
        return val, False
    return val, False


class SecretRedactingLogFilter(logging.Filter):
    """Logging filter that scrubs secrets and ANSI escapes from messages, args, exc_info, and exc_text."""

    def filter(self, record: logging.LogRecord) -> bool:
        changed = False

        if isinstance(record.msg, str):
            new_msg = _scrub_log_text(record.msg)
            if new_msg != record.msg:
                record.msg = new_msg
                changed = True

        if record.args:
            if isinstance(record.args, dict):
                new_dict: dict[Any, Any] = {}
                dict_changed = False
                for k, v in record.args.items():
                    nv, c = _redact_value(v)
                    new_dict[k] = nv
                    if c:
                        dict_changed = True
                if dict_changed:
                    record.args = new_dict
                    changed = True
            elif isinstance(record.args, tuple):
                new_items: list[Any] = []
                tuple_changed = False
                for item in record.args:
                    nv, c = _redact_value(item)
                    new_items.append(nv)
                    if c:
                        tuple_changed = True
                if tuple_changed:
                    record.args = tuple(new_items)
                    changed = True
            else:
                nv, c = _redact_value(record.args)
                if c:
                    record.args = nv
                    changed = True

        # Format and scrub live exc_info tracebacks before handlers print raw secrets
        if record.exc_info and not record.exc_text:
            try:
                formatted_tb = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                scrubbed_tb = _scrub_log_text(formatted_tb)
                if scrubbed_tb != formatted_tb:
                    record.exc_text = scrubbed_tb
                    record.exc_info = None
                    changed = True
            except Exception:
                pass

        if isinstance(record.exc_text, str) and record.exc_text:
            new_exc = _scrub_log_text(record.exc_text)
            if new_exc != record.exc_text:
                record.exc_text = new_exc
                changed = True

        if not hasattr(record, "request_id"):
            record.request_id = get_request_id()

        log_shield_metrics.record(changed)
        return True


_GLOBAL_FILTER = SecretRedactingLogFilter()


def _attach_filter_idempotent(target: logging.Filterer) -> bool:
    for existing in getattr(target, "filters", []):
        if isinstance(existing, SecretRedactingLogFilter):
            return False
    target.addFilter(_GLOBAL_FILTER)
    return True


def install_global_log_shield(
    logger_names: tuple[str, ...] = DEFAULT_PROTECTED_LOGGERS,
) -> dict[str, Any]:
    """Idempotently attach SecretRedactingLogFilter to root, app, uvicorn, and httpx loggers."""
    attached_count = 0
    for name in logger_names:
        lg = logging.getLogger(name)
        if _attach_filter_idempotent(lg):
            attached_count += 1
        for handler in lg.handlers:
            if _attach_filter_idempotent(handler):
                attached_count += 1
        log_shield_metrics.mark_installed(name)
    return {
        "installed": True,
        "newly_attached": attached_count,
        "protected_loggers": list(logger_names),
    }


def is_installed() -> bool:
    """Return True if SecretRedactingLogFilter is actively attached to the root logger."""
    root = logging.getLogger()
    return any(isinstance(f, SecretRedactingLogFilter) for f in root.filters)
