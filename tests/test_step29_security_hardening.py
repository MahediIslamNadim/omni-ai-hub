"""Step 29 tests: Security hardening (secret redaction, Fernet rotation, password strength, Meta HMAC)."""

import hashlib
import hmac

import pytest
from cryptography.fernet import InvalidToken

from app.security import (
    _fernet_for_secret,
    redact_secrets,
    rotate_encrypted_secret,
    secret_fingerprint,
    validate_password_strength,
    verify_meta_signature,
)


def test_redact_secrets_masks_meta_llm_telegram_and_bearer_tokens():
    raw = (
        "Failed request with Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc "
        "token=EAAGm0PX4ZCpsBA1234567890abcdef "
        "openai=sk-proj1234567890abcdef123456 "
        "groq=gsk_1234567890abcdef1234567890 "
        "gemini=AIzaSyDummyKey1234567890abcdef12345 "
        "tg=123456789:AAHxyz1234567890abcdef123456 "
        "url=https://graph.facebook.com/v21.0/me?access_token=SUPERSECRET999&fields=id"
    )
    redacted = redact_secrets(raw)
    for sensitive in (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc",
        "EAAGm0PX4ZCpsBA1234567890abcdef",
        "sk-proj1234567890abcdef123456",
        "gsk_1234567890abcdef1234567890",
        "AIzaSyDummyKey1234567890abcdef12345",
        "123456789:AAHxyz1234567890abcdef123456",
        "SUPERSECRET999",
    ):
        assert sensitive not in redacted
    assert "[REDACTED_META_TOKEN]" in redacted
    assert "[REDACTED_API_KEY]" in redacted
    assert "[REDACTED_GOOGLE_KEY]" in redacted
    assert "[REDACTED_TG_TOKEN]" in redacted
    assert "fields=id" in redacted


def test_rotate_encrypted_secret_and_fingerprint():
    old_sec = "old-vps-secret-2025"
    new_sec = "new-vps-secret-2026"
    original_token = "EAAG_LIVE_PAGE_TOKEN_XYZ"
    ct_old = _fernet_for_secret(old_sec).encrypt(original_token.encode("utf-8")).decode("utf-8")

    ct_new = rotate_encrypted_secret(ct_old, old_app_secret=old_sec, new_app_secret=new_sec)
    assert ct_new != ct_old
    assert _fernet_for_secret(new_sec).decrypt(ct_new.encode("utf-8")).decode("utf-8") == original_token

    with pytest.raises(InvalidToken):
        rotate_encrypted_secret(ct_old, old_app_secret="wrong-secret", new_app_secret=new_sec)

    fp = secret_fingerprint(original_token)
    assert len(fp) == 8
    assert fp == secret_fingerprint(f"  {original_token}  ")
    assert original_token not in fp


def test_validate_password_strength_blocks_weak_and_accepts_strong():
    ok, _ = validate_password_strength("short1")
    assert not ok

    ok, _ = validate_password_strength("password123")
    assert not ok

    ok, _ = validate_password_strength("onlylettersonly")
    assert not ok

    ok, msg = validate_password_strength("KatkhalClinic2026!")
    assert ok is True
    assert msg == "ok"


def test_verify_meta_signature_handles_case_whitespace_and_strict_mode():
    body = b'{"object":"page","entry":[]}'
    secret = "my_meta_app_secret"
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

    assert verify_meta_signature(body, f"sha256={digest}", secret) is True
    assert verify_meta_signature(body, f"  SHA256={digest.upper()}  ", f" {secret} ") is True

    assert verify_meta_signature(body + b"x", f"sha256={digest}", secret) is False
    assert verify_meta_signature(body, "sha256=short", secret) is False

    assert verify_meta_signature(body, None, "") is True
    assert verify_meta_signature(body, None, "", require_secret=True) is False
