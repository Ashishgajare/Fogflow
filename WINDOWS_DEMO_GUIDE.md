# FogFlow College Demonstration Guide

This sequence uses saved sensor observations and existing simulation engines.
Starting FogFlow does not automatically create experiments or run tasks.

## Prerequisites

- Windows PowerShell, Python/backend dependencies, and Node.js/frontend
  dependencies installed as described in [WINDOWS_SETUP.md](./WINDOWS_SETUP.md).
- Java 21 available when demonstrating iFogSim2.
- A local FogFlow database with persisted OpenAQ observations and virtual tasks
  for the no-network simulation path. Live OpenAQ refresh requires internet;
  synthetic workloads are not sensor observations.
- A physical worker is optional. Do not register a fake worker or claim a
  simulated result is physical execution.

Build and verify the Java adapter before the demonstration:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\ifogsim2\fogflow-adapter\test.ps1
```

The adapter must report the pinned upstream revision and pass its Java and
process tests. The Python Simulator remains the default simulation engine.

## Start and verify

```powershell
.\check-fogflow.ps1
.\start-fogflow.ps1 -OpenBrowser
.\check-fogflow.ps1
```

The second diagnostics run should show the backend and frontend listening. Also
verify:

- Dashboard: `http://127.0.0.1:5173`
- Health: `http://127.0.0.1:5000/api/health` returns `{"status":"ok"}`.
- Status: `http://127.0.0.1:5000/api/status` reports the database and available
  simulation engines.

## Demonstration sequence

### 1. Python Simulator

In the sidebar, open **Simulation Lab → Python Simulator**.

1. **Topology**: inspect or create the virtual fog devices; these are simulated
   devices, not physical workers.
2. **Workload Designer**: use **OpenAQ observations** when persisted records are
   available. The preview shows the observation value, unit, and source. If
   using **Synthetic (not sensor data)**, state clearly that the workload is
   synthetic.
3. **Scheduling**: show the existing Round Robin, Weighted Round Robin, Least
   Loaded, WSM / Adaptive Fog-Cloud, Fuzzy, TOPSIS, ACO, and PSO policies.
4. **Execution**: select policies and run the Python experiment.
5. **Results** and **History**: show persisted placements, accepted/completed/
   rejected task counts, and host-side scheduling/processing measurements.
   Do not present host processing time as simulated execution time.
6. **Benchmarks**: start a matched benchmark using one workload and topology.
   Explain that only recorded, available metrics are compared; missing metrics
   are not zero.

### 2. iFogSim2 Simulator

In the sidebar, open **iFogSim2 Simulator**. Keep it separate from the Python
Simulator.

1. In **Topology**, load or create a schema-valid topology and save it.
2. In **Application / Tasks**, select persisted OpenAQ-derived tasks, or choose
   an explicitly labeled synthetic workload.
3. In **Simulation Configuration**, select a FogFlow scheduling policy.
4. In **Execution**, run the Java simulation and inspect **Results** and
   **History**.

The FogFlow Python scheduler supplies placements; the Java adapter runs
iFogSim2 and verifies those placements. iFogSim2 does not independently
implement FogFlow's eight policies. Report simulated timing, network, energy,
and cost only when the result marks them available. Java process duration and
scheduler overhead are separate host measurements. A Java failure is a failed
run; it does not fall back to Python.

### 3. Experiment Studio

Open **Experiment Studio** and demonstrate its views:

- **Overview** and **Experiments**: recorded counts, engine labels, search, and
  engine/algorithm/status filters.
- **Results**: inspect persisted outcomes, placements, events, metric units,
  availability, and provenance.
- **Algorithm Comparisons** and **Benchmarks**: compare recorded runs within
  compatible engine/workload groups. Do not rank Python host timings against
  iFogSim2 simulated timing.
- **History**: inspect historical records without changing them.
- **Reproducibility & Reports**: show the saved inputs and whether they are
  complete or partial; use the JSON report and CSV downloads where available.

### 4. Real-World Infrastructure

Open **Real-World Infrastructure** and distinguish physical monitoring from
both simulation engines. Show **Live Overview**, **Physical Workers**,
**Network Monitoring**, **Real-World Scheduling**, **Infrastructure Topology**,
and **Monitoring History**. Show only registered workers and measured links.
If there is no online worker or verified network measurement, say so; do not
present virtual devices or simulated links as physical.

Environmental Sensors remains available in the sidebar. A live external sensor
refresh can require network access; the core saved-workload simulations do not.

**Validation-time status on this machine:** one registered physical worker was
offline and no verified network links were available. Check the current page
before the demo; remote-worker execution was not validated.

## Optional Demo Mode

Demo Mode remains separate from Python Virtual Fog Lab, iFogSim2, and
Real-World Infrastructure. If shown, identify its outputs as demo/simulated
data and do not mix them with persisted experiment or physical-worker records.

## Stop

```powershell
.\stop-fogflow.ps1
.\check-fogflow.ps1
```

The launcher stops only the backend and frontend processes it tracks. A native
worker service, if installed separately, must be stopped using its own
documented worker commands.
