# FogFlow Windows 10/11 Setup

Run all commands from the FogFlow repository root in PowerShell.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer
- Node.js and npm
- Java 21 or newer for iFogSim2 only
- Python virtual environment and frontend dependencies
- No Docker or paid cloud service

## First-time setup

The launcher does not install dependencies. Prepare them explicitly:

```powershell
py -3 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
npm --prefix frontend ci

Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
notepad backend\.env
```

Do not commit `backend\.env` or `frontend\.env.local`. The local demonstration
defaults use:

- Backend: `http://127.0.0.1:5000`
- Frontend: `http://127.0.0.1:5173`
- SQLite: `backend\instance\fogflow.sqlite3`

Backend environment placeholders are in `backend\.env.example`. OpenAQ is
optional. If `OPENAQ_API_KEY` is left blank, the OpenAQ feature remains
unconfigured; Virtual Fog Lab synthetic mode remains available.

## Java adapter

Java 21+ is required only for iFogSim2. The pinned upstream revision is
`5f68d3947e450d8d2b4af42670be819206be68c9`. Build once explicitly:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\ifogsim2\fogflow-adapter\build.ps1
```

Run adapter tests explicitly:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\ifogsim2\fogflow-adapter\test.ps1
```

Startup verifies an existing build but does not rebuild adapter sources.

## Diagnose

```powershell
.\check-fogflow.ps1
```

The report uses:

- `PASS`: dependency or service verified
- `WARNING`: optional or currently unavailable component
- `FAIL`: a requirement blocking normal startup

## Start

```powershell
.\start-fogflow.ps1
```

Optional browser launch:

```powershell
.\start-fogflow.ps1 -OpenBrowser
```

The launcher creates `logs\startup.log`, `logs\backend.log`, and
`logs\frontend.log`. It initializes the existing SQLite database through
`backend\manage_database.py migrate`, waits for backend and frontend readiness,
prints URLs, and refuses duplicate tracked instances.

Custom loopback ports:

```powershell
.\start-fogflow.ps1 -BackendPort 5050 -FrontendPort 5174
```

## Stop

```powershell
.\stop-fogflow.ps1
```

Only processes started by the tracked launch state are stopped. Unrelated
Python, Node, Java, and worker processes are not terminated.

## Troubleshooting

### Python dependency failure

Create or refresh the existing virtual environment:

```powershell
py -3 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

### npm dependency failure

```powershell
npm --prefix frontend ci
```

Do not run a package upgrade as part of startup.

### Java adapter failure

- Verify Java 21+: `java -version`
- Verify javac: `javac -version`
- Build explicitly with the command above.
- Re-run adapter tests.
- iFogSim2 must not silently fall back to Python.

### Port conflict

Run `.\check-fogflow.ps1`. If port 5000 or 5173 is occupied by an unrelated
service, choose alternate ports or stop the unrelated service. The launcher does
not use broad process-kill commands.

### Database error

Check `backend\instance` permissions and SQLite integrity:

```powershell
backend\.venv\Scripts\python.exe backend\manage_database.py status
```

If the database is configured with `FOGFLOW_DATABASE`, status and migration
commands must use that path with `--database`.

### OpenAQ failure

Confirm internet access and set `OPENAQ_API_KEY` in `backend\.env`.
OpenAQ failure must not fabricate observations. Synthetic workloads remain
available and must remain explicitly labeled.

### Worker failure

Use the existing Windows installer and troubleshooting scripts:

```powershell
.\deploy\windows\install-worker.ps1
.\deploy\windows\troubleshoot-worker.ps1
.\deploy\windows\stop-worker.ps1
```
