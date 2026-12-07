#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this script with sudo/root." >&2
    exit 1
fi

command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "Python 3.10 or newer is required." >&2
    exit 1
}
python3 -m venv --help >/dev/null 2>&1 || {
    echo "Install the Python venv package for this distribution first." >&2
    exit 1
}

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
WORKER_DIR=/opt/fogflow/worker
STATE_DIR=/var/lib/fogflow-worker
CONFIG_DIR=/etc/fogflow

if ! id fogflow-worker >/dev/null 2>&1; then
    useradd --system --home-dir "$STATE_DIR" --create-home \
        --shell /usr/sbin/nologin fogflow-worker
fi
install -d -o root -g root -m 0755 /opt/fogflow "$WORKER_DIR"
install -d -o fogflow-worker -g fogflow-worker -m 0700 "$STATE_DIR"
install -d -o root -g root -m 0750 "$CONFIG_DIR"
install -m 0644 "$REPO_ROOT/backend/worker_agent.py" "$WORKER_DIR/worker_agent.py"
install -m 0644 "$REPO_ROOT/backend/task_handlers.py" "$WORKER_DIR/task_handlers.py"

if [[ ! -x "$WORKER_DIR/.venv/bin/python" ]]; then
    python3 -m venv "$WORKER_DIR/.venv"
fi
"$WORKER_DIR/.venv/bin/python" -m pip install --upgrade pip
"$WORKER_DIR/.venv/bin/python" -m pip install 'psutil>=6.0,<8.0'

ENV_FILE="$CONFIG_DIR/worker.env"
if [[ ! -f "$ENV_FILE" ]]; then
    read -r -p "FogFlow HTTPS API base URL: " API_URL
    read -r -p "Registered Real-World node ID: " NODE_ID
    read -r -p "Unique worker ID: " WORKER_ID
    read -r -s -p "One-time worker registration secret: " REGISTRATION_TOKEN
    printf '\n'
    if [[ "$API_URL" != https://* ]]; then
        echo "Remote workers require an https:// API URL." >&2
        exit 1
    fi
    umask 077
    cat > "$ENV_FILE" <<EOF
FOGFLOW_API_URL=$API_URL
FOGFLOW_NODE_ID=$NODE_ID
FOGFLOW_WORKER_ID=$WORKER_ID
FOGFLOW_WORKER_REGISTRATION_TOKEN=$REGISTRATION_TOKEN
FOGFLOW_WORKER_HEARTBEAT_INTERVAL=15
FOGFLOW_WORKER_POLL_INTERVAL=3
FOGFLOW_WORKER_REQUEST_TIMEOUT=15
FOGFLOW_WORKER_TOKEN_FILE=$STATE_DIR/worker-token
FOGFLOW_WORKER_LEDGER_FILE=$STATE_DIR/worker-ledger.sqlite3
EOF
    unset REGISTRATION_TOKEN
fi
chown root:fogflow-worker "$ENV_FILE"
chmod 0640 "$ENV_FILE"

install -m 0644 "$SCRIPT_DIR/fogflow-worker.service" \
    /etc/systemd/system/fogflow-worker.service
systemctl daemon-reload
systemctl enable --now fogflow-worker.service
echo "Worker installed. Inspect with: systemctl status fogflow-worker.service"
echo "Logs: journalctl -u fogflow-worker.service -f"
