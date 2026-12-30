"""Step 30 tests: Rate limiter & LoginGuard hardening (IP validation, headers, progressive backoff)."""

from types import SimpleNamespace

from app.rate_limiter import LoginGuard, SlidingWindowRateLimiter, get_client_ip


def _make_request(host: str, headers: dict[str, str] | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=host),
        headers=headers or {},
    )


def test_get_client_ip_validates_headers_and_unwraps_ipv4_mapped_ipv6():
    req_cf = _make_request("::ffff:127.0.0.1", {"CF-Connecting-IP": "103.120.5.9"})
    assert get_client_ip(req_cf) == "103.120.5.9"

    req_xff = _make_request("127.0.0.1", {"X-Forwarded-For": "not-an-ip, 203.0.113.42:443"})
    assert get_client_ip(req_xff) == "203.0.113.42"

    req_direct = _make_request("198.51.100.7", {"X-Forwarded-For": "1.2.3.4", "CF-Connecting-IP": "5.6.7.8"})
    assert get_client_ip(req_direct) == "198.51.100.7"


def test_sliding_window_headers_and_stats():
    now = [1000.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0])

    ok1, ra1, h1 = limiter.check_with_headers("ip:1", max_requests=2, window_seconds=60)
    assert ok1 is True and ra1 == 0
    assert h1["X-RateLimit-Limit"] == "2"
    assert h1["X-RateLimit-Remaining"] == "1"

    ok2, ra2, h2 = limiter.check_with_headers("ip:1", max_requests=2, window_seconds=60)
    assert ok2 is True and ra2 == 0
    assert h2["X-RateLimit-Remaining"] == "0"

    ok3, ra3, h3 = limiter.check_with_headers("ip:1", max_requests=2, window_seconds=60)
    assert ok3 is False and ra3 > 0
    assert h3["X-RateLimit-Remaining"] == "0"
    assert "Retry-After" in h3

    st = limiter.stats()
    assert st["active_keys"] == 1
    assert st["total_allowed"] == 2
    assert st["total_blocked"] == 1


def test_login_guard_progressive_exponential_backoff_and_reset_on_success():
    now = [5000.0]
    guard = LoginGuard(
        max_failures=2,
        window_seconds=300,
        lockout_seconds=60,
        max_lockout_seconds=200,
        ip_max_failures=20,
        clock=lambda: now[0],
    )

    assert guard.record_failure("10.0.0.1", "nadim") == (False, 0)
    locked1, ra1 = guard.record_failure("10.0.0.1", "nadim")
    assert locked1 is True and ra1 == 60

    now[0] += 65
    assert guard.is_locked("10.0.0.1", "nadim") == (False, 0)
    guard.record_failure("10.0.0.1", "nadim")
    locked2, ra2 = guard.record_failure("10.0.0.1", "nadim")
    assert locked2 is True and ra2 == 120

    now[0] += 125
    guard.record_failure("10.0.0.1", "nadim")
    locked3, ra3 = guard.record_failure("10.0.0.1", "nadim")
    assert locked3 is True and ra3 == 200

    now[0] += 205
    guard.record_success("10.0.0.1", "nadim")
    guard.record_failure("10.0.0.1", "nadim")
    locked_reset, ra_reset = guard.record_failure("10.0.0.1", "nadim")
    assert locked_reset is True and ra_reset == 60
    assert guard.stats()["active_lockouts"] >= 1
