"""In-memory sliding-window rate limiting and login brute-force protection.

Pure Python stdlib implementation designed for single-instance Ubuntu VPS
deployments (venv + systemd + Nginx) with bounded memory usage.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from fastapi import Request


def get_client_ip(request: Request) -> str:
    """Resolve real client IP, trusting proxy headers only from loopback proxies (Nginx)."""
    direct_ip = request.client.host if request.client and request.client.host else "unknown"
    if direct_ip in ("127.0.0.1", "::1", "localhost"):
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip:
            return real_ip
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
        self._lock = threading.Lock()

    def check_and_record(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if max_requests <= 0 or window_seconds <= 0:
            return True, 0
        now = self._clock()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                self._prune_all(cutoff)
                if len(self._buckets) >= self._max_keys:
                    # Evict oldest inserted key to keep memory strictly bounded.
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]

            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0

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


class LoginGuard:
    """Brute-force protection for authentication endpoints.

    Tracks failed login attempts per (ip, username) and per IP address,
    enforcing a temporary cooldown lockout once max_failures is reached.
    """

    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_seconds: int = 300,
        lockout_seconds: int = 300,
        ip_max_failures: int | None = None,
        max_keys: int = 10_000,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_failures = max(1, int(max_failures))
        self.window_seconds = max(10, int(window_seconds))
        self.lockout_seconds = max(10, int(lockout_seconds))
        self.ip_max_failures = max(
            self.max_failures,
            int(ip_max_failures) if ip_max_failures is not None else self.max_failures * 3,
        )
        self._max_keys = max(100, int(max_keys))
        self._clock = clock or time.monotonic
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _pair_key(ip: str, username: str) -> str:
        return f"pair:{ip}:{username.strip().lower()}"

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
            retry_after = 0
            for key, limit in ((pair_k, self.max_failures), (ip_k, self.ip_max_failures)):
                bucket = self._failures.setdefault(key, deque())
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                bucket.append(now)
                if len(bucket) >= limit:
                    until = now + self.lockout_seconds
                    self._locked_until[key] = max(self._locked_until.get(key, 0.0), until)
                    bucket.clear()
                    retry_after = max(retry_after, self.lockout_seconds)

            return (retry_after > 0), retry_after

    def record_success(self, ip: str, username: str) -> None:
        """Clear failure counters for the (ip, username) pair on successful login."""
        pair_k = self._pair_key(ip, username)
        with self._lock:
            self._failures.pop(pair_k, None)
            self._locked_until.pop(pair_k, None)

    def active_lockout_count(self) -> int:
        now = self._clock()
        with self._lock:
            expired = [k for k, until in self._locked_until.items() if until <= now]
            for k in expired:
                del self._locked_until[k]
            return len(self._locked_until)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()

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
