#!/usr/bin/env bash
set -euo pipefail

# OmniAI Hub — Ubuntu VPS Production Installer (No Docker: venv + systemd + Nginx)
# Usage: sudo bash deploy/install_ubuntu.sh ai.yourdomain.com

DOMAIN="${1:-}"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$USER}"

if [[ -z "$DOMAIN" ]]; then
  echo "Usage: sudo bash deploy/install_ubuntu.sh <your-subdomain.com>"
  exit 1
fi

echo "==> Installing system dependencies (python3-venv, nginx, certbot)..."
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx

echo "==> Setting up Python virtual environment in $APP_DIR/venv..."
sudo -u "$RUN_USER" python3 -m venv "$APP_DIR/venv"
sudo -u "$RUN_USER" "$APP_DIR/venv/bin/pip" install --upgrade pip
sudo -u "$RUN_USER" "$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [[ ! -f "$APP_DIR/.env" ]]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  chown "$RUN_USER:$RUN_USER" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
fi

echo "==> Installing systemd service, daily SQLite backup timer, and 10-min automation timer..."
sed -e "s|__USER__|$RUN_USER|g" -e "s|__APP_DIR__|$APP_DIR|g" \
  "$APP_DIR/deploy/omni-ai-hub.service" > /etc/systemd/system/omni-ai-hub.service

sed -e "s|__USER__|$RUN_USER|g" -e "s|__APP_DIR__|$APP_DIR|g" \
  "$APP_DIR/deploy/omni-ai-hub-backup.service" > /etc/systemd/system/omni-ai-hub-backup.service

cp "$APP_DIR/deploy/omni-ai-hub-backup.timer" /etc/systemd/system/omni-ai-hub-backup.timer

sed -e "s|__USER__|$RUN_USER|g" -e "s|__APP_DIR__|$APP_DIR|g" \
  "$APP_DIR/deploy/omni-ai-hub-followup.service" > /etc/systemd/system/omni-ai-hub-followup.service

cp "$APP_DIR/deploy/omni-ai-hub-followup.timer" /etc/systemd/system/omni-ai-hub-followup.timer

systemctl daemon-reload
systemctl enable --now omni-ai-hub.service
systemctl enable --now omni-ai-hub-backup.timer
systemctl enable --now omni-ai-hub-followup.timer

echo "==> Configuring Nginx for $DOMAIN..."
sed -e "s|__DOMAIN__|$DOMAIN|g" \
  "$APP_DIR/deploy/nginx.conf.template" > "/etc/nginx/sites-available/omni-ai-hub"
ln -sf /etc/nginx/sites-available/omni-ai-hub /etc/nginx/sites-enabled/omni-ai-hub
nginx -t
systemctl reload nginx

echo ""
echo "============================================================"
echo "OmniAI Hub is running on http://$DOMAIN"
echo "Daily SQLite backups enabled (03:00 via omni-ai-hub-backup.timer)"
echo "Autonomous follow-ups & daily digest enabled (every 10m via omni-ai-hub-followup.timer)"
echo "Next step — enable HTTPS (required by Meta Webhooks):"
echo "  sudo certbot --nginx -d $DOMAIN"
echo "Then open https://$DOMAIN in your browser to create your admin account."
echo "============================================================"
