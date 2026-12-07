#!/usr/bin/env bash
set -u

echo "== Worker service =="
systemctl --no-pager --full status fogflow-worker.service || true
echo
echo "== Recent worker logs =="
journalctl --no-pager -u fogflow-worker.service -n 100 || true
echo
echo "== HTTPS API health =="
if [[ -r /etc/fogflow/worker.env ]]; then
    API_URL="$(sed -n 's/^FOGFLOW_API_URL=//p' /etc/fogflow/worker.env | head -n 1)"
    if [[ -n "$API_URL" ]]; then
        curl --fail --silent --show-error --max-time 10 "$API_URL/api/health" || true
        echo
    else
        echo "FOGFLOW_API_URL is missing from /etc/fogflow/worker.env."
    fi
else
    echo "/etc/fogflow/worker.env is missing or unreadable."
fi
echo
echo "== Worker state and configuration permissions =="
stat -c '%A %U:%G %n' /etc/fogflow/worker.env /var/lib/fogflow-worker 2>/dev/null || true
