# Production Deployment Guide

FogFlow does not require a specific cloud provider. The repository's maintained
deployment path is native Linux plus Nginx and Gunicorn.

## Backend requirements

- Python 3.10 or newer
- Java 21 or newer only when iFogSim2 is enabled
- A persistent local SQLite directory
- TLS termination for remote access
- A private-network firewall or access gateway

Install backend dependencies:

```bash
cd backend
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Copy `backend/.env.example` or `deploy/linux/fogflow.env.example` to a protected
environment file. Replace placeholders; never commit credentials.

Use `/api/health` for process reachability and `/api/status` for component
diagnostics. `/api/status` is diagnostic and must not expose secrets.

## Linux systemd

The maintained unit is `deploy/linux/fogflow.service`. It:

- runs one Gunicorn process and four threads
- binds only to loopback
- writes SQLite only under `/var/lib/fogflow`
- uses `NoNewPrivileges`, private temporary storage, and restricted filesystem paths

The Nginx example serves the React `frontend/dist` build and proxies `/api/`
to loopback port 8000. Configure the real certificate, hostname, and private
network allow-list before use.

## Frontend

```bash
cd frontend
npm ci
npm run build
```

Deploy `frontend/dist` under Nginx or the same trusted static host. Production
uses same-origin `/api` paths by default. Set `VITE_API_BASE_URL` only for an
explicit separate development or frontend origin.

## iFogSim2

Build once:

```powershell
.\ifogsim2\fogflow-adapter\build.ps1
.\ifogsim2\fogflow-adapter\test.ps1
```

Java 21, the pinned upstream revision
`5f68d3947e450d8d2b4af42670be819206be68c9`, and the adapter build are required.
The pinned revision is not changed by deployment configuration.

## Database

SQLite migrations run additively during database initialization. Before upgrade:

1. stop the service
2. use `python manage_database.py backup`
3. verify the backup
4. start the upgraded backend

Do not run migrations against an NFS/network filesystem.

## Security

- Keep Flask behind TLS and private network restrictions.
- Configure CORS with `FOGFLOW_CORS_ORIGINS`.
- Keep `FOGFLOW_WORKER_REGISTRATION_TOKEN` private and remove it after enrollment.
- Use the existing per-worker bearer credentials.
- Do not expose the dashboard API publicly without an external access control layer.
- Restrict Nginx, Prometheus, OpenAQ credentials, and worker state file permissions.
