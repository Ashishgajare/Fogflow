#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this script with sudo/root." >&2
    exit 1
fi
if ! command -v apt-get >/dev/null 2>&1; then
    echo "This helper supports Debian/Ubuntu apt systems only; install the distribution's Node Exporter package manually." >&2
    exit 1
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y prometheus-node-exporter
systemctl enable --now prometheus-node-exporter.service
if ! curl --fail --silent http://127.0.0.1:9100/metrics >/dev/null; then
    echo "Node Exporter did not return metrics on 127.0.0.1:9100." >&2
    systemctl --no-pager --full status prometheus-node-exporter.service || true
    exit 1
fi
echo "Node Exporter is responding locally on port 9100."
echo "Restrict port 9100 to the central Prometheus host using your firewall."
