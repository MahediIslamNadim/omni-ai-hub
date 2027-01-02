"""Tests for v2.26.50 — Network-Edge Security Hardening (Anti-Spoofing XFF, Obfuscated-IP SSRF, Secret Redaction & LoginGuard Telemetry)."""

from __future__ import annotations

from types import SimpleNamespace

from app import __version__, security
from app.rate_limiter import LoginGuard, SlidingWindowRateLimiter, get_client_ip


def _make_req(host: str, headers: dict[str, str] | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=host),
        headers=headers or {},
    )


def test_v22650_version_and_obfuscated_ip_crlf_ssrf_defense():
    assert __version__ == "2.26.50"
    security.ssrf_metrics.reset()

    obfuscated_ssrf_urls = [
        # Decimal, hex, octal, and shortened IPv4 cloud-metadata / loopback / 0/8 bypasses
        "http://2852039166/latest/meta-data/",              # 169.254.169.254 decimal
        "http://0xa9fea9fe/latest/meta-data/",              # 169.254.169.254 hex
        "http://0251.0376.0251.0376/latest/meta-data/",     # 169.254.169.254 octal
        "http://169.254.43518/latest/meta-data/",           # 169.254.169.254 3-part short
        "http://[::ffff:a9fe:a9fe]/latest/meta-data/",      # IPv4-mapped IPv6 hex metadata
        "http://0.0.0.1:8000/v1",                           # 0.0.0.0/8 Linux loopback alias
        "http://0/v1",                                      # 0.0.0.0 single-int
        "http://100.64.0.10/internal",                      # RFC 6598 CGNAT / Tailscale
        "http://1.1.1.1.in-addr.arpa/",                     # .arpa host
        "https://api.openai.com/v1\r\nX-Injected: evil",    # CRLF injection
        "https://api.openai.com/v1 path",                   # whitespace in URL
    ]
    for url in obfuscated_ssrf_urls:
        ok, reason = security.validate_outbound_url(url, allow_loopback=True)
        assert ok is False, f"Expected SSRF block for {url!r}, got ok=True"
        assert reason

    # mDNS .local host blocked when allow_loopback=False
    ok_mdns, _ = security.validate_outbound_url("http://printer.local/api", allow_loopback=False)
    assert ok_mdns is False

    # Obfuscated loopback (2130706433 == 127.0.0.1, 127.1 == 127.0.0.1, sub.localhost)
    for lb_url in ("http://2130706433:8000/v1", "http://127.1:8000/v1", "http://api.localhost:8000/v1"):
        ok_blocked, _ = security.validate_outbound_url(lb_url, allow_loopback=False)
        assert ok_blocked is False
        ok_allowed, _ = security.validate_outbound_url(lb_url, allow_loopback=True)
        assert ok_allowed is True

    # Public HTTPS endpoint remains allowed
    ok_pub, _ = security.validate_outbound_url("https://api.groq.com/openai/v1/chat/completions", allow_loopback=False)
    assert ok_pub is True


def test_v22650_expanded_secret_redaction_and_session_token_bounds():
    sample = (
        "gh=ghp_1234567890abcdefghij1234567890abcd "
        "aws=AKIAIOSFODNN7EXAMPLE "
        "hf=hf_abcdefghijklmnopqrstuvwxyz123456 "
        "jwt=eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOjEsInVzciI6ImFkbWluIn0.abcdefghijk1234567890"
    )
    redacted = security.redact_secrets(sample)
    assert "ghp_1234567890" not in redacted
    assert "AKIAIOSFODNN7EXAMPLE" not in redacted
    assert "hf_abcdefghij" not in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "[REDACTED_GITHUB_TOKEN]" in redacted
    assert "[REDACTED_AWS_KEY]" in redacted
    assert "[REDACTED_JWT]" in redacted

    # Oversized session token rejected immediately
    assert security.verify_session_token("a" * 5000 + ".sig") is None


def test_v22650_anti_spoofing_xff_peeling_and_trusted_proxies():
    # Attacker sends fake leftmost XFF IP; Nginx appends real client IP on the right
    req_spoofed = _make_req("127.0.0.1", {"X-Forwarded-For": "1.2.3.4, 203.0.113.99"})
    assert get_client_ip(req_spoofed) == "203.0.113.99"

    # Multi-hop with internal trusted proxy stripped from the right
    req_multihop = _make_req("127.0.0.1", {"X-Forwarded-For": "9.9.9.9, 198.51.100.44, 10.0.0.2, 127.0.0.1"})
    assert get_client_ip(req_multihop, trusted_proxies={"10.0.0.2"}) == "198.51.100.44"

    # Custom trusted proxy as direct peer
    req_custom_proxy = _make_req("10.0.0.2", {"X-Real-IP": "103.120.5.77"})
    assert get_client_ip(req_custom_proxy, trusted_proxies={"10.0.0.2"}) == "103.120.5.77"
    # Without trusting 10.0.0.2, header is ignored
    assert get_client_ip(req_custom_proxy) == "10.0.0.2"


def test_v22650_rate_limiter_peek_and_login_guard_telemetry():
    now = [2000.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0])
    assert limiter.peek("ip:9", max_requests=2, window_seconds=60) == (True, 2, 0)
    limiter.check_and_record("ip:9", max_requests=2, window_seconds=60)
    assert limiter.peek("ip:9", max_requests=2, window_seconds=60) == (True, 1, 0)
    limiter.check_and_record("ip:9", max_requests=2, window_seconds=60)
    allowed, rem, ra = limiter.peek("ip:9", max_requests=2, window_seconds=60)
    assert allowed is False and rem == 0 and ra > 0
    # Peek must not mutate total_allowed / total_blocked
    assert limiter.stats()["total_allowed"] == 2
    assert limiter.stats()["total_blocked"] == 0

    guard = LoginGuard(max_failures=2, lockout_seconds=60, ip_max_failures=10, clock=lambda: now[0])
    huge_user = "admin_" + ("x" * 5000)
    guard.record_failure("203.0.113.5", huge_user)
    locked, ra_lock = guard.record_failure("203.0.113.5", huge_user)
    assert locked is True and ra_lock == 60
    assert guard.is_locked("203.0.113.5", huge_user)[0] is True

    st = guard.stats()
    assert st["total_failures"] == 2
    assert st["total_lockouts_triggered"] == 1
    assert st["total_successes"] == 0

    details = guard.active_lockouts_detail(limit=5)
    assert len(details) == 1
    assert details[0]["scope"] == "pair"
    assert details[0]["strikes"] == 1
    assert len(details[0]["target"]) <= 150

    guard.record_success("203.0.113.5", huge_user)
    assert guard.stats()["total_successes"] == 1
    assert guard.active_lockout_count() == 0
