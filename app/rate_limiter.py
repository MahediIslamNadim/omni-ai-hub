"""In-memory sliding-window rate limiting and login brute-force protection.

Pure Python stdlib implementation designed for single-instance Ubuntu VPS
deployments (venv + systemd + Nginx/Cloudflare) with strict bounded memory,
anti-spoofing right-to-left proxy IP extraction, progressive lockout backoff,
and rate-limit/brute-force telemetry.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import deque
from typing import Any, Callable, Iterable

from fastapi import Request

_DEFAULT_TRUSTED_PROXIES: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_MAX_USERNAME_KEY_LEN = 128


def _normalize_ip(raw: str) -> str | None:
    """Validate and normalize an IPv4/IPv6 string (unwrapping ::ffff: IPv4-mapped addresses)."""
    candidate = (raw or "").strip()
    if not candidate:
        return None
    # Strip optional IPv6 brackets or port suffix on IPv4 (e.g. 1.2.3.4:5678)
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    elif candidate.count(":") == 1 and "." in candidate:
        candidate = candidate.split(":", 1)[0]
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return str(addr.ipv4_mapped)
    return str(addr)


def _build_trusted_proxy_set(trusted_proxies: Iterable[str] | None) -> frozenset[str]:
    if trusted_proxies is None:
        return _DEFAULT_TRUSTED_PROXIES
    normalized: set[str] = set(_DEFAULT_TRUSTED_PROXIES)
    for item in trusted_proxies:
        norm = _normalize_ip(item)
        if norm:
            normalized.add(norm)
        elif item and item.strip().lower() == "localhost":
            normalized.add("localhost")
    return frozenset(normalized)


def get_client_ip(
    request: Request,
    *,
    trusted_proxies: Iterable[str] | None = None,
) -> str:
    """Resolve real client IP, trusting proxy headers only from trusted proxies (Nginx/loopback).

    Uses right-to-left peeling on X-Forwarded-For so an attacker cannot bypass
    rate limits or brute-force lockouts by injecting a fake leftmost IP.
    """
    raw_direct = request.client.host if request.client and request.client.host else ""
    direct_norm = _normalize_ip(raw_direct)
    direct_ip = direct_norm or (raw_direct.strip() or "unknown")

    trusted = _build_trusted_proxy_set(trusted_proxies)
    if direct_ip in trusted:
        for header_name in ("CF-Connecting-IP", "X-Real-IP"):
            val = _normalize_ip(request.headers.get(header_name, ""))
            if val:
                return val
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            rightmost_valid: str | None = None
            for part in reversed(xff.split(",")):
                val = _normalize_ip(part)
                if not val:
                    continue
                if rightmost_valid is None:
                    rightmost_valid = val
                if val not in trusted:
                    return val
            if rightmost_valid:
                return rightmost_valid
    return direct_ip


class SlidingWindowRateLimiter:
    """Thread-safe, memory-bounded sliding-window request rate limiter."""

    def __init__(
        self,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_keys = max(100, int(max_keys))
        self._clock = clock or time.monotonic
        self._buckets: dict[str, deque[float]] = {}
        self._total_allowed = 0
        self._total_blocked = 0
        self._lock = threading.Lock()

    def check_and_record(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        allowed, retry_after, _ = self.check_with_headers(
            key,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        return allowed, retry_after

    def peek(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int, int]:
        """Inspect current quota without mutating counters: (allowed, remaining, retry_after)."""
        if max_requests <= 0 or window_seconds <= 0:
            return True, max(0, max_requests), 0
        now = self._clock()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return True, max_requests, 0
            active = [ts for ts in bucket if ts > cutoff]
            if len(active) >= max_requests:
                retry_after = max(1, int(active[0] + window_seconds - now) + 1)
                return False, 0, retry_after
            return True, max(0, max_requests - len(active)), 0

    def check_with_headers(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int, dict[str, str]]:
        """Return (allowed, retry_after_seconds, standard_rate_limit_headers)."""
        if max_requests <= 0 or window_seconds <= 0:
            return True, 0, {}
        now = self._clock()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                self._prune_all(cutoff)
                if len(self._buckets) >= self._max_keys:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]

            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                self._total_blocked += 1
                headers = {
                    "X-RateLimit-Limit": str(max_requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(retry_after),
                    "Retry-After": str(retry_after),
                }
                return False, retry_after, headers

            bucket.append(now)
            self._total_allowed += 1
            remaining = max(0, max_requests - len(bucket))
            reset_in = max(1, int(bucket[0] + window_seconds - now) + 1)
            headers = {
                "X-RateLimit-Limit": str(max_requests),
                "X-RateLimit-Remaining": str(remaining),
                "X-RateLimit-Reset": str(reset_in),
            }
            return True, 0, headers

    def stats(self) -> dict[str, int]:
        """Return a thread-safe snapshot of rate limiter counters."""
        with self._lock:
            return {
                "active_keys": len(self._buckets),
                "max_keys": self._max_keys,
                "total_allowed": self._total_allowed,
                "total_blocked": self._total_blocked,
            }

    def _prune_all(self, cutoff: float) -> None:
        empty_keys: list[str] = []
        for k, bucket in self._buckets.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                empty_keys.append(k)
        for k in empty_keys:
            del self._buckets[k]

    def clear(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._total_allowed = 0
            self._total_blocked = 0


class LoginGuard:
    """Brute-force protection for authentication endpoints with progressive lockout backoff.

    Tracks failed login attempts per (ip, username) and per IP address,
    enforcing a temporary cooldown lockout once max_failures is reached and
    doubling cooldown duration on repeated consecutive lockouts up to max_lockout_seconds.
    """

    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_seconds: int = 300,
        lockout_seconds: int = 300,
        max_lockout_seconds: int = 3600,
        ip_max_failures: int | None = None,
        max_keys: int = 10_000,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_failures = max(1, int(max_failures))
        self.window_seconds = max(10, int(window_seconds))
        self.lockout_seconds = max(10, int(lockout_seconds))
        self.max_lockout_seconds = max(self.lockout_seconds, int(max_lockout_seconds))
        self.ip_max_failures = max(
            self.max_failures,
            int(ip_max_failures) if ip_max_failures is not None else self.max_failures * 3,
        )
        self._max_keys = max(100, int(max_keys))
        self._clock = clock or time.monotonic
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._lockout_strikes: dict[str, int] = {}
        self._total_failures = 0
        self._total_lockouts_triggered = 0
        self._total_successes = 0
        self._lock = threading.Lock()

    @staticmethod
    def _pair_key(ip: str, username: str) -> str:
        clean_user = (username or "").strip().lower()[:_MAX_USERNAME_KEY_LEN]
        return f"pair:{ip}:{clean_user}"

    @staticmethod
    def _ip_key(ip: str) -> str:
        return f"ip:{ip}"

    def is_locked(self, ip: str, username: str) -> tuple[bool, int]:
        """Check whether the (ip, username) pair or IP is currently locked out."""
        now = self._clock()
        pair_k = self._pair_key(ip, username)
        ip_k = self._ip_key(ip)
        with self._lock:
            for k in (pair_k, ip_k):
                until = self._locked_until.get(k, 0.0)
                if until > now:
                    return True, max(1, int(until - now) + 1)
                if until:
                    self._locked_until.pop(k, None)
        return False, 0

    def record_failure(self, ip: str, username: str) -> tuple[bool, int]:
        """Record a failed login attempt and return (now_locked, retry_after_seconds)."""
        now = self._clock()
        cutoff = now - self.window_seconds
        pair_k = self._pair_key(ip, username)
        ip_k = self._ip_key(ip)

        with self._lock:
            self._enforce_bounds(cutoff, now)
            self._total_failures += 1
            retry_after = 0
            for key, limit in ((pair_k, self.max_failures), (ip_k, self.ip_max_failures)):
                bucket = self._failures.setdefault(key, deque())
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                bucket.append(now)
                if len(bucket) >= limit:
                    strikes = self._lockout_strikes.get(key, 0) + 1
                    self._lockout_strikes[key] = strikes
                    duration = min(
                        self.max_lockout_seconds,
                        self.lockout_seconds * (2 ** (strikes - 1)),
                    )
                    until = now + duration
                    self._locked_until[key] = max(self._locked_until.get(key, 0.0), until)
                    bucket.clear()
                    retry_after = max(retry_after, duration)

            if retry_after > 0:
                self._total_lockouts_triggered += 1
            return (retry_after > 0), retry_after

    def record_success(self, ip: str, username: str) -> None:
        """Clear failure counters, lockout, and strike history for the (ip, username) pair."""
        pair_k = self._pair_key(ip, username)
        with self._lock:
            self._total_successes += 1
            self._failures.pop(pair_k, None)
            self._locked_until.pop(pair_k, None)
            self._lockout_strikes.pop(pair_k, None)

    def active_lockout_count(self) -> int:
        now = self._clock()
        with self._lock:
            expired = [k for k, until in self._locked_until.items() if until <= now]
            for k in expired:
                del self._locked_until[k]
            return len(self._locked_until)

    def active_lockouts_detail(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return bounded, sorted summary of currently active lockouts for security monitoring."""
        now = self._clock()
        cap = max(1, int(limit))
        with self._lock:
            expired = [k for k, until in self._locked_until.items() if until <= now]
            for k in expired:
                del self._locked_until[k]
            items: list[dict[str, Any]] = []
            for key, until in self._locked_until.items():
                scope, target = key.split(":", 1) if ":" in key else ("unknown", key)
                items.append(
                    {
                        "scope": scope,
                        "target": target,
                        "remaining_seconds": max(1, int(until - now) + 1),
                        "strikes": self._lockout_strikes.get(key, 1),
                    }
                )
            items.sort(key=lambda item: item["remaining_seconds"], reverse=True)
            return items[:cap]

    def stats(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of login guard state and lifetime telemetry."""
        now = self._clock()
        with self._lock:
            expired = [k for k, until in self._locked_until.items() if until <= now]
            for k in expired:
                del self._locked_until[k]
            return {
                "tracked_failure_keys": len(self._failures),
                "active_lockouts": len(self._locked_until),
                "tracked_strikes": len(self._lockout_strikes),
                "max_keys": self._max_keys,
                "total_failures": self._total_failures,
                "total_lockouts_triggered": self._total_lockouts_triggered,
                "total_successes": self._total_successes,
            }

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()
            self._lockout_strikes.clear()
            self._total_failures = 0
            self._total_lockouts_triggered = 0
            self._total_successes = 0

    def _enforce_bounds(self, cutoff: float, now: float) -> None:
        if len(self._failures) >= self._max_keys:
            stale = [k for k, b in self._failures.items() if not b or b[-1] <= cutoff]
            for k in stale:
                del self._failures[k]
            if len(self._failures) >= self._max_keys:
                oldest = next(iter(self._failures))
                del self._failures[oldest]
        if len(self._locked_until) >= self._max_keys:
            expired = [k for k, until in self._locked_until.items() if until <= now]
            for k in expired:
                del self._locked_until[k]
            if len(self._locked_until) >= self._max_keys:
                oldest = next(iter(self._locked_until))
                del self._locked_until[oldest]
        if len(self._lockout_strikes) >= self._max_keys:
            oldest = next(iter(self._lockout_strikes))
            del self._lockout_strikes[oldest]
