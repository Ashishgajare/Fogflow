# FogFlow iFogSim2 adapter

This standalone Java process runs a FogFlow-provided task placement plan through
the official iFogSim2 source pinned at
`5f68d3947e450d8d2b4af42670be819206be68c9`. It does not replace FogFlow's
Python simulator, select placements, or implement any scheduling algorithm.
The `scheduling_algorithm` field identifies which existing FogFlow policy
produced each supplied placement; Java verifies that iFogSim2 instantiated the
task module on that selected device.

The Java process remains a separate simulation component; the Flask bridge,
Virtual Fog Lab UI, and persistence are implemented by FogFlow outside this
adapter. It does not retrieve OpenAQ data or interact with Demo Mode,
Real-World Mode, or physical workers. OpenAQ observation fields must be supplied
by the caller when `workload_mode` is `openaq`; synthetic descriptors are
accepted only in the explicitly selected synthetic mode. The checked-in
example is explicitly test fixture data, not a real observation.

## Requirements and execution

- Java/Javac 21 or later
- Python 3 for the process-level tests
- The parent `ifogsim2\src\` and `ifogsim2\jars\` directories from the pinned
  upstream checkout

From the FogFlow repository root, build and run the test suite:

```powershell
.\ifogsim2\fogflow-adapter\build.ps1
.\ifogsim2\fogflow-adapter\test.ps1
```

Provide one UTF-8 JSON request on stdin. The adapter writes exactly one JSON
response line to stdout. iFogSim2 diagnostic output is redirected to stderr.
For example:

```powershell
$adapter = '.\ifogsim2\fogflow-adapter'
$root = '.\ifogsim2'
$classpath = "$adapter\build;$root\jars\*;$root\jars\commons-math3-3.5\*"
Get-Content "$adapter\examples\minimal-experiment.json" -Raw |
    java -cp $classpath com.fogflow.ifogsim.adapter.Main
```

Exit codes are `0` for an executed simulation (even if individual tasks are
rejected or time out), `2` for invalid input, and `1` for an internal simulation
failure. Error responses retain the same JSON envelope and contain an `errors`
array.

## Request contract (schema version 1.0)

The parser rejects unknown fields and requires:

- `schema_version`, `experiment_id`, `random_seed`, and `engine` (`ifogsim2`)
- Optional `workload_mode` (`openaq`, the default, or `synthetic`)
- `simulation_timeout_seconds`, a whole number of seconds (default 2,000)
- `devices`: 1–100 unique devices, exactly one `cloud` root and the rest `edge`
- `network_topology`: a connected parent-child tree with one shared bandwidth
  per source device, consistent with iFogSim2's device link model
- `tasks`: 1–100 tasks with a sensor gateway, resource requirements, and
  tuple/work sizes. In `openaq` mode, each task also requires an observation ID,
  source, value, unit, and ISO-8601 timestamp. In `synthetic` mode, tasks must
  instead contain an explicit `SYNTHETIC` workload descriptor with
  `UNCALIBRATED` status and `sensor_observation_included: false`; observation
  fields are rejected, not defaulted or fabricated.
- `placement_plan`: exactly one selected device and existing-policy identifier
  (`round_robin`, `weighted_round_robin`, `least_loaded`,
  `adaptive_fog_cloud`, `fuzzy_logic`, `topsis`, `ant_colony`, or
  `particle_swarm`) for each task

Every device needs `cpu_cores`, `ram_mb`, `storage_mb`, `mips_per_core`,
`uplink_bandwidth`, `downlink_bandwidth`, `processing_rate`, and
`power_model_parameters` (`busy_watts`, `idle_watts`). The processing rate is
passed to iFogSim2 as its per-MIPS cost rate; it is not a measured price.

CPU conversion is explicit: `cpu_requirement` is in cores, and the task module
is provisioned `ceil(cpu_requirement * mips_per_core)` MIPS. Device
`mips_per_core` is rounded to a whole MIPS. This adapter currently models each
task module as one processing element and rejects task CPU requirements above
one core. CPU, RAM, and storage reservations are admitted in request order;
oversubscribed tasks are reported as `REJECTED` with a reason.

The request's `random_seed` is retained as experiment metadata. The current
one-shot sensor and simulation model use no stochastic workloads, so the seed
does not alter scheduling or execution behavior.

FogFlow's benchmark generator creates synthetic task resource envelopes
deterministically from the configured seed. The available profiles
(`balanced`, `traffic_monitoring`, `healthcare_monitoring`, and `industrial_iot`)
are uncalibrated simulation inputs only; their names do not assert that they
represent validated domain workloads. A workload is not an OpenAQ reading, and
the adapter does not store it in sensor-observation persistence.

## Units and result provenance

- Network latency is supplied in milliseconds and converted to CloudSim seconds.
- Link bandwidth is supplied in Mbps and converted to bytes per CloudSim second.
- Task `network_payload_mb` is converted to tuple bytes (MiB, 1,048,576 bytes).
- `network_usage_byte_seconds` is the raw iFogSim2
  `NetworkUsageMonitor` accumulator, not transferred megabytes.
- Energy, loop delay, task CPU time, makespan, and configured execution cost are
  simulator outputs, never host measurements. The adapter does not report host
  processing time as simulation time.
- Per-device energy uses iFogSim2's configured power model and its latest
  utilization value. Upstream accumulates
  `(current_time - last_utilization_update_time) * power_model(last_utilization)`,
  then refreshes utilization from allocated VM MIPS divided by host total MIPS.
  At shutdown, the adapter adds the still-open interval through the actual
  CloudSim end time using that same power model and held utilization. The
  previous update timestamp is advanced to the end, so the interval is not
  counted again. This applies each device's own power model and includes idle
  power. A device with no samples and no allocated modules uses iFogSim2's
  initialized zero-utilization idle state; if modules exist but utilization
  was never sampled, its energy and the aggregate are marked incomplete.
- `metric_availability.simulated_energy_joules.status` is `COMPLETE` only when
  every device's energy window reaches the actual simulation end and the
  aggregate is finite. It is `INCOMPLETE` when any device interval cannot be
  verified, and `UNAVAILABLE` when the simulation did not run. The measurement
  window and per-device final-interval inputs/results are included in the JSON
  response for auditability.
- Metrics without a finite measured value are JSON `null`; their
  `metric_availability` entry marks them unavailable and supplies the unit and
  reason. The serializer also converts nested NaN and infinity values to `null`.
- Task observation values and provenance are copied into the input tuple and
  response. iFogSim2 models execution and network behavior; it does not generate
  or validate environmental measurements.

## FogFlow application integration

The adapter remains a standalone Java simulation process with the JSON contract
described above. Flask integration lives in
`backend\simulation\ifogsim2_engine.py`; the Virtual Fog Lab can select this
engine while keeping Python as its default. Flask reuses its existing scheduler
to supply placements, and Java simulates those placements without implementing
the scheduling policies or invoking Python task handlers. Adapter acceptance
uses request-order CPU/RAM/storage reservations and can differ from the
Python engine's per-batch reservation/release behavior.

The bridge maps CPU cores to MIPS with an explicit configured conversion and
models a temporary cloud root when selected virtual nodes contain no cloud.
Sensor gateway assignments and links are modeled assumptions, not physical
measurements. OpenAQ readings remain caller-provided sensor inputs; task work
lengths are uncalibrated simulation inputs. The result distinguishes simulated
metrics from host-side Java process duration and preserves unavailable values
as null with metric availability metadata.
