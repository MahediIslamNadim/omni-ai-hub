"""Tests for v1.11.0 Production Security Hardening:
- HTTP security headers & API Cache-Control: no-store
- Server-side session revocation (JTI blacklist on logout)
- Session versioning (auto-invalidation on password/role change & Admin Force Sign-Out)
- Login brute-force protection & 429 Retry-After lockout
- Webhook payload size guard (413) & per-IP sliding-window rate limiting (429)
- Admin-only /api/security/status endpoint
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import SESSION_COOKIE_NAME, create_app
from app.rate_limiter import LoginGuard, SlidingWindowRateLimiter


def _make_admin_client(tmp_path: Path) -> tuple[TestClient, object]:
    app = create_app(db_path=tmp_path / "sec_test.db")
    client = TestClient(app)
    res = client.post("/api/auth/setup", json={"username": "admin", "password": "AdminPassword123!"})
    assert res.status_code == 200
    return client, app


def test_security_headers_and_api_no_store(tmp_path: Path) -> None:
    client, _ = _make_admin_client(tmp_path)

    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["X-Content-Type-Options"] == "nosniff"
    assert home.headers["X-Frame-Options"] == "DENY"
    assert home.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "frame-ancestors 'none'" in home.headers["Content-Security-Policy"]
    assert "camera=()" in home.headers["Permissions-Policy"]

    api_res = client.get("/api/auth/status")
    assert api_res.status_code == 200
    assert api_res.headers.get("Cache-Control") == "no-store"


def test_logout_revokes_session_cookie_server_side(tmp_path: Path) -> None:
    client, app = _make_admin_client(tmp_path)
    stolen_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert stolen_cookie

    assert client.get("/api/stats").status_code == 200

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200

    # Replay the captured pre-logout cookie on a fresh client — must be rejected server-side
    replay_client = TestClient(app)
    replay_client.cookies.set(SESSION_COOKIE_NAME, stolen_cookie)
    replay = replay_client.get("/api/stats")
    assert replay.status_code == 401


def test_force_revoke_sessions_and_password_change_invalidation(tmp_path: Path) -> None:
    admin_client, app = _make_admin_client(tmp_path)

    # Create an agent account
    created = admin_client.post(
        "/api/users",
        json={
            "username": "agent_sara",
            "password": "AgentPassword123!",
            "role": "agent",
            "display_name": "Sara",
        },
    )
    assert created.status_code == 201
    agent_id = created.json()["id"]

    # Agent logs in on a separate client
    agent_client = TestClient(app)
    login = agent_client.post(
        "/api/auth/login",
        json={"username": "agent_sara", "password": "AgentPassword123!"},
    )
    assert login.status_code == 200
    assert agent_client.get("/api/stats").status_code == 200

    # Agent cannot access /api/security/status or revoke sessions
    assert agent_client.get("/api/security/status").status_code == 403
    assert agent_client.post(f"/api/users/{agent_id}/revoke-sessions").status_code == 403

    # Admin revokes all active sessions for the agent
    rev = admin_client.post(f"/api/users/{agent_id}/revoke-sessions")
    assert rev.status_code == 200
    assert rev.json()["session_version"] == 2

    # Agent's existing cookie is immediately rejected
    assert agent_client.get("/api/stats").status_code == 401

    # Agent logs in again -> works with new session_version
    relogin = agent_client.post(
        "/api/auth/login",
        json={"username": "agent_sara", "password": "AgentPassword123!"},
    )
    assert relogin.status_code == 200
    assert agent_client.get("/api/stats").status_code == 200

    # Admin resets agent's password -> automatically invalidates agent's cookie
    pw_reset = admin_client.patch(
        f"/api/users/{agent_id}",
        json={"password": "NewStrongPassword99!"},
    )
    assert pw_reset.status_code == 200
    assert agent_client.get("/api/stats").status_code == 401


def test_login_brute_force_lockout_and_recovery(tmp_path: Path) -> None:
    now = [1000.0]
    client, app = _make_admin_client(tmp_path)
    app.state.login_guard = LoginGuard(
        max_failures=3,
        window_seconds=60,
        lockout_seconds=120,
        clock=lambda: now[0],
    )

    anon = TestClient(app)
    for _ in range(2):
        r = anon.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword1!"})
        assert r.status_code == 401

    # 3rd failure triggers lockout (429 + Retry-After)
    locked_res = anon.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword1!"})
    assert locked_res.status_code == 429
    assert int(locked_res.headers["Retry-After"]) > 0

    # Even the correct password is blocked while locked out
    blocked_valid = anon.post("/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"})
    assert blocked_valid.status_code == 429

    # Advance clock past lockout_seconds -> login succeeds again
    now[0] += 125.0
    ok = anon.post("/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"})
    assert ok.status_code == 200


def test_webhook_payload_size_limit_and_rate_limit(tmp_path: Path, monkeypatch) -> None:
    client, app = _make_admin_client(tmp_path)

    # Test oversized payload rejection (413)
    monkeypatch.setattr("app.main.MAX_WEBHOOK_BODY_BYTES", 64)
    huge_payload = {"object": "whatsapp_business_account", "padding": "x" * 200}
    res_413 = client.post("/webhook", json=huge_payload)
    assert res_413.status_code == 413

    # Test per-IP rate limiting (429 + Retry-After)
    monkeypatch.setattr("app.main.MAX_WEBHOOK_BODY_BYTES", 1024 * 1024)
    monkeypatch.setattr("app.main.WEBHOOK_RATE_LIMIT_PER_MIN", 2)
    app.state.webhook_limiter = SlidingWindowRateLimiter()

    assert client.post("/webhook", json={"object": "page", "entry": []}).status_code == 200
    assert client.post("/webhook", json={"object": "page", "entry": []}).status_code == 200
    res_429 = client.post("/webhook", json={"object": "page", "entry": []})
    assert res_429.status_code == 429
    assert int(res_429.headers["Retry-After"]) >= 1

    # Verify Admin Security Status reports recorded security events
    sec = client.get("/api/security/status")
    assert sec.status_code == 200
    body = sec.json()
    event_types = {e["event_type"] for e in body["recent_security_events"]}
    assert "payload_too_large" in event_types
    assert "rate_limited" in event_types
