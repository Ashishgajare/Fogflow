# FogFlow

FogFlow is a Semester V project on intelligent load balancing in fog-cloud computing. It contains a separate React/TypeScript frontend and Flask backend, with a React implementation of the exported Stitch dashboard design.

The dashboard is connected to a fog/cloud simulation. Its metrics, node utilization, and task allocations are derived from generated or submitted tasks and configured node capacities, not placeholder values. Live runs also model independently seeded transient node outages; these are simulation assumptions, not calibrated Mumbai infrastructure reliability data. The Smart City Digital Twin uses the MapCN MapLibre map centered on Mumbai, with fictional demonstration locations for nine IoT sensors and one to 75 configurable fog nodes plus a cloud server. Starting the simulation automatically generates workload tasks; the dashboard also supports manual task creation and sensor-specific submissions. Light, normal, heavy, and extreme workloads generate 60, 240, 600, and 1,200 tasks per simulated minute respectively; the Manual workload accepts a custom rate from 1 to 10,000 tasks per minute. Sensor heat intensity comes from real current-run task counts returned by the backend, and allocation routes use the actual scheduler destination.

## Requirements

- Node.js and npm
- Python 3.10 or newer

## Install

Run these commands in Windows PowerShell from the FogFlow project root:

```powershell
py -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
npm --prefix frontend install
Copy-Item frontend\.env.example frontend\.env.local
```

`VITE_API_BASE_URL` in `frontend\.env.local` is a development-only override. By default, Vite proxies `/api` to `http://127.0.0.1:5000`; set `VITE_DEV_API_PROXY` if Flask is listening elsewhere. Production builds always use the same-origin `/api` path and ignore the development override.

## Start the application

Open two PowerShell terminals in the project root.

In the first terminal, start Flask:

```powershell
backend\.venv\Scripts\python.exe backend\app.py
```

In the second terminal, start Vite:

```powershell
npm --prefix frontend run dev
```

Open the local URL printed by Vite (usually `http://localhost:5173`). The dashboard displays **Connected** when `GET /api/health` responds successfully, otherwise it displays **Disconnected**. Dashboard telemetry remains empty until real backend data is available.

The Flask development server allows CORS requests from `http://localhost:5173` and `http://127.0.0.1:5173`.

## Phase 9: native hybrid deployment (no Docker)

The supported deployment shape is a Linux central server and remote Windows/Linux fog nodes:

```text
Browser --HTTPS--> Nginx (React static build + /api reverse proxy)
                         |
                         +--> Gunicorn (one Flask worker, loopback only)
                                  |--> SQLite on local persistent storage
                                  |--> existing Prometheus/OpenAQ/MQTT services
                                  +<-- HTTPS-authenticated worker APIs

Remote fog nodes --HTTPS + per-worker bearer token--> Nginx / FogFlow API
Prometheus --private-network scrape--> Node Exporter (Linux :9100)
```

The central systemd service uses Gunicorn, not Flask's development server. It deliberately runs one WSGI worker: scheduler/benchmark coordination contains process-local state, while a single threaded WSGI process still serves concurrent API requests. Nginx serves the built React app and terminates TLS. Keep SQLite on persistent local storage, not a network filesystem. Demo and Real-World data continue to use separate providers/tables and mode-guarded APIs.

### Central Linux server installation

Use a supported Linux distribution with systemd. The following example assumes the repository is deployed at `/opt/fogflow`, Nginx is the public HTTPS endpoint, and TLS certificates are managed by the operator (for example, with the distribution's ACME client). Substitute the real hostname and paths:

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip nginx nodejs npm
sudo useradd --system --home-dir /var/lib/fogflow --create-home \
  --shell /usr/sbin/nologin fogflow
sudo install -d -o fogflow -g fogflow -m 0750 /var/lib/fogflow
sudo install -d -o root -g fogflow -m 0750 /etc/fogflow

cd /opt/fogflow/backend
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
cd /opt/fogflow
npm --prefix frontend ci
npm --prefix frontend run build
sudo chown -R root:root /opt/fogflow
sudo chmod -R a-w /opt/fogflow
```

Create separate high-entropy backend registration/admin secrets; do not reuse them or commit them:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
sudo install -m 0640 -o root -g fogflow \
  deploy/linux/fogflow.env.example /etc/fogflow/fogflow.env
sudoedit /etc/fogflow/fogflow.env
```

Replace both `REPLACE_...` values with separate generated secrets. Set the private Prometheus URL and bearer token only if that integration is configured. The backend supports `FOGFLOW_DATABASE`, worker timeout/retry settings, `PROMETHEUS_*`, `NETWORK_*`, `OPENAQ_*`, and `MQTT_*`; see [backend/.env.example](./backend/.env.example). The systemd unit is [deploy/linux/fogflow.service](./deploy/linux/fogflow.service); it expects `/var/lib/fogflow/fogflow.sqlite3` and restricts writes to that directory.

Install the service and Nginx site after setting the actual DNS name and certificate paths in [deploy/linux/fogflow.nginx.conf](./deploy/linux/fogflow.nginx.conf):

```bash
sudo install -m 0644 deploy/linux/fogflow.service /etc/systemd/system/fogflow.service
sudo install -m 0644 deploy/linux/fogflow.nginx.conf /etc/nginx/sites-available/fogflow
sudo ln -s /etc/nginx/sites-available/fogflow /etc/nginx/sites-enabled/fogflow
sudo nginx -t
sudo systemctl daemon-reload
sudo systemctl enable --now fogflow.service nginx
sudo systemctl --no-pager status fogflow.service nginx
curl --fail https://fogflow.example.net/api/health
```

The Nginx site redirects HTTP to HTTPS, proxies only `/api/` to loopback port 8000, and serves the React SPA from `/opt/fogflow/frontend/dist`. The browser uses a same-origin API URL. A developer's ignored `.env.local` file does not override the production API setting. If changing the deployment root, update the Nginx `root`.

The supplied Nginx HTTPS site is private/VPN-only by default and denies other client addresses. Dashboard APIs are unauthenticated: do not remove the private source restrictions or expose the site publicly. If LAN access is deliberately enabled, allow only trusted client subnets through firewall rules. Configure VPN clients and remote workers to use the VPN/private route. The primary network ingress should be TCP 443 (and TCP 80 only for redirect/ACME validation). Do not publish backend port 8000, Prometheus port 9090, or worker registration/control paths directly. Restrict SSH to administrators. Allow central-server egress only to configured provider endpoints and private Prometheus.

### Windows fog-node installation and service control

On each supported Windows fog node, install Python 3.10+ and run elevated PowerShell from the repository checkout. The installer copies only `worker_agent.py` and its allowlisted `task_handlers.py`, creates an isolated venv, installs psutil, prompts for the API URL/node/worker IDs and one-time registration secret, protects worker state/configuration under `%ProgramData%\FogFlow`, and registers a startup Scheduled Task as `SYSTEM` with bounded restart recovery. Use HTTPS for remote nodes; plain HTTP is accepted only for loopback development:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\deploy\windows\install-worker.ps1
Get-ScheduledTask -TaskName 'FogFlow Native Worker'
Get-Content "$env:ProgramData\FogFlow\logs\worker.log" -Tail 50
```

The registration secret is held in the ACL-protected `worker.env` only for first enrollment. After the worker has registered and its per-worker token is created, remove `FOGFLOW_WORKER_REGISTRATION_TOKEN=...` from `%ProgramData%\FogFlow\worker.env`; the worker reuses its protected token file. Do not copy worker tokens to another machine. Configuration includes `FOGFLOW_API_URL`, `FOGFLOW_NODE_ID`, `FOGFLOW_WORKER_ID`, heartbeat, poll, and request timeouts. `start-worker.ps1` rotates the prior log at 10 MiB. The task runs as LocalSystem; use a dedicated service identity and tighter ACLs if site policy requires it.

```powershell
# Requests cooperative shutdown. The worker finishes its current handler first;
# the script does not forcibly kill a running execution.
.\deploy\windows\stop-worker.ps1
# Restart:
Start-ScheduledTask -TaskName 'FogFlow Native Worker'
# Diagnostics (task result, recent logs, HTTPS health endpoint, ACL):
.\deploy\windows\troubleshoot-worker.ps1
```

Open outbound TCP 443 from the worker to the central server. Do not expose the Flask/Gunicorn listener. Registration, heartbeat, task polling, task start, and result reporting use the existing authenticated worker API; remote workers reject plain HTTP except loopback testing.

For a worker on the same Windows computer as the Flask backend, configure `FOGFLOW_WORKER_REGISTRATION_TOKEN` in the ignored `backend\.env`, restart Flask, then run the installer with the existing local psutil node ID. For an HTTP loopback URL, the installer reads the bootstrap token from `backend\.env` without displaying it:

```powershell
.\deploy\windows\install-worker.ps1 `
  -ApiUrl "http://127.0.0.1:5000" `
  -NodeId "windows-local-$env:COMPUTERNAME" `
  -WorkerId "windows-local-$env:COMPUTERNAME-worker"
```

### Linux fog-node installation and service control

Copy the repository to the node or otherwise make the deployment scripts and backend worker files available. On a systemd Debian/Ubuntu node, the helper installs only the worker source and psutil in an isolated venv, creates an unprivileged `fogflow-worker` account, stores its token/ledger in `/var/lib/fogflow-worker`, and configures a systemd service with restart-on-failure and restricted filesystem writes:

```bash
sudo bash deploy/linux/install-worker.sh
sudo systemctl --no-pager status fogflow-worker.service
sudo journalctl -u fogflow-worker.service -f
sudo bash deploy/linux/troubleshoot-worker.sh
sudo systemctl restart fogflow-worker.service
# SIGTERM asks the worker to stop polling and finish its active handler.
sudo systemctl stop fogflow-worker.service
```

The first install interactively accepts an HTTPS API URL, registered node ID, unique worker ID, and one-time registration secret; the secret file is root-owned and group-readable only to the worker. After successful enrollment, remove `FOGFLOW_WORKER_REGISTRATION_TOKEN` from `/etc/fogflow/worker.env` and restart. The worker token/ledger remain in `/var/lib/fogflow-worker`. Logs go to journald. Keep the heartbeat interval below the backend timeout (default 15 seconds vs 45 seconds). The service allows 150 seconds for shutdown with the default 120-second execution timeout; increase `TimeoutStopSec` if you configure longer task timeouts. The helper requires Python 3.10+ and systemd; it does not install Docker or other runtime services.

### Prometheus and Linux Node Exporter

The Debian/Ubuntu helper installs the distro's native Node Exporter package. Use [deploy/linux/install-node-exporter.sh](./deploy/linux/install-node-exporter.sh) on each Linux exporter host, then permit TCP 9100 only from the Prometheus server in the host/network firewall. The helper is intentionally not a universal installer; other distributions should use their supported native package and service:

```bash
sudo bash deploy/linux/install-node-exporter.sh
curl --fail http://127.0.0.1:9100/metrics | head
```

Configure Prometheus using [deploy/prometheus/prometheus.yml](./deploy/prometheus/prometheus.yml) as a template. Replace example targets/node IDs with actual node addresses. Every registered Linux infrastructure node must use exactly the Prometheus `instance` label (typically `host:9100`) in `node_exporter_instance`; multiple targets are listed under the `node_exporter` job. Keep scrape interval at or above 15 seconds and the timeout below it. An unreachable target is reported by Prometheus as `DOWN`; FogFlow must continue to show missing/stale readings as unavailable rather than zero.

Prometheus scrape targets are unauthenticated by default in this example. Do not expose exporter ports or Prometheus port 9090 to the public internet: place them on a private/VPN network and firewall them to only the Prometheus server/backend. Configure `PROMETHEUS_BEARER_TOKEN` on FogFlow if the Prometheus HTTP API requires bearer authentication. Windows Exporter is an optional `windows_exporter` job/metric provider (commonly port 9182) for remote Windows machines; it is not treated as Node Exporter. Install and configure the official Windows Exporter separately only when monitoring remote Windows nodes through Prometheus, confirm the actual instance label, and register it with exporter type Windows Exporter. Missing metrics are not synthesized.

### Local dashboard security and Windows monitoring

The FogFlow backend can monitor its own Windows host directly with the already-installed Python `psutil` dependency. Local monitoring does not require Windows Exporter, Prometheus, Docker, or a VM. When the dashboard is open in Real-World Mode on the backend computer, FogFlow automatically registers and refreshes the local node without an operator token. It records real CPU utilization and logical cores, total/available RAM and utilization, system-drive capacity/free space and utilization, and per-interface network byte counters. Interface rates are unavailable on the first sample and are calculated from subsequent real counter deltas. The local node reports `LIVE`, `STALE`, `OFFLINE`, or `UNKNOWN` using the existing freshness threshold. Provider provenance is `windows_psutil`.

The dashboard API has no operator-token authentication. The Flask development server binds to `127.0.0.1` by default, so the unauthenticated administrative API is reachable only from the same computer. Monitoring runs only while Real-World Mode is active. Windows Exporter remains optional for remote Windows hosts.

```powershell
# The default is loopback-only. Set this only if you intentionally need LAN access.
$env:FOGFLOW_BIND_HOST = "0.0.0.0"
backend\.venv\Scripts\python.exe backend\app.py
```

Start the frontend with `npm --prefix frontend run dev` in a second terminal and open the local Vite URL. If you bind to a LAN interface, every client that can reach the backend can change modes, alter infrastructure and tasks, cancel executions, and access or modify dashboard data. Use a trusted private network and firewall allow-list; do not expose this unauthenticated API to public networks or place it behind an unrestricted public proxy. The worker registration secret and individual worker bearer tokens remain separate and continue to protect worker endpoints.

### Ports, worker authentication, health, and troubleshooting

| Port | Direction | Purpose | Exposure |
|---|---|---|---|
| TCP 443 | browser/workers to central | HTTPS frontend and API | VPN/private ingress by default; public only behind authenticated gateway |
| TCP 80 | browser to central | HTTPS redirect/ACME HTTP challenge | Optional; restrict if not needed |
| TCP 8000 | Nginx to local backend | Gunicorn WSGI | Loopback only |
| TCP 9090 | backend to Prometheus | Prometheus query API | Private network only |
| TCP 9100 | Prometheus to Linux nodes | Node Exporter | Firewall allow-list Prometheus source |
| TCP 9182 | Prometheus to Windows nodes | Optional Windows Exporter | Firewall allow-list Prometheus source |
| TCP 1883 or configured TLS MQTT port | backend to broker | Optional MQTT ingestion | Private network; use broker authentication/TLS |
| TCP 5201 | FogFlow probe to destination | Explicitly triggered iperf3 test | Temporary/allow-listed; not required for worker service |

Use `/api/health` for service reachability; it is not a readiness check for Prometheus/OpenAQ. Use `systemctl status fogflow.service`, `journalctl -u fogflow.service`, `systemctl status fogflow-worker.service`, and `journalctl -u fogflow-worker.service` on Linux. On Windows, run `deploy\windows\troubleshoot-worker.ps1` and inspect the Task Scheduler task result and `%ProgramData%\FogFlow\logs\worker.log`. Check HTTPS certificate trust, DNS/VPN/firewall reachability, exact registered worker/node IDs, worker token file ACLs, worker registration secret configuration, and Prometheus target `UP` state. Never copy secrets into logs, frontend storage, Git, or shell history. Keep backend and database backups per the database maintenance section above.

Deployment validation in this repository is limited to Windows-hosted automated tests and static/configuration checks. No central Linux host, public HTTPS endpoint, remote Windows/Linux fog node, or running Prometheus instance was available for end-to-end multi-machine validation; this documentation does not claim that such deployment was verified here.

### Docker future add-on

Docker and Docker Compose are intentionally not installed, configured, or required. They may be evaluated as a separate future deployment option only; the deployment described here uses native systemd, Nginx, Gunicorn, Task Scheduler, Python, and existing Prometheus packages.

## Operating modes

The dashboard's operating-mode selector is backed by Flask and persisted in SQLite. `GET /api/mode` reads the selected mode and `GET /api/mode/status` reports the active provider and integration states. `PUT /api/mode` accepts `{"mode":"demo"}` or `{"mode":"real"}`. Dashboard APIs do not require an operator token; keep the server bound to `127.0.0.1` unless you intentionally accept the LAN exposure described above. The initial mode is Demo Mode.

Demo Mode retains the simulation and benchmark APIs. In Real-World Mode, those demo-only endpoints return `409 Conflict` instead of exposing simulated nodes, tasks, metrics, or benchmark data. Switching modes does not delete or reset demo runs or history; switching back makes the retained simulation data available again. Real-World Mode uses separate sensor and physical/cloud node storage. OpenAQ, MQTT, and Prometheus-backed infrastructure telemetry are available when configured. No demo values are presented as live telemetry.

## Real environmental monitoring

The backend loads `backend\.env` at startup without overriding environment variables already set by the process. Copy `backend\.env.example` to `backend\.env`, add the private API key, then start or restart Flask. The `.env` file is ignored by Git and must never be committed. Existing configuration names are `OPENAQ_LATITUDE`, `OPENAQ_LONGITUDE`, and `OPENAQ_RADIUS_METERS`; no parallel `OPENAQ_SEARCH_*` settings are used.

```powershell
Copy-Item backend\.env.example backend\.env
notepad backend\.env
```

Set `OPENAQ_API_KEY` in `backend\.env`; keep it on the backend only. The client uses the official `https://api.openaq.org/v3/` API and sends the key in the `X-API-Key` header. Refresh searches `GET /v3/locations` with the configured coordinates and radius, then requests each location's latest sensor values from `GET /v3/locations/{location_id}/latest`. Returned pollutant names, sensor/station identifiers, values, units, station coordinates, and source timestamps are stored through the existing `real_sensor_locations` and `real_sensor_measurements` tables. No synthetic data or Demo Mode readings are used.

The Environmental Sensors view shows the configured search centre, station count/list, latest readings, provider status, and last successful refresh. A successful search with no locations is distinguished from locations that currently have no latest readings. Invalid/missing credentials, upstream authentication failures (401), rate limits (429), timeouts, and other provider errors are surfaced without logging or returning the API key.

Optional MQTT ingestion is enabled only when `MQTT_HOST` is set. Configure `MQTT_PORT` and `MQTT_SENSOR_TOPIC` as needed. Sensor messages must be JSON objects containing `sensor_id`, `station_id`, `station_name`, `latitude`, `longitude`, `parameter`, `value`, `unit`, and a timezone-qualified ISO 8601 `timestamp`; `region` and `message_id` are optional. Invalid payloads are rejected and logged. Repeated readings are deduplicated by source/message identity.

Real API endpoints (available only while Real-World Mode is active):

- `POST /api/real/sensors/refresh` — fetch and persist current OpenAQ readings for the configured area.
- `GET /api/real/sensors/measurements?limit=100&offset=0&source=openaq&parameter=pm25` — retrieve stored provider measurements and station coordinates.
- `POST /api/real/tasks/generate` — create a real task from `{"measurement_id":1,"operation":"air_quality_classification"}`. Supported operations are `air_quality_classification`, `anomaly_analysis`, and `trend_analysis`.
- `GET /api/real/tasks?limit=100` — retrieve persisted Real-World task submissions.

Dashboard APIs have no operator-token authentication, including mode switching, data reads, management actions, task and execution history, and benchmarking. Worker registration uses a separate one-time registration secret; worker heartbeats, polling, task starts, and result submission use per-worker bearer tokens.

Measurements are stored separately from simulation tasks and are tagged `source_mode=real`. Database tables are `real_sensor_locations`, `real_sensor_measurements`, and `real_tasks`. A generated sensor task references the exact stored measurement and does not enter the Demo scheduler. Its resource profile is explicitly an **uncalibrated estimate**: fixed per-operation CPU-core, memory, and execution-time planning defaults (`unprofiled-operation-default-v1`), not values derived from pollutant concentration or claimed measurements. Profiling and calibrated sizing remain future work.

The UI marks measurements fresh when their provider timestamp is no more than one hour old; older or invalid timestamps are shown as stale. Freshness uses the source timestamp, not ingestion time.

## Real infrastructure monitoring

Phase 3 connects to an **existing Prometheus server**. Configure the backend before starting Flask; the optional `PROMETHEUS_BEARER_TOKEN` is sent only from the backend. Do not put Prometheus credentials in frontend settings.

```powershell
$env:PROMETHEUS_URL = "http://prometheus-host:9090"
$env:PROMETHEUS_BEARER_TOKEN = ""
$env:PROMETHEUS_NODE_EXPORTER_JOB = "node_exporter"
$env:PROMETHEUS_WINDOWS_EXPORTER_JOB = "windows_exporter"
$env:PROMETHEUS_CADVISOR_JOB = "cadvisor"
$env:PROMETHEUS_FRESHNESS_SECONDS = "120"
```

Prometheus must already scrape Node Exporter or Windows Exporter targets. To include container telemetry, it must also scrape cAdvisor. The configured job labels must match the Prometheus `job` labels. Register each machine in the Real-World dashboard using the exact corresponding Prometheus `instance` label (typically `host:9100` for Node Exporter, `host:9182` for Windows Exporter, and `host:8080` for cAdvisor). Select the exporter type explicitly; FogFlow never applies Linux metric names to a Windows Exporter target. Choose **Physical** or **Cloud** as registry metadata; the type does not infer a provider or start an exporter. A cAdvisor instance is optional.

For a Windows machine, install the official `windows_exporter` MSI from the [windows_exporter releases](https://github.com/prometheus-community/windows_exporter/releases) and confirm its configured listener (commonly port `9182`) is reachable from the Prometheus host. The default CPU, memory, logical-disk, and net collectors must be enabled. Add the target to the Prometheus server configuration, for example:

```yaml
scrape_configs:
  - job_name: windows_exporter
    static_configs:
      - targets: ["<windows-host-or-ip>:9182"]
```

For a Linux Node Exporter host, use the equivalent `node_exporter` job and target `<linux-host-or-ip>:9100`. Reload/restart Prometheus using the method appropriate for that deployment, then check `http://<prometheus-host>:9090/api/v1/targets?state=active` and ensure the corresponding target is `up` before registering it in FogFlow.

Use **Refresh infrastructure** to collect local Windows psutil metrics and query Prometheus-backed nodes. Node Exporter queries use `node_cpu_seconds_total`, `node_memory_MemTotal_bytes`, `node_memory_MemAvailable_bytes`, `node_filesystem_size_bytes`, `node_filesystem_avail_bytes`, `node_network_receive_bytes_total`, `node_network_transmit_bytes_total`, and `up`. Windows Exporter uses `windows_cpu_time_seconds_total`, `windows_cpu_logical_processor`, `windows_memory_physical_total_bytes`, `windows_memory_available_bytes`, `windows_logical_disk_size_bytes`, `windows_logical_disk_free_bytes`, `windows_net_bytes_received_total`, `windows_net_bytes_sent_total`, and `up`. References: [Windows CPU collector](https://github.com/prometheus-community/windows_exporter/blob/master/docs/collector.cpu.md), [memory collector](https://github.com/prometheus-community/windows_exporter/blob/master/docs/collector.memory.md), [logical disk collector](https://github.com/prometheus-community/windows_exporter/blob/master/docs/collector.logical_disk.md), and [network collector](https://github.com/prometheus-community/windows_exporter/blob/master/docs/collector.net.md). CPU rates use a five-minute `rate()` window; per-host network RX/TX rates also use a five-minute `rate()` window. Windows Exporter disk capacity/free space is aggregated across reported logical volumes. When cAdvisor is mapped, it provides its scrape availability, container count, aggregate container CPU usage in core-equivalents, and aggregate working-set RAM where those series exist. Missing or unsupported series remain `null`/“No sample”; they are never filled with zero or Demo values. Latest metrics are stored in SQLite with their source sample timestamp. Node Exporter disk values describe the `/` mountpoint. Each registered node reports `LIVE`, `STALE`, `OFFLINE`, or `UNKNOWN` using the `PROMETHEUS_FRESHNESS_SECONDS` threshold (default 120 seconds); the same threshold applies to local psutil freshness. Failed Prometheus queries are reported and do not replace the last successful Prometheus metrics. Local psutil collection can run when Prometheus is unconfigured; Prometheus-backed nodes are then left unchanged and reported as skipped.

Real infrastructure endpoints (available only while Real-World Mode is active):

- `GET /api/real/nodes` — registered physical/cloud nodes and their latest persisted provider metrics.
- `POST /api/real/nodes/local` — register/update this Windows backend host as a local psutil node. No request body is accepted.
- `POST /api/real/nodes/local/monitor` — idempotently register and collect this Windows host's local psutil metrics; no token, loopback-only, Real-World Mode only. The dashboard calls this automatically on the backend computer.
- `POST /api/real/nodes` — register or update a node with `node_id`, `name`, `node_type` (`physical` or `cloud`), exact `node_exporter_instance` (the Prometheus `instance` label), optional `exporter_type` (`node_exporter` or `windows_exporter`, defaults to Node Exporter for existing clients), and optional `cadvisor_instance`.
- `DELETE /api/real/nodes/{node_id}` — remove a registration and its stored latest metrics.
- `POST /api/real/nodes/refresh` — collect local Windows psutil metrics and/or query Prometheus for registered exporter-backed nodes.

Infrastructure metadata and telemetry are stored separately in `real_compute_nodes` and `real_compute_node_metrics`, both tagged `source_mode=real`. `metrics_provider` identifies `prometheus` or `windows_psutil`; the node response exposes matching `metrics_provenance`. Per-interface counters are stored in `real_network_interface_samples` using `windows_psutil` provenance. Prometheus scrape configuration and exporters remain managed by your infrastructure; FogFlow only queries the configured Prometheus API and does not install or launch monitoring services.

## Real network monitoring

Phase 4 adds explicit network probes to Real-World Mode. The Flask host is the probe origin; set `NETWORK_PROBE_SOURCE_NODE_ID` to the registered node ID that represents that host. Register the source machine and each destination in the existing real node registry. FogFlow derives the probe destination from the host portion of that node's registered Prometheus exporter `instance` label. Probes are limited to registered nodes and do not scan networks.

```powershell
$env:NETWORK_PROBE_SOURCE_NODE_ID = "fogflow-host"
$env:NETWORK_FRESHNESS_SECONDS = "120"
# Optional when iperf3 is not on PATH:
$env:IPERF3_PATH = "C:\Tools\iperf3\iperf3.exe"
```

Allow ICMP echo traffic between the FogFlow host and intended destination. The UI's **Test connectivity** action triggers a bounded ping (4 packets by default, configurable through the API up to 10); it stores measured average latency and packet loss where the platform output supports them. `LIVE` means one or more probe replies, `OFFLINE` means no replies (which can also result from ICMP filtering or routing failure, not only a powered-off node), `STALE` means the last connectivity result is older than `NETWORK_FRESHNESS_SECONDS`, and `UNKNOWN` means no connectivity sample exists. Missing values remain unavailable; failed/unparseable probes return an error and do not create fabricated metrics.

Bandwidth tests are separate, user-triggered actions and are never run continuously. Install iperf3 on the FogFlow host and run an iperf3 server on the selected destination, for example `iperf3 --server` (or `iperf3.exe --server` on Windows). Allow inbound TCP port 5201 between those machines. FogFlow runs a single-stream client test for 5 seconds from the UI; the API limits test duration to 1–10 seconds. The result is recorded in Mbps with `iperf3_client` provenance. Missing iperf3, an unavailable server, or invalid output is reported explicitly. A bandwidth-only link remains `UNKNOWN` for connectivity until a ping is run.

Interface traffic uses the existing Prometheus Node Exporter rates for Linux nodes. On Windows, the registered local psutil node collects per-interface counters during infrastructure refresh; rate values are null on the first sample and become available after later samples. Registering the local node selects it as the probe source for the running backend; an existing local psutil registration is also discovered on backend restart unless `NETWORK_PROBE_SOURCE_NODE_ID` explicitly overrides it. Remote Windows nodes continue to use their configured optional Windows Exporter metrics. Prometheus Blackbox Exporter is not required and is not currently used by FogFlow.

Network endpoints (only available in Real-World Mode):

- `GET /api/real/network/links` — latest connectivity and bandwidth measurement for each measured directed link.
- `POST /api/real/network/links/test` — explicitly ping a registered destination with `{"source_node_id":"fogflow-host","destination_node_id":"edge-01"}`; optional `count` and `timeout_ms` are bounded.
- `POST /api/real/network/bandwidth-test` — explicitly run iperf3 with source/destination IDs and optional `duration_seconds` (1–10).
- `GET /api/real/network/interfaces` — latest Windows psutil samples or Linux Prometheus-backed aggregate interface rates.
- `POST /api/real/network/interfaces/refresh` — sample local Windows counters, or refresh Prometheus infrastructure metrics on Linux.

Measurements are persisted in `real_network_measurements` and Windows interface samples in `real_network_interface_samples`; all records carry `source_mode=real` and provenance. Deleting a registered node removes measurements involving it through foreign-key cascades. Demo Mode network simulation is unchanged and these endpoints are mode-gated.

## Real-World network-aware scheduling

Phase 5 schedules an existing Real-World task with the same scheduler implementations used in Demo Mode; it does not duplicate or change those algorithms. Use `POST /api/real/tasks/{task_id}/schedule` with an existing algorithm ID, for example `{"algorithm":"adaptive_fog_cloud","required_disk_mb":0,"data_size_mb":0}`. Adaptive orchestration is also available as `{"algorithm":"adaptive","adaptive_objective":"balanced"}`; it evaluates the existing policies against current eligible live telemetry, then persists and executes the selected concrete algorithm. It is not a forecast, and resource prediction is unavailable without historical telemetry time series. `GET /api/real/scheduling/decisions` returns persisted decision records; `?task_id=...` filters them. Decisions retain the selected node, algorithm, normalized metrics snapshot, task requirements and calibration metadata, excluded-node reasons, candidate scores, timestamp, and metric/network provenance. A scheduled task's record is updated with its assigned node and decision ID.

The common normalized node metric input is `LIVE` telemetry, `node_available=true`, CPU utilization and logical core count, total and available RAM, disk total/available, source timestamp, and provenance. Linux and remote Windows nodes use the existing Prometheus Node Exporter/Windows Exporter mappings. The registered local Windows node uses persisted local psutil samples, with `windows_psutil` provenance. Scheduling consumes these normalized stored measurements; it does not substitute an on-demand host sample or synthetic values.

Eligibility is deliberately strict: nodes must be `LIVE` and available, have fresh CPU/core and RAM readings, and have a fresh verified ping link from the configured probe source with measured RTT and packet loss. Missing, stale, or unrecognized network data is normalized to `UNKNOWN` and excluded. A positive `data_size_mb` additionally requires fresh positive measured iperf3 bandwidth; otherwise that candidate is excluded instead of assuming a transfer rate. `required_disk_mb` is optional and defaults to zero because current Real-World task profiles do not declare disk requirements; if requested, fresh disk metrics and sufficient free space are mandatory. All actual disk readings remain in decision inputs. Selected nodes get a response-time cost built from measured ping RTT, expected retransmission factor from observed packet loss, and, for positive payloads, measured transfer time; the existing algorithm ranks those candidates unchanged.

Example PowerShell API requests (Real-World Mode must be active, with a registered probe source and fresh telemetry/link measurements):

```powershell
$body = @{ algorithm = "adaptive_fog_cloud"; required_disk_mb = 0; data_size_mb = 0 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5000/api/real/tasks/real-task-1/schedule" -ContentType "application/json" -Body $body
Invoke-RestMethod -Uri "http://127.0.0.1:5000/api/real/scheduling/decisions?limit=100"
```

The current task resource profiles are explicitly uncalibrated operation defaults, not measured per-task resource consumption. FogFlow schedules these declared estimates and records their calibration status. Real-World scheduling records and data are isolated from Demo simulation runs and benchmarks. Phase 4 two-machine validation remains pending; mocked tests do not establish remote network performance.

## Native distributed workers

Phase 6 adds a native Python worker for Windows and Linux; it does not use Docker. Workers execute only the three predefined handlers (`air_quality_classification`, `anomaly_analysis`, and `trend_analysis`). The backend sends a measured sensor observation, not Python code or shell commands. Unsupported handlers and invalid parameters are rejected. The current classification handler reports `not_classified` because no calibrated, unit-specific criteria are configured; anomaly and trend handlers explicitly report when a single reading is insufficient.

The worker registration API is disabled until `FOGFLOW_WORKER_REGISTRATION_TOKEN` is configured. Generate a high-entropy one-time worker registration secret on the backend, and configure:

```powershell
$env:FOGFLOW_WORKER_REGISTRATION_TOKEN = py -c "import secrets; print(secrets.token_urlsafe(32))"
$env:FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS = "45"
$env:FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS = "120"
$env:FOGFLOW_WORKER_RETRY_LIMIT = "1"
```

Keep the worker registration secret private and remove it after enrollment. Dashboard APIs do not use operator tokens. The registration secret is used only to enroll a new worker. The backend returns a random per-worker bearer credential once and stores only its SHA-256 hash. Workers use that bearer credential for heartbeats, polling, task start, and result submission. Their token and idempotency ledger are stored under `~/.fogflow` by default; restrict access to these files (especially on Windows).

Register the host in the Real-World infrastructure registry first. A worker is bound to exactly one registered node, and only a fresh authenticated worker on the node selected by the existing scheduler can claim its task. Missing/offline workers make a node ineligible; scheduling does not dispatch to a substitute node. Worker heartbeat/resource snapshots are measured by psutil and include OS, CPU count/utilization, total/available RAM, and sample time. Linux Node Exporter/Prometheus remains the source of Linux infrastructure telemetry; local Windows infrastructure metrics use persisted `windows_psutil` samples, while Windows Exporter remains optional for remote Windows nodes. Resource profiles attached to sensor tasks remain estimates, not measured/calibrated requirements.

Start a worker on Windows (PowerShell; set the API URL to a trusted HTTPS endpoint reachable from the worker):

```powershell
$env:FOGFLOW_API_URL = "https://fogflow.example.net"
$env:FOGFLOW_NODE_ID = "edge-01"
$env:FOGFLOW_WORKER_ID = "edge-01-worker"
$env:FOGFLOW_WORKER_REGISTRATION_TOKEN = "<same one-time registration secret configured on backend>"
backend\.venv\Scripts\python.exe backend\worker_agent.py
```

On Linux, install the project requirements with Python 3.10+ and set the equivalent variables. For first enrollment:

```bash
python3 -m pip install -r backend/requirements.txt
export FOGFLOW_API_URL="https://fogflow.example.net"
export FOGFLOW_NODE_ID="edge-02"
export FOGFLOW_WORKER_ID="edge-02-worker"
export FOGFLOW_WORKER_REGISTRATION_TOKEN="<same one-time registration secret configured on backend>"
python3 backend/worker_agent.py
```

After registration, unset `FOGFLOW_WORKER_REGISTRATION_TOKEN`; the worker reuses its local token file on subsequent starts. `FOGFLOW_API_URL`, `FOGFLOW_NODE_ID`, and a stable unique `FOGFLOW_WORKER_ID` are required on each worker. The worker accepts plain HTTP only for loopback development/testing; non-loopback HTTP is rejected because bearer credentials must be protected in transit. Keep the Flask service bound to `127.0.0.1` behind a TLS reverse proxy, or otherwise expose it only through a trusted private network with HTTPS and firewall restrictions. Do not expose the Flask development server or any unauthenticated API directly to the public internet. Run each agent as a dedicated unprivileged OS account; the allowlist limits task behavior, but the worker is not an OS-level sandbox and retains the permissions of its account.

Worker and execution APIs (available only in Real-World Mode):

- `POST /api/real/workers/register` — one-time registration using `X-FogFlow-Registration-Token`; returns the worker bearer token once.
- `POST /api/real/workers/{worker_id}/heartbeat` — authenticated psutil resource and heartbeat update.
- `GET /api/real/workers/{worker_id}/tasks/next` — authenticated poll; atomically dispatches only work assigned to that worker.
- `POST /api/real/workers/{worker_id}/tasks/{task_id}/start` and `/result` — authenticated lifecycle updates.
- `GET /api/real/workers` and `GET /api/real/executions?limit=100` — read worker health/results and persisted execution history without operator authentication.
- `POST /api/real/executions/{task_id}/cancel` — queued/dispatched tasks can be cancelled without operator authentication. A running native process cannot be forcibly stopped remotely; worker-side timeout termination is supported.
- `POST /api/real/tasks/generate` and `/api/real/tasks/{task_id}/schedule` — create and schedule tasks without operator authentication.

Execution records persist the scheduling decision and algorithm, selected node/worker, lifecycle status (`QUEUED`, `DISPATCHED`, `RUNNING`, `COMPLETED`, `FAILED`, `TIMED_OUT`, or `CANCELLED`), attempt count, timestamps, duration when reported, result/failure, resource observations, and Real-World provenance. Backend claims are atomic and task IDs are unique. A local SQLite worker ledger makes dispatches idempotent by attempt and reuses a completed result after a lost response; if a prior attempt is indeterminate, the worker reports failure rather than executing it again. Failed/terminated attempts may retry within the configured limit. Stale heartbeats and expired executions are reaped during execution-history reads and worker polling. A node with a registered worker record cannot currently be removed; a worker decommission workflow is not implemented so execution history cannot be orphaned.

Demo Mode remains isolated: worker registration/control APIs and Real-World task submission are rejected unless Real-World Mode is active, and simulation/benchmark behavior is unchanged. The local automated suite validates registration, authentication, heartbeat/offline status, scheduler-to-worker assignment, actual local handler execution, result persistence, retries/timeouts, idempotency, and Demo isolation. Multi-machine worker validation remains pending until performed on a second machine; this does not change the separate Phase 4 network-validation status.

In the Smart City Digital Twin, drag to pan, scroll to zoom, and select a marker to inspect it. Use the viewport controls to reset the map, switch between the Carto, OpenStreetMap, and tilted OpenStreetMap 3D styles, and toggle sensors, fog nodes, the cloud marker, allocation routes, and the request heatmap. Map coordinates are fictional demo positions in Mumbai and do not indicate real deployed equipment. Starting a simulation produces tasks automatically according to its selected workload; use **Add task manually** or select a sensor to submit an explicit task. The heatmap shows actual task counts grouped by sensor for the current run, and a route is shown only when Flask returns a valid assigned node.

## Simulation API

- `GET /api/health` — health check.
- `GET /api/mode` — return the persisted mode and active state.
- `PUT /api/mode` — switch modes with `{"mode":"demo"}` or `{"mode":"real"}`; no operator token is required.
- `GET /api/mode/status` — return the active provider and integration status.
- `GET /api/nodes` — configured nodes and calculated workload.
- `POST /api/nodes/configure` — set `{"fog_node_count": 1}` through `{"fog_node_count": 75}` while the live simulation is idle and has no tasks; the single cloud server remains configured.
- `GET /api/tasks?limit=50&offset=0&status=completed` — current run's persisted tasks.
- `GET /api/metrics` — current run state, task counts (including outage-failed tasks and capacity/deadline rejections separately), observed response time, node workload, `manual_tasks_per_minute` when Manual is selected, and current-run `task_counts_by_sensor` for the request heatmap.
- `POST /api/tasks/generate` — generate deterministic template tasks with `{"count": 3}`, or submit explicit tasks with `{"tasks": [...]}`. A task has `source_sensor_id`, `task_type`, `cpu_demand`, and `data_size_mb`, with optional `priority` (1–10) and `deadline_seconds`.
- `POST /api/simulation/start` — optional JSON `{"workload":"normal","algorithm":"adaptive_fog_cloud"}`. Preset workloads are `light`, `normal`, `heavy`, or `extreme`; their arrival rates are 1, 4, 10, and 20 tasks per simulated second. For a custom rate, use `{"workload":"manual","manual_tasks_per_minute":1200}`; values must be integers from 1 to 10,000. Group 1 live algorithms are `round_robin`, `weighted_round_robin`, `least_loaded`, and `adaptive_fog_cloud`. Group 2 adds `fuzzy_logic`, `topsis`, `ant_colony`, and `particle_swarm`. The `adaptive_fog_cloud` identifier is displayed as **Weighted Sum Model (WSM)**: it minimizes a normalized weighted sum of response time, projected utilization, and estimated completion time. Its weights can be overridden with a `weights` object whose `response_time`, `utilization`, and `completion_time` values sum to 1. Fuzzy Logic uses rules over latency, utilization, and deadline urgency; TOPSIS ranks nodes against ideal and anti-ideal alternatives; ACO uses pheromone-guided candidate exploration and reinforcement; PSO searches the discrete eligible-node choices using the WSM cost objective.
- `POST /api/simulation/pause`, `POST /api/simulation/resume`, and `POST /api/simulation/reset` — control simulation state. Pause/resume/reset accept an empty body. Reset clears live state while preserving the previous run, task records, allocation decisions, and experiment summary in SQLite.

## Virtual Fog Lab

Virtual Fog Lab is a separate simulated workspace available in the sidebar in either operating mode. It creates persistent `vnode-*` devices with homogeneous, heterogeneous, or edge-cloud profiles, then generates workloads only from stored OpenAQ measurements. It never writes virtual nodes to `real_compute_nodes`, creates real worker executions, or replaces missing sensor observations with Demo data. Operation resource profiles use operation complexity and the serialized size/count of the actual selected observations; they remain explicitly uncalibrated until handler measurements are available.

The lab discovers its algorithm list from the existing scheduler registry (`round_robin`, `weighted_round_robin`, `least_loaded`, `adaptive_fog_cloud` / WSM, `fuzzy_logic`, `topsis`, `ant_colony`, and `particle_swarm`). Matched repetitions reset virtual-node state and use the same task order, selected devices, seed, and initial configuration. Eligibility is common to all schedulers and uses available CPU, RAM, storage, bandwidth, node status, applicable topology connectivity, and existing deadline rules. Tasks can execute in bounded concurrent batches; resources are reserved before execution and released when measured handler execution completes. Candidate capacities and reservation/release events are persisted per task. Admission rejection is derived from these checks, never fabricated to meet a rate. Synthetic workloads default to a configurable 15% infeasible target; requirements are generated against the selected topology and the resulting feasibility classifications are recorded. OpenAQ-derived tasks are not altered to create infeasibility. Outcomes distinguish accepted/completed work, admission rejections and reasons, accepted execution failures, and pending work. The allowlisted physical task handlers currently provide input validation but return placeholder analysis results, so Virtual Fog Lab computes actual classifications, anomaly scores, trends, regional statistics, and sensor processing in its isolated adapter. Processing duration and scheduling overhead are measured with `perf_counter`; host CPU/RAM observations are kept separate from simulated virtual-node utilization. PM concentration bands are descriptive and explicitly not a regulatory AQI.

The experiment request's optional `engine` field defaults to `python`, preserving existing behavior. The Virtual Fog Lab selector also offers `ifogsim2`, which sends the existing scheduler's placement-only plan to the separate Java adapter; Python task handlers are not run in that path, and iFogSim2 does not choose placements. Use Java 21+ and build/test the pinned upstream checkout and adapter with `.\ifogsim2\fogflow-adapter\build.ps1` and `.\ifogsim2\fogflow-adapter\test.ps1` before selecting it. Flask runs a bounded Java subprocess with a fixed classpath and UTF-8 JSON stdin/stdout; it does not rebuild the adapter for each experiment. An edge-only virtual topology gets a temporary `MODELED_SIMULATED_CLOUD_ROOT`, never a persisted virtual node. Because FogFlow has no persisted sensor-to-device mapping, task sensors are modeled at their selected edge device; tasks placed at the cloud root use a stable sensor-ID hash among edge gateways. These are modeled links and gateway placements, not measured physical network paths. CPU cores are converted using `FOGFLOW_IFOGSIM2_MIPS_PER_CORE` (default 1,000 MIPS/core); cores and MIPS are distinct quantities.

iFogSim2 task admission is request-order CPU/RAM/storage reservation and is reported separately from FogFlow scheduler eligibility and Python's per-batch reservation/release model. Work lengths are deterministic, uncalibrated simulation inputs derived from existing task estimates. The report distinguishes simulated loop delay, makespan, energy (with `COMPLETE` / `INCOMPLETE` / `UNAVAILABLE` status), and network usage in byte-seconds from host-side Java process duration. Unsupported/unavailable values remain null; configured execution cost is marked incomplete when the adapter's final-interval limitation applies. Neither engine's simulated metrics are physical host or OpenAQ measurements.

The **Reproducible Benchmark Suite** compares any selected scheduler set across Python, iFogSim2, or a matched pair. Its default `openaq` workload mode generates one canonical workload from selected persisted tasks and OpenAQ observations; every algorithm and engine reuses the same task IDs and observation snapshots. The separately selectable `synthetic` mode creates deterministic, explicitly labeled computational workload descriptors and never reads, invents, or persists sensor observations. Synthetic profiles (`balanced`, `traffic_monitoring`, `healthcare_monitoring`, and `industrial_iot`) are uncalibrated resource envelopes, not validated domain workloads or sensor measurements. The default 15% infeasible target is configurable from 0–100%; synthetic requirements are constructed and classified against the selected virtual-node capacities or saved iFogSim2 topology, and the task set and fingerprint are held constant across algorithms. Rejection reasons, accepted/rejected/completed/failed/pending counts and rates are exposed in result summaries, history and supported exports. The report records SHA-256 fingerprints of the canonical task snapshots and device configurations, seed and scheduler configuration, per-run placements/admission outcomes, failed runs, availability-qualified metrics, and raw run results. Every run creates fresh scheduler reservations. Identical plans are reported as observed; algorithm diversity is never forced. Repetitions provide mean, median, min/max, sample standard deviation, and a Student-t 95% confidence interval when at least two valid samples exist. Failed runs are excluded from metric statistics and remain visible in failure counts.

Scale profiles may be supplied as a cross-product list of named task/device counts. A suite accepts at most 20 profiles; benchmark-local workloads are capped at 500 tasks and 50 devices. Additional device configurations are deterministic in-memory copies of the selected templates and are not persisted as virtual devices. The benchmark harness supports up to 500 tasks per run for either engine (the regular Python Lab execution limit remains 100); adapter failures are recorded and never fall back to Python. Per-suite host platform and pinned iFogSim2 revision are recorded. The fixed iFogSim2 CPU/MIPS and power-model parameters are recorded with the suite; these are simulation configuration, not measured hardware characteristics.

Python host handler/scheduler timings and iFogSim2 simulated timing/energy are separate measurement models. Matched-engine comparisons report plan and admission differences but do not rank their execution times against each other. iFogSim2 network usage is latency-weighted byte-seconds, not transferred bytes or bandwidth utilization. iFogSim2 energy and execution-cost availability metadata is retained; unavailable values are not substituted with zero. The suite runs asynchronously and persists progress and raw runs.

Adaptive orchestration is a deterministic meta-policy over independently evaluated plans from the existing scheduler implementations. It first maximizes modeled accepted tasks, then minimizes the selected balanced, latency, or resource-utilization objective, with scheduler ID as the stable tie-breaker; it then executes only the selected policy. It is not a learned prediction. Since FogFlow retains only the latest per-node resource snapshot rather than historical time series, forecast/prediction availability is reported as `UNAVAILABLE`. Benchmark suites may add one adaptive run per matched configuration; the run preserves the selected underlying scheduler and its alternatives.

Benchmarks may optionally include a paired `baseline` / `fault_injected` Python comparison for exactly one scale profile. `fault_injections` are explicit `{before_task_id, node_id, available}` transitions applied at task-batch boundaries in canonical workload order. iFogSim2 fault injection is unsupported and is rejected rather than approximated. Transitions affect only pending work; already-started work is not replayed. Each raw run and CSV row records the scenario, transitions, history, and provenance.

- `GET /api/virtual-fog/nodes`, `POST /api/virtual-fog/nodes/generate`, `POST /api/virtual-fog/nodes/regenerate`, and `DELETE /api/virtual-fog/nodes` — list, generate, reproducibly regenerate, or clear virtual-device configurations. Clearing devices preserves generated tasks and saved experiments.
- `GET /api/virtual-fog/observations` — list persisted OpenAQ readings available as real inputs.
- `GET /api/virtual-fog/tasks`, `POST /api/virtual-fog/tasks/generate`, and `DELETE /api/virtual-fog/tasks` — list, generate, or clear generated Virtual Fog Lab tasks. Task generation accepts `observations_per_task` (1–500; default 1) and includes only matching persisted OpenAQ records. Clearing tasks does not delete saved experiment reports or real sensor readings.
- `GET /api/virtual-fog/algorithms` — discover the existing scheduler IDs and display labels.
- `POST /api/virtual-fog/experiments` — run one or more existing algorithms on the same selected workload/devices for 1–10 repetitions; actual processing repetitions are bounded and execute computation without sleeps. `scheduling_mode: "adaptive"` selects a policy from the provided existing algorithms; `adaptive_objective` is `balanced`, `latency`, or `resource_utilization`. Optional `fault_injections` are supported only by the Python engine. `concurrent_tasks` controls measured parallel execution (1–20; default 1); resource overrides are explicit eligibility requirements, not measured consumption.
- `GET /api/virtual-fog/experiments`, `GET /api/virtual-fog/experiments/<id>`, and `GET /api/virtual-fog/experiments/<id>/results.csv` — browse dedicated virtual experiment reports, task-level eligibility/results, timing, resource observations, and CSV.
- `POST /api/virtual-fog/workloads/synthetic/preview` — preview deterministic task descriptors; topology-aware infeasible generation accepts either `selected_node_ids` or `ifogsim2_topology_id` and optional `infeasible_task_percentage` (0–100, default 15 when a topology is supplied).
- `POST /api/virtual-fog/benchmarks` — start an asynchronous suite with `engines` (`python`, `ifogsim2`, or both), existing `algorithms`, optional `include_adaptive` and `adaptive_objective`, optional Python-only `fault_injections` (paired scenarios, one scale profile only), `selected_node_ids`, `selected_task_ids` (required only for `openaq` mode), `workload_mode` (`openaq` by default, or `synthetic`), `synthetic_profile`, `infeasible_task_percentage` (synthetic mode; default 15), `device_count`, `task_count`, optional `scale_profiles` (up to 20 `{name, task_count, device_count}` entries), `workload_profile`, `repetitions`, and `random_seed`; requirements, concurrency, and iFogSim2 timeout are configurable.
- `GET /api/virtual-fog/benchmarks` and `GET /api/virtual-fog/benchmarks/<id>` — browse suite history and poll progress/status. `GET /api/virtual-fog/benchmarks/<id>/results` returns raw runs and canonical inputs; `/runs/<run-id>` returns an individual run. `/summary.csv` exports statistical summaries and `/runs.csv` exports individual results with metric units and provenance.

Virtual-only persistence uses additive migrations: version 6 created `virtual_fog_nodes`, `virtual_fog_tasks`, and `virtual_fog_experiments`; version 7 adds missing virtual metadata columns; version 8 adds the `virtual_fog_benchmarks` suite/progress/raw-run table. Existing virtual experiments and Demo/Real-World records are preserved.

## Windows local demonstration startup

For a Windows 10/11 demonstration machine, use the root launchers from an ordinary PowerShell session:

```powershell
.\check-fogflow.ps1
.\start-fogflow.ps1
.\stop-fogflow.ps1
```

Startup is interactive only for the explicit browser option:

```powershell
.\start-fogflow.ps1 -OpenBrowser
```

The launcher uses existing `backend\.venv`, `frontend\node_modules`, `backend\.env`,
SQLite migrations, and iFogSim2 build outputs. It does not install packages,
generate secrets, rebuild iFogSim2, reset the database, or start benchmarks.
See [WINDOWS_SETUP.md](./WINDOWS_SETUP.md) and
[WINDOWS_DEMO_GUIDE.md](./WINDOWS_DEMO_GUIDE.md).

Additional release documentation is organized in [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md), [docs/DEPLOYMENT.md](./docs/DEPLOYMENT.md), [docs/API.md](./docs/API.md), [docs/DEMONSTRATION.md](./docs/DEMONSTRATION.md), and [docs/RELEASE_NOTES.md](./docs/RELEASE_NOTES.md).

The SQLite database is created at `backend\instance\fogflow.sqlite3`. To change node capacities, rates, latency, availability, database path, or adaptive weights, pass `NODE_CONFIGS`, `DATABASE`, or `ADAPTIVE_WEIGHTS` in the Flask app configuration before creating the app.

## Database architecture, migrations, and retention

FogFlow uses one SQLite database file for the backend. Demo and Real-World data are isolated by separate tables and API/provider paths: Demo tasks are linked to `simulation_runs.run_id`; Real-World records carry `source_mode='real'` and use Real-World-only foreign keys. `app_settings.active_mode` stores the selected application mode; switching modes does not move or delete records.

| Table(s) | Purpose and retention |
| --- | --- |
| `simulation_runs`, `tasks`, `allocation_decisions`, `experiment_results` | Demo simulation, task, scheduler-decision, and experiment history. Tasks reference their run; decisions reference both run and task. Preserved by telemetry cleanup. |
| `benchmark_runs` | Demo benchmark configuration, progress, and results. Preserved by telemetry cleanup. |
| `real_benchmark_experiments` | Immutable snapshots and aggregate results for reports built from persisted terminal Real-World worker executions. |
| `virtual_fog_nodes`, `virtual_fog_tasks`, `virtual_fog_experiments` | Isolated virtual devices, tasks sourced from actual sensor observations, and `SIMULATED` experiment results. Never used for physical infrastructure or worker dispatch. |
| `app_settings`, `schema_migrations` | Application settings and additive migration ledger. |
| `real_sensor_locations`, `real_sensor_measurements` | Real sensor/station identity and provider readings, with source, units, source timestamp, ingestion timestamp, and `source_mode`. Cleanup can remove expired readings only when no Real-World task references them; station identities remain. |
| `real_tasks`, `real_scheduling_decisions`, `real_task_executions` | Real task submission, scheduling snapshot/explanation, and worker execution history. Foreign keys preserve relationships; cleanup never deletes these records. Execution records now also store `source_mode='real'`. |
| `real_compute_nodes`, `real_compute_node_metrics` | Registered Real-World infrastructure and its latest provider metrics (`prometheus` or local `windows_psutil`; one current metrics row per node, not an unbounded time series). |
| `real_network_measurements` | Timestamped Real-World connectivity and explicit bandwidth test results. Expired rows are subject to configured cleanup; scheduling decisions retain their own input-metrics snapshot. |
| `real_network_interface_samples` | Latest counters/rates per Real-World node and interface; upserted in place. |
| `real_workers` | Worker identity, token hash, latest resources, registration time, and latest heartbeat. Heartbeat history is not stored. |

`real_tasks` and Demo `tasks` represent separate workflows and are intentionally not duplicate tables. Likewise, infrastructure metrics and interface counters store only their latest sample; `real_network_measurements` and sensor readings retain measurement history. UTC timestamps are stored as ISO 8601 text. SQLite does not enforce that all timestamp strings are timezone-qualified; the application writes UTC values. Demo scheduler node IDs are not foreign keys because Demo nodes are configured in application state rather than a persistent node registry. Real-World task/node/worker/decision relationships are relationally constrained.

Schema initialization remains backward-compatible and additive. On startup, `SimulationDatabase` applies missing columns/indexes idempotently; the `schema_migrations` table records numbered migrations. Run the explicit migration command before deploying an upgrade: it creates and integrity-checks a SQLite backup first. Migration version 1 adds explicit execution provenance and history/retention indexes. Migration version 2 adds the Real-World benchmark report table. Migration version 3 adds the node metrics-provider column and index, defaulting existing nodes to `prometheus`. Migration version 4 ensures legacy infrastructure metrics include nullable container CPU/RAM columns; existing measurements are preserved. No table is dropped and no existing data is deleted. The command can be rerun safely.

```powershell
Set-Location backend
py manage_database.py status
py manage_database.py migrate
py manage_database.py backup --output .\instance\backups\manual-backup.sqlite3
```

Default configurable telemetry retention is 180 days for environmental sensor readings and 90 days for network measurements. Set a retention value to `0` to disable cleanup for that telemetry class. `TELEMETRY_CLEANUP_BATCH_SIZE` controls the default transaction batch size (500; allowed range 1–5000). These values apply only when the explicit cleanup command runs; no cleanup runs automatically in Flask requests or at startup. Cleanup creates and verifies a backup first, removes expired readings in short batches, preserves readings referenced by tasks, and never deletes task, scheduling-decision, execution, or Demo history.

```powershell
$env:REAL_SENSOR_RETENTION_DAYS = "180"
$env:REAL_NETWORK_RETENTION_DAYS = "90"
$env:TELEMETRY_CLEANUP_BATCH_SIZE = "500"
py manage_database.py cleanup
# One-off overrides:
py manage_database.py cleanup --sensor-days 365 --network-days 180 --batch-size 250
```

`cleanup` prints the backup path and deleted-row counts. If the backup fails, cleanup is not started. To recover, stop the backend and workers, preserve the current database, then use SQLite's online backup API to restore the verified backup to the database path (replace the example paths with the actual files):

```powershell
py -c "import sqlite3; src=sqlite3.connect(r'.\instance\backups\fogflow-YYYYMMDDTHHMMSSZ.sqlite3'); dst=sqlite3.connect(r'.\instance\fogflow.sqlite3'); src.backup(dst); print(dst.execute('PRAGMA integrity_check').fetchone()[0]); dst.close(); src.close()"
```

Rollback is a restore of the pre-migration backup; no down-migration drops columns or tables. Do not copy or replace a live database file while Flask is running. SQLite's backup API includes committed WAL data; the application uses WAL journaling, foreign-key enforcement, a 10-second busy timeout, and independent short-lived connections. WAL improves reader/writer coexistence but SQLite still serializes writers; run cleanup as a separate maintenance process and keep backups on reliable local storage. This deployment is a single-backend SQLite design, not a multi-writer distributed database.

For fault modeling, each initially online node has an independently seeded exponential uptime and repair schedule: mean uptime is 300 simulated seconds and mean repair time is 15 simulated seconds. An outage interrupts and fails the node's active task, takes the node out of scheduler eligibility, and allows queued work to resume after recovery. The assumptions provide repeatable behavior for simulation; they are not measured hardware reliability statistics.

## Benchmark and algorithm comparison

The **Experiments (Benchmarks)** and **Algorithm Comparison** sidebar items are functional. By default, a Demo benchmark runs the eight live schedulers from Groups 1 and 2 plus the Min-Min benchmark-only baseline (nine experiments). Users may select any supported subset and run 1–10 matched repetitions. Each repetition prepares one deterministic cyclic-template workload and replays the same task IDs, arrivals, priorities, deadlines, and specifications across the selected algorithms; every experiment receives a fresh copy of the configured node state and a shared seeded outage schedule for that repetition. Benchmark runs execute in a worker so the dashboard stays interactive; the regular live simulation is not paused, reset, or otherwise mutated.

The benchmark form defaults to 60 simulated seconds, a normal workload, all nine algorithms, and one repetition; durations are 15, 30, 60, 120, 300 (5 minutes), or 600 (10 minutes) seconds. Optional task requirements override CPU demand, data size, priority, and deadline for the generated workload; these remain simulation inputs, not measured task resource consumption. Workload profiles use the same deterministic arrival rates as the live simulator. Min-Min groups arrivals into one-simulated-second batches and repeatedly schedules the task-node pair with the smallest estimated completion time. The full workload, node configuration, failure assumptions and seeds, WSM weights, per-task outcomes, progress, status, and metrics are persisted in SQLite. A running benchmark can be cancelled; failed or cancelled runs are not presented as complete comparisons.

- `POST /api/benchmarks` — start with optional JSON `{"duration_seconds":60,"workload":"normal","algorithms":["round_robin","least_loaded"],"repeats":2,"task_requirements":{"cpu_demand":1.5,"data_size_mb":12,"priority":4,"deadline_seconds":20}}`; `algorithms` defaults to all supported Demo algorithms, `repeats` is 1–10, and task requirements are optional. Manual workload runs also accept `manual_tasks_per_minute` (1–10,000). Returns `202` and the benchmark ID. A second concurrent request returns `409`.
- `GET /api/benchmarks` — list saved run summaries.
- `GET /api/benchmarks/<benchmark_id>` — fetch status, current algorithm, progress, elapsed time, and completion count.
- `GET /api/benchmarks/<benchmark_id>/results` — fetch persisted metrics after all experiments configured for that benchmark complete. Saved runs retain their own algorithm order, so historical results remain compatible.
- `GET /api/benchmarks/<benchmark_id>/results.csv` — download the completed Demo result rows. CSV identifies `source_mode=demo` and `provenance=SIMULATED`.
- `POST /api/benchmarks/<benchmark_id>/cancel` — request safe cancellation of a running benchmark; accepts an empty body.

Benchmark result definitions use consistent units: response times are completion minus arrival for successfully completed tasks; throughput is completed tasks per configured simulated second; average node utilization is each node's task-processing seconds divided by experiment makespan, averaged across nodes; load imbalance is the population standard deviation of those node utilization percentages; failed tasks are interrupted by simulated node outages, while rejected tasks have no eligible node due to availability, capacity, or deadline constraints (the comparison's failure total includes both); deadline misses include deadline-based rejections and tardy completions; cloud offloading is cloud-assigned tasks divided by generated tasks; makespan ends at the last completion after the workload horizon. Scheduler overhead is benchmark-process wall-clock time around scheduler calls; it is not simulated task completion time. Configured network latency is an estimate; packet loss, bandwidth, and RAM utilization are not measured by the Demo benchmark and remain unavailable. Every Demo result is explicitly labeled simulated, including its task execution and infrastructure utilization.

Real-World reports are deliberately observational rather than live comparative benchmark runs: a user selects task IDs that already have terminal worker executions, and FogFlow snapshots their persisted scheduling decisions, actual execution duration/status, worker CPU/RAM observations, and available node/network input provenance. Creating a report never schedules or executes tasks. Algorithms are grouped only to summarize the selected observations; workloads and infrastructure conditions may differ, so the report must not be used to claim a controlled algorithm ranking. Missing and unverified measurements stay unavailable. Scheduling overhead is `NOT_RECORDED` in these records.

Real-World benchmark endpoints are available in Real-World Mode without operator authentication:

- `GET /api/real/benchmarks` — list saved observation reports.
- `POST /api/real/benchmarks` — snapshot terminal persisted executions with `{"name":"December observations","task_ids":["real-task-1","real-task-2"]}`. Returns `409` if any requested task lacks a terminal Real-World execution.
- `GET /api/real/benchmarks/<experiment_id>` — retrieve the saved input snapshot and results.
- `GET /api/real/benchmarks/<experiment_id>/results.csv` — export task-level execution observations; unavailable measurements are blank, not zero.

The Real-World dashboard includes experiment history and a task-level metric summary. The Demo comparison dashboard supports filtering by the configured algorithm subset and aggregates repeated results; it clearly labels simulated data and separates scheduler-call overhead from simulated completion time.

Ordinary automatic simulation generation and the **Add task manually** action on Overview remain separate from controlled benchmark inputs.

## Checks

```powershell
npm --prefix frontend run lint
npm --prefix frontend run build
Set-Location backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Phase 11: final system audit

### Architecture and technology stack

```text
React + TypeScript + Vite browser application
  └─ same-origin /api (production) or Vite proxy (development)
       └─ Flask API and persisted ModeManager
            ├─ Demo provider: SimulationEngine, existing scheduler registry,
            │  deterministic fault model, BenchmarkManager
            ├─ Real-World provider: OpenAQ / optional MQTT sensors,
            │  Prometheus infrastructure provider, explicit network monitor,
            │  network-aware scheduler, authenticated WorkerService
            └─ SQLite: additive migrations, Demo and Real-World records kept
               in separate tables/providers and guarded API paths

Native Python workers (Windows/Linux, psutil, allowlisted handlers)
  └─ HTTPS worker APIs: register, heartbeat, poll, start, report result

Linux deployment: Nginx/TLS -> one Gunicorn WSGI process -> local SQLite
Prometheus scrapes configured exporters over the private monitoring network.
```

The backend requires Python 3.10+ and uses Flask, Flask-Cors, SQLite, psutil,
and optional paho-mqtt; Gunicorn is included for non-Windows production hosts.
The frontend uses React, TypeScript, Vite, MapLibre, and Lucide. Linux deployment
uses the native systemd, Nginx, Gunicorn, Python, and Prometheus/exporter
components. Windows workers use Task Scheduler and psutil. Docker and Docker
Compose are not installed, required, or part of the current deployment.

### Phase implementation and validation status

Status labels: **IMPLEMENTED** means code/configuration exists; **AUTOMATED
TESTED** means an automated test covers the behavior; **LOCALLY VERIFIED**
means it was exercised in this workspace; **LIVE VERIFIED** means tested with
the actual external service or remote infrastructure; **PENDING** means that
verification or remediation remains outstanding. A mocked/controlled test is
not live validation.

| Phase | Current status |
| --- | --- |
| 0 — Repository architecture discovery | IMPLEMENTED — architecture and source/API/database inventory completed. |
| 1 — Demo simulator and scheduling foundation | IMPLEMENTED, AUTOMATED TESTED — simulator, eight shared scheduler implementations, dashboard and regression coverage. |
| 2 — Environmental sensors | IMPLEMENTED, AUTOMATED TESTED — OpenAQ and optional MQTT ingestion paths. LIVE VERIFIED: PENDING — no external credentials/provider session used in this audit. |
| 3 — Infrastructure telemetry | IMPLEMENTED, AUTOMATED TESTED — Prometheus Node Exporter/optional remote Windows Exporter mappings, local Windows psutil provider, per-interface counters, and freshness states. LOCALLY VERIFIED — a real local Windows psutil sample was LIVE with no Prometheus configuration. LIVE VERIFIED: PENDING — remote Prometheus/exporter integrations were not available. |
| 4 — Network measurement | IMPLEMENTED, AUTOMATED TESTED — explicit ping/iperf3 routes and stale/unknown handling. LIVE VERIFIED: PENDING — two-machine validation remains outstanding. |
| 5 — Network-aware scheduling | IMPLEMENTED, AUTOMATED TESTED — existing algorithms consume eligibility-filtered measured metrics and persist explanations. LIVE VERIFIED: PENDING. |
| 6 — Native distributed execution | IMPLEMENTED, AUTOMATED TESTED, LOCALLY VERIFIED — local worker registration, authenticated dispatch, handler execution and result persistence. LIVE VERIFIED: PENDING — no second machine was available. |
| 7 — Unified frontend | IMPLEMENTED, AUTOMATED TESTED — production TypeScript/Vite build passes; API/dashboard code is integrated. LOCALLY VERIFIED: build only; no interactive browser audit was performed. |
| 8 — Database and retention | IMPLEMENTED, AUTOMATED TESTED, LOCALLY VERIFIED — migration/cleanup tests use isolated databases; the installed database was checked read-only and migrations rerun on a temporary backup copy. |
| 9 — Native deployment | IMPLEMENTED — systemd, Nginx, Prometheus examples, Linux scripts and Windows Task Scheduler scripts are present. AUTOMATED TESTED: Windows PowerShell scripts parse. LIVE VERIFIED: PENDING — no Linux host, Nginx, systemd, Prometheus or remote worker was available. |
| 10 — Benchmarking | IMPLEMENTED, AUTOMATED TESTED — deterministic Demo comparison and persisted Real-World observation reports/CSV. LIVE VERIFIED: PENDING — no live worker dataset was used for a Real-World performance report. |
| 11 — Final audit | LOCALLY VERIFIED for tests/build/database checks listed below. One MEDIUM access-control finding was remediated and covered by an unauthenticated-request regression test; no CRITICAL/HIGH issue was verified. External/live validation remains pending. |

### Dashboard API security model

Dashboard operator-token authentication has been intentionally removed. The Flask development server
defaults to `127.0.0.1`; changing the bind host exposes full dashboard
administration to reachable clients and must be limited to a trusted private
network with firewall rules. This API must not be exposed to public networks.
Worker registration and per-worker bearer authentication remain enforced
independently.

Worker task execution is allowlisted and does not accept shell commands or
uploaded code. Workers are native processes, not OS sandboxes: handlers inherit
the worker account's operating-system permissions. The Linux unit uses a
dedicated unprivileged account, but the Windows installer currently registers
its Scheduled Task as `SYSTEM`; Windows least-privilege execution remains a
hardening item, and the worker must not be treated as isolated. Restrict
token/ledger files. Worker bearer tokens are stored as
hashes by the backend; removing a worker's registered node cascades its worker
record, but a separate token-revocation workflow is not provided. Configure
HTTPS for remote API traffic, keep Prometheus private, protect secrets through
environment/service files, and do not expose the Flask development server.

### Audit validation performed

- Backend: `python -m unittest discover -s tests` — **120 tests passed**
  against an isolated temporary SQLite database.
  Tests cover Demo scheduling/benchmark behavior, mode isolation, provider
  failures, stale/missing telemetry, Real-World scheduling, worker auth and
  lifecycle, execution persistence, migration reruns, retention and backup
  behavior.
- Frontend: `npm --prefix frontend run build` — **passed**. Vite reports a
  large MapLibre JavaScript chunk; this is a performance warning, not a build
  failure.
- Frontend: `npm --prefix frontend run lint` — **passed** with one existing
  Fast Refresh warning in `frontend/src/components/ui/map.tsx`.
- Python syntax checks and `git diff --check` — **passed**.
- Installed SQLite database (`backend\instance\fogflow.sqlite3`, approximately
  478 MB) was checked read-only during the Phase 11 audit: `PRAGMA
  integrity_check` returned `ok` and `PRAGMA foreign_key_check` returned zero
  violations. A later read-only check confirmed migration versions 1–3,
  `metrics_provider`, and the additive provider index; no destructive migration
  or cleanup was run. A temporary SQLite database is used for the backend suite
  and migration preservation/rerun tests.
- Local Windows psutil provider: **LOCALLY VERIFIED** against actual host
  psutil readings with Prometheus unconfigured; six network interfaces were
  sampled, and CPU, memory, disk, `LIVE` status, and `windows_psutil`
  provenance were verified. This does not verify remote Windows/Linux nodes.
- All four Windows deployment PowerShell scripts passed PowerShell parser
  checks. Linux shell scripts, Nginx, and Prometheus configuration were
  inspected statically. Linux shell execution/parsing was unavailable because
  this Windows host has no configured WSL distribution.
- No live OpenAQ/MQTT, Prometheus, Node Exporter, Windows Exporter, remote
  network, second worker machine, production HTTPS endpoint, Linux service, or
  browser-driven dashboard session was available. No live infrastructure
  result is claimed.

### Outstanding validation checklist

- [ ] Verify configured sensor ingestion with valid external credentials and
  provider data.
- [ ] Verify Prometheus scraping and node freshness against Linux and Windows
  exporters on actual hosts.
- [ ] Complete Phase 4 two-machine ping/bandwidth validation and Phase 5 live
  scheduling using fresh telemetry.
- [ ] Install and validate the central Linux service, HTTPS proxy and native
  Linux worker; validate a remote Windows worker and recovery behavior.
- [ ] Perform an interactive browser test of mode switching, dashboards,
  authentication errors, execution views and protected CSV export.
- [ ] Create a Real-World benchmark report only after actual terminal worker
  executions exist; do not infer controlled algorithm rankings from
  observational results.

The successful automated checks do not establish production readiness. Live
deployment, external integrations, and remote execution remain outstanding.
