# FogFlow College Demonstration Guide

This guide uses only existing FogFlow functionality. It does not execute tasks
automatically at startup.

## Starting

1. Run `.\check-fogflow.ps1`.
2. Resolve `FAIL` items before demonstration.
3. Run `.\start-fogflow.ps1 -OpenBrowser`.
4. Verify the Dashboard reports connected.
5. Verify:
   - Dashboard: `http://127.0.0.1:5173`
   - Health: `http://127.0.0.1:5000/api/health`
   - Status: `http://127.0.0.1:5000/api/status`

## Recommended sequence

### 1. Demo Mode

Switch to Demo Mode in the dashboard. Demonstrate one controlled simulator
workload and explain that node states and task execution are simulated.

### 2. Virtual Fog Lab

Open the Virtual Fog Lab. Generate heterogeneous virtual devices, then generate
tasks.

Use persisted OpenAQ observations when internet and a valid `OPENAQ_API_KEY`
are available. Otherwise use the explicitly labeled synthetic workload mode.
Do not claim synthetic tasks are environmental observations.

### 3. Scheduling

Demonstrate the eight existing scheduler choices:

- Round Robin
- Weighted Round Robin
- Least Loaded
- Adaptive Fog-Cloud / WSM
- Fuzzy
- TOPSIS
- ACO
- PSO

Then demonstrate adaptive orchestration. It evaluates existing policy plans and
persists the selected concrete policy; it is not a learned forecast.

### 4. iFogSim2

Select iFogSim2 only after the Java adapter is built and verified. It receives
FogFlow placements and simulates them in Java. iFogSim2 failures are shown as
failed runs and must not silently fall back to Python.

Timing, energy, network usage, loop delay, makespan, and admission are simulator
outputs. Java process duration is a separate host measurement.

### 5. Benchmarks

Use one scale profile for the main demonstration. Run repeated matched
comparisons with the same canonical workload and initial device configuration.
Explain identical placement plans when algorithms legitimately produce them.
Use the failed-run counts and metric availability fields instead of treating
missing metrics as zero.

### 6. Controlled fault scenario

Use the Virtual Fog fault controls with an online device and a task-batch
boundary. The outage is simulation-only. Started work is not replayed.

Do not present a controlled virtual outage as an observed physical failure.

### 7. Real-World Mode

Switch to Real-World Mode. Real-World scheduling requires:

- Fresh registered node telemetry
- An authenticated worker with a fresh heartbeat
- Verified network eligibility where inter-node transfer is required

No worker should be required for the simulation portions. If no worker is
available, show that nodes or tasks remain unavailable/rejected rather than
fabricating physical execution.

The existing Windows worker installer is optional:

```powershell
.\deploy\windows\install-worker.ps1
.\deploy\windows\troubleshoot-worker.ps1
.\deploy\windows\stop-worker.ps1
```

## Stopping

```powershell
.\stop-fogflow.ps1
```

This stops only the backend and frontend processes tracked by the launcher.
Use the separate worker installer commands to stop any native worker service.
