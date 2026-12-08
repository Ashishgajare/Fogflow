# FogFlow Architecture

FogFlow separates simulation, real infrastructure telemetry, worker execution,
and external service integration.

```text
React + TypeScript
        |
        v
Flask API / Gunicorn
  |       |       |
  |       |       +--> SQLite
  |       |
  |       +--> Python schedulers / Virtual Fog Lab
  |                       |
  |                       +--> iFogSim2 Java process (placement-only)
  |
  +--> Demo simulation provider
  |
  +--> Real-World provider
             |       |
             |       +--> OpenAQ
             |       +--> Prometheus / Windows psutil
             |       +--> measured network probes
             |
             +--> authenticated native workers
```

## Trust and measurement boundaries

- Demo Mode is simulation-only.
- Virtual devices and synthetic workloads are not physical infrastructure.
- OpenAQ readings are real environmental observations; task execution remains simulated.
- iFogSim2 timing, energy, network usage, and admission are simulator outputs.
- Python handler timing and scheduling overhead are host-side measurements.
- Real-World scheduling uses fresh telemetry and an authenticated worker.
- Adaptive orchestration is a deterministic policy over existing scheduler outputs.

## Persistence

SQLite stores application state and history. Schema migrations are additive and
preserve existing records. A persistent, local volume or directory is required
for production. Do not use network filesystem storage for SQLite.

## Processes

- Flask/Gunicorn serves APIs and starts benchmark workers.
- The iFogSim2 adapter is a bounded Java subprocess; it is not rebuilt per run.
- Native workers execute only allowlisted task handlers.
- Vite serves development assets; production assets can be served by Nginx.
