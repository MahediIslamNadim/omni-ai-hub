"""Cryptographic helpers: password hashing, signed sessions, secret encryption, Meta HMAC, and secret redaction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from app.config import SESSION_TTL_SECONDS, get_app_secret

SECRET_MASK = "••••••••"

_MAX_SESSION_TOKEN_LEN = 4096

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
    # OpenAI / Anthropic / Groq / DeepSeek / xAI keys (sk-..., gsk_..., xai-...)
    (re.compile(r"\b(?:sk|gsk|xai)-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    # GitHub personal access tokens (classic & fine-grained)
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), "[REDACTED_GITHUB_TOKEN]"),
    # AWS Access Key IDs (AKIA... / ASIA...)
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    # HuggingFace access tokens (hf_...)
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), "[REDACTED_API_KEY]"),
    # Google / Gemini API keys (AIza...)
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    # Telegram Bot Tokens (123456789:AA...)
    (re.compile(r"(?:\b|(?<=bot))\d{6,12}:[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_TG_TOKEN]"),
    # JWTs (three base64url segments starting with eyJ)
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "[REDACTED_JWT]"),
    # Fernet ciphertexts (gAAAAA...)
    (re.compile(r"\bgAAAAA[A-Za-z0-9_\-=]{40,}\b"), "[REDACTED_CIPHERTEXT]"),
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
    """Redact API keys, Meta tokens, Telegram tokens, GitHub/AWS/JWT tokens, and Bearer headers."""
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
    """Validate an HMAC-SHA256 signed session token, size bounds, structure, and expiration."""
    if not token or len(token) > _MAX_SESSION_TOKEN_LEN or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(get_app_secret().encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("utf-8")).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if "uid" not in payload or not isinstance(payload.get("usr"), str) or not payload["usr"]:
            return None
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


_BLOCKED_METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata.azure.com",
    "instance-data",
    "instance-data.ec2.internal",
}

_BLOCKED_METADATA_IPS = {
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
}

_LOOPBACK_HOSTS = {"localhost", "localhost.localdomain", "127.0.0.1", "::1"}
_BLOCKED_INTERNAL_SUFFIXES = (".internal", ".localdomain", ".arpa")

_THIS_NETWORK_V4 = ipaddress.IPv4Network("0.0.0.0/8")
_CGNAT_V4 = ipaddress.IPv4Network("100.64.0.0/10")

_NUMERIC_IPV4_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)$", re.IGNORECASE)


def _parse_obfuscated_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """Parse POSIX inet_aton-style decimal, hex, octal, or shortened IPv4 literals.

    Prevents SSRF bypasses such as http://2852039166/, http://0xa9fea9fe/,
    http://0251.0376.0251.0376/, http://169.254.43518/, or http://127.1/.
    """
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for part in parts:
        if not part or not _NUMERIC_IPV4_PART_RE.match(part):
            return None
        try:
            if part.lower().startswith("0x"):
                val = int(part, 16)
            elif len(part) > 1 and part.startswith("0"):
                val = int(part, 8)
            else:
                val = int(part, 10)
        except ValueError:
            return None
        if val < 0:
            return None
        nums.append(val)

    count = len(nums)
    if count == 1:
        ip_int = nums[0]
        if ip_int > 0xFFFFFFFF:
            return None
    elif count == 2:
        if nums[0] > 0xFF or nums[1] > 0xFFFFFF:
            return None
        ip_int = (nums[0] << 24) | nums[1]
    elif count == 3:
        if nums[0] > 0xFF or nums[1] > 0xFF or nums[2] > 0xFFFF:
            return None
        ip_int = (nums[0] << 24) | (nums[1] << 16) | nums[2]
    else:
        if any(n > 0xFF for n in nums):
            return None
        ip_int = (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]

    return ipaddress.IPv4Address(ip_int)


def _parse_ip_loose(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard IPv4/IPv6 or obfuscated inet_aton-style IPv4 literals."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return _parse_obfuscated_ipv4(host)


class SSRFGuardMetrics:
    """Thread-safe runtime telemetry for outbound URL SSRF validation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._checked = 0
        self._blocked = 0
        self._reasons: dict[str, int] = {}

    def record(self, allowed: bool, reason: str = "") -> None:
        with self._lock:
            self._checked += 1
            if not allowed:
                self._blocked += 1
                key = reason or "blocked"
                self._reasons[key] = self._reasons.get(key, 0) + 1

    def reset(self) -> None:
        with self._lock:
            self._checked = 0
            self._blocked = 0
            self._reasons.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "checked_count": self._checked,
                "blocked_count": self._blocked,
                "reasons": dict(self._reasons),
            }


ssrf_metrics = SSRFGuardMetrics()


def validate_outbound_url(
    url: str,
    *,
    allow_loopback: bool = True,
    allow_private_lan: bool = False,
) -> tuple[bool, str]:
    """Validate an outbound HTTP(S) URL against SSRF, obfuscated-IP, CRLF, and cloud-metadata attacks."""
    raw = (url or "").strip()
    if not raw:
        ssrf_metrics.record(False, "empty_url")
        return False, "URL is empty."

    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw):
        ssrf_metrics.record(False, "invalid_control_chars")
        return False, "URL contains forbidden control or whitespace characters."

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        ssrf_metrics.record(False, "invalid_scheme")
        return False, f"Unsupported URL scheme '{scheme or 'none'}' (only http/https allowed)."

    if parsed.username or parsed.password:
        ssrf_metrics.record(False, "embedded_credentials")
        return False, "Embedded credentials in URL are not allowed."

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        ssrf_metrics.record(False, "missing_host")
        return False, "URL is missing a valid hostname."

    if host in _LOOPBACK_HOSTS or host.endswith(".localhost"):
        if allow_loopback:
            ssrf_metrics.record(True)
            return True, "ok"
        ssrf_metrics.record(False, "loopback_blocked")
        return False, f"Loopback host '{host}' is blocked."

    if host.endswith(".local") and not allow_loopback:
        ssrf_metrics.record(False, "mdns_local_host")
        return False, f"Local mDNS host '{host}' is blocked."

    if host in _BLOCKED_METADATA_HOSTS or host.endswith(_BLOCKED_INTERNAL_SUFFIXES):
        ssrf_metrics.record(False, "cloud_metadata_host")
        return False, f"Cloud metadata/internal host '{host}' is blocked."

    ip_obj = _parse_ip_loose(host)
    if ip_obj is None:
        ssrf_metrics.record(True)
        return True, "ok"

    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:169.254.169.254 or ::ffff:a9fe:a9fe)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    if str(ip_obj) in _BLOCKED_METADATA_IPS:
        ssrf_metrics.record(False, "cloud_metadata_ip")
        return False, f"Cloud metadata IP '{ip_obj}' is blocked."

    if ip_obj.is_loopback:
        if allow_loopback:
            ssrf_metrics.record(True)
            return True, "ok"
        ssrf_metrics.record(False, "loopback_blocked")
        return False, f"Loopback IP '{ip_obj}' is blocked."

    if (
        ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or ip_obj.is_reserved
        or (isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _THIS_NETWORK_V4)
    ):
        ssrf_metrics.record(False, "restricted_ip_range")
        return False, f"Restricted/link-local IP '{ip_obj}' is blocked."

    is_cgnat = isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_V4
    if (ip_obj.is_private or is_cgnat) and not allow_private_lan:
        ssrf_metrics.record(False, "private_lan_blocked")
        return False, f"Private LAN IP '{ip_obj}' is blocked."

    ssrf_metrics.record(True)
    return True, "ok"


# Auto-activate global secret-redacting logging filter on startup (v2.26.9)
from app.log_shield import install_global_log_shield as _install_global_log_shield
_install_global_log_shield()
