#!/usr/bin/env bash
# Sets up the ARGUS recorder on a fresh Ubuntu server as a systemd service.
# Public market data only: no API key is used and no order is ever sent.
# Run as the normal login user (not root):  bash recorder-setup.sh
set -euo pipefail

REPO_URL="https://github.com/muramasaDev/argus.git"
BRANCH="${ARGUS_BRANCH:-feat/research-foundation}"
DIR="$HOME/argus"
MARKETS="${ARGUS_MARKETS:-KRW-BTC KRW-ETH KRW-ICNT KRW-HOME KRW-TRUST KRW-ZRX KRW-POD}"

sudo apt-get update -y
sudo apt-get install -y git curl chrony
sudo systemctl enable --now chrony   # the recorder stamps arrival times: keep the clock right

if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$HOME/.local/bin/uv"

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch origin "$BRANCH" && git -C "$DIR" checkout "$BRANCH" && git -C "$DIR" pull --ff-only
else
  git clone --branch "$BRANCH" "$REPO_URL" "$DIR"
fi
cd "$DIR"
"$UV" sync

sudo tee /etc/systemd/system/argus-recorder.service >/dev/null <<UNIT
[Unit]
Description=ARGUS Upbit recorder (public data, no orders)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
ExecStart=$UV run argus stream --market $MARKETS
Restart=always
RestartSec=10
MemoryMax=600M

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now argus-recorder
sleep 5
systemctl --no-pager --lines=5 status argus-recorder || true
echo "Data: $DIR/data/raw/upbit/stream   Logs: journalctl -u argus-recorder -f"
