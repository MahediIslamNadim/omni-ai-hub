#!/usr/bin/env bash
# OmniAI Hub — Safe Ubuntu VPS Update & Auto-Rollback Script (v2.26.14)
# Usage: bash scripts/vps_update.sh [branch]
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BRANCH="${1:-main}"
SERVICE_NAME="${OMNI_SERVICE_NAME:-omni-ai-hub}"
VENV_PY="${APP_DIR}/venv/bin/python"
VENV_PIP="${APP_DIR}/venv/bin/pip"

cd "$APP_DIR"

# Auto-detect OMNI_PORT from .env (default 8080 to match app/config.py & omni-ai-hub.service)
DETECTED_PORT="${OMNI_PORT:-}"
if [[ -z "$DETECTED_PORT" ]] && [[ -f ".env" ]]; then
  DETECTED_PORT="$(grep -E '^[[:space:]]*OMNI_PORT=' .env | tail -n 1 | cut -d '=' -f 2- | tr -d '[:space:]"'\''' || true)"
fi
DETECTED_PORT="${DETECTED_PORT:-8080}"
HEALTH_URL="${OMNI_HEALTH_URL:-http://127.0.0.1:${DETECTED_PORT}/health}"

if ! command -v git >/dev/null 2>&1; then
  echo "[ERROR] git is not installed."
  exit 1
fi

PREV_SHA="$(git rev-parse HEAD)"
echo "[OmniAI Update] Current commit: ${PREV_SHA:0:8} (branch: ${BRANCH}, health: ${HEALTH_URL})"

# Pre-update verified SQLite backup snapshot (best-effort)
if [[ -x "$VENV_PY" ]] && [[ -f "scripts/vps_backup.py" ]]; then
  echo "[OmniAI Update] Creating pre-update SQLite backup snapshot..."
  "$VENV_PY" scripts/vps_backup.py >/dev/null 2>&1 || true
fi

# Stash any local edits safely so pull never aborts mid-deploy
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "[OmniAI Update] Stashing local tracked changes..."
  git stash push -m "auto-stash before vps_update $(date -u +%Y%m%dT%H%M%SZ)"
fi

echo "[OmniAI Update] Pulling latest ${BRANCH} from origin..."
git fetch origin "$BRANCH"
git pull --ff-only origin "$BRANCH"

NEW_SHA="$(git rev-parse HEAD)"
if [[ "$PREV_SHA" == "$NEW_SHA" ]]; then
  echo "[OmniAI Update] Already up to date at ${NEW_SHA:0:8}."
else
  echo "[OmniAI Update] Updated ${PREV_SHA:0:8} -> ${NEW_SHA:0:8}"
fi

# Install/sync Python dependencies if requirements.txt changed
if [[ -x "$VENV_PIP" ]] && [[ -f "requirements.txt" ]]; then
  if [[ "$PREV_SHA" != "$NEW_SHA" ]] && git diff --name-only "$PREV_SHA" "$NEW_SHA" | grep -q "^requirements.txt$"; then
    echo "[OmniAI Update] Syncing Python dependencies..."
    "$VENV_PIP" install -q -r requirements.txt
  fi
fi

# Restart systemd service
echo "[OmniAI Update] Restarting ${SERVICE_NAME}..."
sudo systemctl restart "$SERVICE_NAME"

# Wait up to 15 seconds for /health to respond 200 OK
HEALTH_OK=0
for i in $(seq 1 15); do
  if curl -fsS --max-time 2 "$HEALTH_URL" >/dev/null 2>&1; then
    HEALTH_OK=1
    break
  fi
  sleep 1
done

if [[ "$HEALTH_OK" -ne 1 ]]; then
  echo "[ERROR] Health check failed at ${HEALTH_URL}! Rolling back to ${PREV_SHA:0:8}..."
  git reset --hard "$PREV_SHA"
  sudo systemctl restart "$SERVICE_NAME"
  echo "[OmniAI Update] Rollback complete. Inspect logs: sudo journalctl -u ${SERVICE_NAME} -n 40"
  exit 1
fi

echo "[OK] ${SERVICE_NAME} is healthy at ${HEALTH_URL} (${NEW_SHA:0:8})."

if [[ -x "$VENV_PY" ]] && [[ -f "scripts/vps_doctor.py" ]]; then
  "$VENV_PY" scripts/vps_doctor.py || true
fi
