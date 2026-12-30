#!/usr/bin/env bash
# One-command easy setup for OmniAI Hub WhatsApp QR Bridge (works on Instabox & Ubuntu VPS)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BRIDGE_DIR="$REPO_DIR/wa_qr_bridge"

echo "==> [1/4] Applying OmniAI Hub QR Bridge patch..."
cd "$REPO_DIR"
python3 scripts/apply_wa_qr_bridge_patch.py

echo "==> [2/4] Ensuring Node.js & WhatsApp bridge dependencies..."
if ! command -v node >/dev/null 2>&1; then
  curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
  sudo apt-get install -y nodejs
fi
cd "$BRIDGE_DIR"
if [ ! -d node_modules ]; then
  npm install --omit=dev
fi

echo "==> [3/4] Starting WhatsApp QR Bridge on 127.0.0.1:3010..."
pkill -f "wa_qr_bridge/server.js" 2>/dev/null || pkill -f "node server.js" 2>/dev/null || true
sleep 1

if command -v systemctl >/dev/null 2>&1 && systemctl is-system-running >/dev/null 2>&1 && [ "$REPO_DIR" = "/opt/omni-ai-hub" ]; then
  sudo cp "$BRIDGE_DIR/omni-wa-qr-bridge.service" /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now omni-wa-qr-bridge
  sudo systemctl restart omni-ai-hub || true
else
  nohup node "$BRIDGE_DIR/server.js" > "$BRIDGE_DIR/wa_bridge.log" 2>&1 &
fi

echo "==> [4/4] Verifying live QR Bridge status..."
sleep 3
curl -s http://127.0.0.1:3010/status | head -c 200
echo ""
echo "Done! Open OmniAI Hub -> Meta Channels (or /whatsapp-qr) and scan the QR code."
