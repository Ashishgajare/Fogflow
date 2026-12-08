# FogFlow API Notes

## Health and diagnostics

- `GET /api/health` — process reachability; intentionally stable and secret-free.
- `GET /api/status` — database, Java adapter, worker, benchmark, mode, and
  OpenAQ configuration diagnostics. This is not proof that external services
  are physically reachable.

Both endpoints should remain reachable from the configured private network.

## Existing API families

- `/api/mode*` — select Demo or Real-World Mode.
- `/api/nodes`, `/api/tasks`, `/api/metrics`, `/api/simulation*`,
  `/api/benchmarks*` — Demo Mode.
- `/api/real/*` — Real-World measurements, nodes, scheduling, workers,
  executions, and reports.
- `/api/virtual-fog/*` — persistent Virtual Fog Lab nodes, tasks, experiments,
  benchmark suites, and CSV exports.

Request and response schemas are implemented and validated by the Flask route
handlers. Provider and simulation errors use structured JSON where available.
No public operator token or session authentication is introduced by FogFlow.
Restrict unauthenticated dashboard APIs with the deployment network and/or a
separate access-control proxy.

## Worker authentication

Worker registration requires `FOGFLOW_WORKER_REGISTRATION_TOKEN` once. Worker
heartbeats and task endpoints use an individual bearer credential. Worker
credentials are not logged or returned after initial registration.
