"""Cryptographic helpers: password hashing, signed sessions, secret encryption, Meta HMAC, and secret redaction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import SESSION_TTL_SECONDS, get_app_secret

SECRET_MASK = "••••••••"

_COMMON_WEAK_PASSWORDS = {
    "12345678",
    "123456789",
    "1234567890",
    "password",
    "password1",
    "password123",
    "admin123",
    "admin1234",
    "qwerty123",
    "letmein123",
    "welcome123",
    "iloveyou",
}

_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: Bearer <token>
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._\-~+/=]{12,}"), r"\1[REDACTED]"),
    # Meta Graph / WhatsApp / Page Access Tokens (EAA...)
    (re.compile(r"\bEAA[A-Za-z0-9]{16,}\b"), "[REDACTED_META_TOKEN]"),
    # OpenAI / Anthropic / Groq / DeepSeek keys (sk-..., gsk_..., xai-...)
    (re.compile(r"\b(?:sk|gsk|xai)-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    # Google / Gemini API keys (AIza...)
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    # Telegram Bot Tokens (123456789:AA...)
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_TG_TOKEN]"),
    # Query-string access_token=... or api_key=...
    (re.compile(r"(?i)([?&](?:access_token|api_key|client_secret|token)=)[^&\s]+"), r"\1[REDACTED]"),
)


def _fernet_for_secret(secret: str) -> Fernet:
    raw_key = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(raw_key))


def _fernet() -> Fernet:
    return _fernet_for_secret(get_app_secret())


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a sensitive token for storage in SQLite."""
    if not plaintext:
        return ""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a stored token; returns empty string if invalid or blank."""
    if not ciphertext:
        return ""
    try:
        return _fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def rotate_encrypted_secret(ciphertext: str, *, old_app_secret: str, new_app_secret: str) -> str:
    """Re-encrypt a stored Fernet secret from old_app_secret to new_app_secret without data loss."""
    if not ciphertext:
        return ""
    if not old_app_secret or not new_app_secret:
        raise ValueError("Both old_app_secret and new_app_secret are required for key rotation.")
    plaintext = _fernet_for_secret(old_app_secret).decrypt(ciphertext.encode("utf-8"))
    return _fernet_for_secret(new_app_secret).encrypt(plaintext).decode("utf-8")


def secret_fingerprint(value: str) -> str:
    """Return a non-reversible 8-hex-char fingerprint for safe audit logging (never exposes secret)."""
    clean = (value or "").strip()
    if not clean:
        return ""
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()[:8]


def redact_secrets(text: str) -> str:
    """Redact API keys, Meta tokens, Telegram tokens, and Bearer headers from logs or error text."""
    if not text:
        return ""
    out = str(text)
    for pattern, replacement in _SECRET_REDACTION_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Validate password length, diversity, and block common weak passwords."""
    pw = password or ""
    if len(pw) < 8:
        return False, "Password must be at least 8 characters long."
    if len(pw) > 128:
        return False, "Password must not exceed 128 characters."
    if pw.strip().lower() in _COMMON_WEAK_PASSWORDS:
        return False, "This password is too common. Please choose a stronger password."
    has_letter = any(ch.isalpha() for ch in pw)
    has_digit = any(ch.isdigit() for ch in pw)
    if not (has_letter and has_digit):
        return False, "Password must contain at least one letter and one number."
    return True, "ok"


def hash_password(password: str) -> str:
    """Hash a password using stdlib scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(derived).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a scrypt password hash."""
    try:
        scheme, salt_b64, hash_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**14,
            r=8,
            p=1,
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def create_session_token(
    user_id: int,
    username: str,
    role: str = "admin",
    session_version: int = 1,
) -> str:
    """Create an HMAC-SHA256 signed session token including RBAC role and session version."""
    payload = {
        "uid": user_id,
        "usr": username,
        "role": role,
        "ver": int(session_version),
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
        "jti": secrets.token_hex(12),
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode()
    sig = hmac.new(get_app_secret().encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_session_token(token: str) -> dict[str, Any] | None:
    """Validate an HMAC-SHA256 signed session token and check expiration."""
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(get_app_secret().encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("utf-8")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def verify_meta_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
    *,
    require_secret: bool = False,
) -> bool:
    """Validate Meta X-Hub-Signature-256 header against raw request body in constant time."""
    clean_secret = (app_secret or "").strip()
    if not clean_secret:
        return not require_secret
    if not signature_header:
        return False
    header = signature_header.strip()
    if "=" not in header:
        return False
    algo, provided = header.split("=", 1)
    if algo.strip().lower() != "sha256":
        return False
    provided_hex = provided.strip().lower()
    if len(provided_hex) != 64:
        return False
    computed = hmac.new(clean_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed, provided_hex)
