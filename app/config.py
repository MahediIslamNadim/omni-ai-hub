"""Environment and runtime configuration with persistent secret generation."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("OMNI_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("OMNI_DB_PATH", str(DATA_DIR / "omni_ai_hub.db")))
SECRET_FILE = DATA_DIR / ".instance_secret"

HOST = os.getenv("OMNI_HOST", "127.0.0.1")
PORT = int(os.getenv("OMNI_PORT", "8080"))
COOKIE_SECURE = os.getenv("OMNI_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
SESSION_TTL_SECONDS = int(os.getenv("OMNI_SESSION_TTL", str(60 * 60 * 24 * 7)))  # 7 days
META_GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v22.0")

# Production security hardening thresholds (overridable via environment variables)
MAX_WEBHOOK_BODY_BYTES = int(os.getenv("OMNI_MAX_WEBHOOK_BODY_BYTES", str(2 * 1024 * 1024)))  # 2 MB
LOGIN_MAX_FAILURES = int(os.getenv("OMNI_LOGIN_MAX_FAILURES", "5"))
LOGIN_WINDOW_SECONDS = int(os.getenv("OMNI_LOGIN_WINDOW_SECONDS", "300"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("OMNI_LOGIN_LOCKOUT_SECONDS", "300"))
WEBHOOK_RATE_LIMIT_PER_MIN = int(os.getenv("OMNI_WEBHOOK_RATE_LIMIT", "180"))


def get_app_secret() -> str:
    """Return APP_SECRET_KEY from env or a persisted 256-bit local key (0600)."""
    env_secret = os.getenv("APP_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret

    if SECRET_FILE.exists():
        stored = SECRET_FILE.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = secrets.token_urlsafe(48)
    SECRET_FILE.write_text(generated, encoding="utf-8")
    try:
        os.chmod(SECRET_FILE, 0o600)
    except OSError:
        pass
    return generated
