# Reproducible FogFlow Demonstration

Use this scenario only after confirming that the backend, frontend, and optional
iFogSim2 adapter are available.

## 1. OpenAQ or synthetic input

For real environmental input, refresh OpenAQ in Environmental Sensors and
generate tasks from persisted measurements. Do not proceed if no observations
are stored. For a documented synthetic run, select the `synthetic` benchmark
mode and one named profile; synthetic descriptors must remain labeled
`SYNTHETIC` and contain no observation values.

## 2. Devices

Generate heterogeneous virtual devices. Include edge and cloud nodes when
possible. The iFogSim2 bridge may add a temporary simulated cloud root for an
edge-only topology.

## 3. Scheduling

Run the eight existing algorithms with the same tasks and initial device state.
Then run adaptive orchestration with one objective: `balanced`, `latency`, or
`resource_utilization`.

## 4. Engines

Run a Python experiment first. Separately run iFogSim2 with the same placement
inputs. Do not compare Python handler duration directly with iFogSim2 simulated
makespan.

## 5. Benchmarking

Use one scale profile initially. Repeating at 1–3 repetitions is sufficient for
a short demonstration. Add a Python-only controlled outage only when a task
batch boundary and online device are available.

## 6. Results

Report only supported metrics and available statuses. OpenAQ values remain real
sensor observations; placement, execution, energy, network usage, and timing
outputs remain simulation outputs unless explicitly measured by the real worker
system.

## Recovery

- Missing Java: retry Python mode; iFogSim2 will not silently fall back.
- Missing OpenAQ data: use synthetic mode or refresh persisted observations.
- Missing worker: Real-World scheduling remains rejected until a fresh worker
  heartbeat and eligible telemetry are available.
- Benchmark failed run: preserve it as a failed run and correct the configuration;
  do not substitute zero for unavailable metrics.
