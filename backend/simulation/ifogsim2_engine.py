import copy
import hashlib
import json
import math
import os
import shutil
import statistics
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulation.scheduler import ALGORITHM_LABELS


PINNED_IFOGSIM2_REVISION = "5f68d3947e450d8d2b4af42670be819206be68c9"
ADAPTER_MAIN_CLASS = "com.fogflow.ifogsim.adapter.Main"
ADMISSION_MODEL = (
    "FOGFLOW scheduler applies its existing per-batch eligibility and reservation "
    "rules; iFogSim2 then admits submitted tasks in request order against adapter "
    "CPU, RAM, and storage reservations for that simulation run."
)
PLACEMENT_SOURCE = "FOGFLOW_PYTHON_SCHEDULER"
TOPOLOGY_SOURCE = "MODELED_SIMULATED_TOPOLOGY"
WORKLOAD_CALIBRATION = "UNCALIBRATED_SIMULATION_INPUT"


class IFogSim2ExecutionError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 503,
        process_duration_ms: float | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.process_duration_ms = process_duration_ms


class IFogSim2Runner:
    def __init__(
        self,
        *,
        repository_root: Path,
        java_executable: str,
        process_timeout_seconds: int,
        simulation_timeout_seconds: int,
        mips_per_core: int,
        busy_watts_per_core: float,
        idle_watts_per_core: float,
        processing_rate: float,
        logger: Any,
    ):
        self.repository_root = repository_root.resolve()
        self.adapter_root = self.repository_root / "ifogsim2" / "fogflow-adapter"
        self.ifogsim_root = self.repository_root / "ifogsim2"
        self.java_executable = java_executable
        self.process_timeout_seconds = process_timeout_seconds
        self.simulation_timeout_seconds = simulation_timeout_seconds
        self.mips_per_core = mips_per_core
        self.busy_watts_per_core = busy_watts_per_core
        self.idle_watts_per_core = idle_watts_per_core
        self.processing_rate = processing_rate
        self.logger = logger
        self._verified_runtime: tuple[str, str] | None = None

    def verify_ready(self) -> tuple[str, str]:
        if self._verified_runtime is not None:
            return self._verified_runtime
        java = shutil.which(self.java_executable)
        if java is None and Path(self.java_executable).is_file():
            java = str(Path(self.java_executable).resolve())
        if java is None:
            self.logger.error(
                "Configured Java executable %r was not found.",
                self.java_executable,
            )
            raise IFogSim2ExecutionError(
                "JAVA_NOT_FOUND",
                "The configured Java executable is unavailable.",
            )

        build_root = self.adapter_root / "build"
        main_class = build_root / "com" / "fogflow" / "ifogsim" / "adapter" / "Main.class"
        jars_root = self.ifogsim_root / "jars"
        commons_root = jars_root / "commons-math3-3.5"
        if not main_class.is_file() or not jars_root.is_dir() or not commons_root.is_dir():
            self.logger.error(
                "iFogSim2 adapter build or dependency directories are missing under %s.",
                self.adapter_root,
            )
            raise IFogSim2ExecutionError(
                "ADAPTER_NOT_BUILT",
                "The iFogSim2 adapter build is missing. Build the pinned adapter before selecting this engine.",
            )

        try:
            revision = subprocess.run(
                ["git", "-C", str(self.ifogsim_root), "rev-parse", "HEAD"],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.logger.exception("Unable to verify the iFogSim2 source revision.")
            raise IFogSim2ExecutionError(
                "REVISION_UNVERIFIED",
                "The pinned iFogSim2 source revision could not be verified.",
            ) from exc
        if revision.returncode != 0 or revision.stdout.strip() != PINNED_IFOGSIM2_REVISION:
            self.logger.error(
                "Refusing iFogSim2 execution: expected revision %s, got %r (%s)",
                PINNED_IFOGSIM2_REVISION,
                revision.stdout.strip(),
                revision.stderr.strip(),
            )
            raise IFogSim2ExecutionError(
                "REVISION_MISMATCH",
                "The iFogSim2 source is not at the required pinned revision.",
            )

        classpath = os.pathsep.join(
            (
                str(build_root),
                str(jars_root / "*"),
                str(commons_root / "*"),
            )
        )
        self._verified_runtime = (java, classpath)
        return self._verified_runtime

    def run(
        self,
        request: dict[str, Any],
        expected_placements: dict[str, dict[str, str]],
    ) -> tuple[dict[str, Any], float]:
        java, classpath = self.verify_ready()
        command = [
            java,
            "-Dfile.encoding=UTF-8",
            "-Dstdout.encoding=UTF-8",
            "-Dstderr.encoding=UTF-8",
            "-cp",
            classpath,
            ADAPTER_MAIN_CLASS,
        ]
        encoded_request = json.dumps(
            request, allow_nan=False, separators=(",", ":"), ensure_ascii=False
        )
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command,
                input=encoded_request,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=self.repository_root,
                timeout=self.process_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            process_duration_ms = (time.perf_counter() - started) * 1000
            self.logger.error(
                "iFogSim2 process timed out after %s seconds; stderr=%r",
                self.process_timeout_seconds,
                _decode_process_output(exc.stderr),
            )
            raise IFogSim2ExecutionError(
                "SIMULATION_TIMEOUT",
                "The iFogSim2 simulation exceeded the configured process timeout.",
                504,
                process_duration_ms,
            ) from exc
        except OSError as exc:
            self.logger.exception("Unable to start the iFogSim2 process.")
            raise IFogSim2ExecutionError(
                "JAVA_START_FAILED",
                "The iFogSim2 process could not be started.",
            ) from exc
        process_duration_ms = (time.perf_counter() - started) * 1000

        try:
            response = json.loads(
                completed.stdout,
                parse_constant=lambda value: (_ for _ in ()).throw(
                    ValueError(f"Invalid JSON constant: {value}")
                ),
            )
        except (json.JSONDecodeError, ValueError) as exc:
            self.logger.error(
                "iFogSim2 returned invalid JSON; exit=%s stdout=%r stderr=%r",
                completed.returncode,
                completed.stdout[:8000],
                completed.stderr[:8000],
            )
            raise IFogSim2ExecutionError(
                "INVALID_ADAPTER_OUTPUT",
                "The iFogSim2 adapter returned an invalid response.",
                502,
            ) from exc

        if completed.returncode != 0:
            self.logger.error(
                "iFogSim2 returned exit code %s; response=%r stderr=%r",
                completed.returncode,
                response,
                completed.stderr[:8000],
            )
            raise IFogSim2ExecutionError(
                "SIMULATION_FAILED",
                _safe_adapter_error(response),
                502,
            )
        try:
            _validate_adapter_response(response, request, expected_placements)
        except ValueError as exc:
            self.logger.error(
                "iFogSim2 response validation failed: %s; response=%r stderr=%r",
                exc,
                response,
                completed.stderr[:8000],
            )
            raise IFogSim2ExecutionError(
                "INVALID_ADAPTER_RESPONSE",
                "The iFogSim2 adapter response did not match the submitted experiment.",
                502,
            ) from exc
        return response, process_duration_ms


def build_topology(
    nodes: list[dict[str, Any]],
    *,
    mips_per_core: int,
    busy_watts_per_core: float,
    idle_watts_per_core: float,
    processing_rate: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    if not nodes:
        raise ValueError("At least one selected virtual device is required.")
    if mips_per_core < 1:
        raise ValueError("IFOGSIM2_MIPS_PER_CORE must be a positive integer.")
    if idle_watts_per_core <= 0 or busy_watts_per_core < idle_watts_per_core:
        raise ValueError(
            "The simulated busy power must be at least the positive idle power."
        )
    if processing_rate < 0:
        raise ValueError("IFOGSIM2_PROCESSING_RATE cannot be negative.")

    ordered_nodes = sorted(nodes, key=lambda node: (node["name"], node["node_id"]))
    explicit_clouds = [
        node for node in ordered_nodes if node["config"]["node_type"] == "cloud"
    ]
    root = max(
        explicit_clouds,
        key=lambda node: (
            float(node["config"]["cpu_cores"]),
            float(node["config"]["ram_mb"]),
            node["name"],
            node["node_id"],
        ),
    ) if explicit_clouds else None
    synthetic_root = root is None

    def device_spec(
        node: dict[str, Any],
        *,
        device_type: str,
        device_id: str | None = None,
        name: str | None = None,
        synthetic: bool = False,
    ) -> dict[str, Any]:
        config = node["config"]
        cpu_cores = math.floor(float(config["cpu_cores"]))
        ram_mb = math.floor(float(config["ram_mb"]))
        storage_mb = math.floor(float(config["storage_gb"]) * 1024)
        if cpu_cores < 1 or ram_mb < 1 or storage_mb < 1:
            raise ValueError(
                f"Device {node['node_id']} needs at least one whole CPU core, 1 MB RAM, "
                "and 1 MB storage after iFogSim2 capacity conversion."
            )
        bandwidth = float(config["bandwidth_mbps"])
        if bandwidth <= 0:
            raise ValueError(
                f"Device {node['node_id']} must have positive configured bandwidth for iFogSim2."
            )
        return {
            "device_id": device_id or node["node_id"],
            "device_name": name or node["name"],
            "device_type": device_type,
            "cpu_cores": cpu_cores,
            "ram_mb": ram_mb,
            "storage_mb": storage_mb,
            "mips_per_core": mips_per_core,
            "uplink_bandwidth": bandwidth,
            "downlink_bandwidth": bandwidth,
            "processing_rate": processing_rate,
            "power_model_parameters": {
                "busy_watts": busy_watts_per_core * cpu_cores,
                "idle_watts": idle_watts_per_core * cpu_cores,
            },
            "_original_node_id": node["node_id"],
            "_original_resources": {
                "cpu_cores": config["cpu_cores"],
                "ram_mb": config["ram_mb"],
                "storage_gb": config["storage_gb"],
                "bandwidth_mbps": bandwidth,
                "network_latency_ms": config["network_latency_ms"],
                "node_type": config["node_type"],
                "cpu_utilization_percent": config["cpu_utilization_percent"],
                "ram_utilization_percent": config["ram_utilization_percent"],
                "online": config["online"],
            },
            "_synthetic": synthetic,
        }

    if synthetic_root:
        root_node = ordered_nodes[0]
        root_spec = device_spec(
            root_node,
            device_type="cloud",
            device_id="modeled-simulated-cloud-root",
            name="MODELED-SIMULATED-CLOUD-ROOT",
            synthetic=True,
        )
        root_spec["_original_node_id"] = None
        root_spec["_original_resources"] = {
            "capacity_policy": "first name/ID-sorted virtual-device capacity",
            "source_node_ids": [node["node_id"] for node in ordered_nodes],
        }
    else:
        root_spec = device_spec(root, device_type="cloud")

    original_specs = []
    for node in ordered_nodes:
        if not synthetic_root and node["node_id"] == root["node_id"]:
            continue
        original_specs.append(device_spec(node, device_type="edge"))

    devices = [root_spec, *original_specs]
    device_id_by_node = {
        spec["_original_node_id"]: spec["device_id"]
        for spec in devices
        if spec["_original_node_id"] is not None
    }

    links = []
    if original_specs:
        shared_downlink = min(
            [root_spec["downlink_bandwidth"]]
            + [spec["uplink_bandwidth"] for spec in original_specs]
        )
        for spec in original_specs:
            source_node = next(
                node for node in ordered_nodes
                if node["node_id"] == spec["_original_node_id"]
            )
            links.append(
                {
                    "source_device_id": root_spec["device_id"],
                    "destination_device_id": spec["device_id"],
                    "bandwidth": shared_downlink,
                    "latency_ms": max(
                        0.0, float(source_node["config"]["network_latency_ms"])
                    ),
                    "link_type": "parent_child",
                }
            )

    public_devices = [
        {key: value for key, value in spec.items() if not key.startswith("_")}
        for spec in devices
    ]
    topology_metadata = {
        "source": TOPOLOGY_SOURCE,
        "root_device_id": root_spec["device_id"],
        "root_label": (
            "MODELED_SIMULATED_CLOUD_ROOT" if synthetic_root else "VIRTUAL_CLOUD_NODE"
        ),
        "synthetic_root": synthetic_root,
        "rule": (
            "Use the selected cloud node with the greatest CPU capacity, then RAM, "
            "then name and ID; if none exists, add an ephemeral root using the "
            "first name/ID-sorted virtual node's capacity as the root profile. "
            "Connect all remaining selected devices directly to the root."
        ),
        "link_rule": (
            "Each root-child link uses the child's configured network_latency_ms; "
            "all siblings use the minimum configured root/child bandwidth because "
            "iFogSim2 models one shared device downlink. These are simulated inputs, "
            "not measured physical links."
        ),
        "gateway_rule": (
            "For a selected edge placement, co-locate its sensor gateway with that "
            "device; for a cloud-root placement, map sensor_id by SHA-256 modulo "
            "the sorted edge gateway IDs, or use the root when no edge exists."
        ),
        "gateway_device_ids": sorted(
            spec["device_id"] for spec in original_specs
        ) or [root_spec["device_id"]],
        "modeled_device_resources": [
            {
                "device_id": spec["device_id"],
                "virtual_node_id": spec["_original_node_id"],
                "role": spec["device_type"],
                "synthetic": spec["_synthetic"],
                "original_resources": spec["_original_resources"],
                "mapped_resources": {
                    key: spec[key]
                    for key in (
                        "cpu_cores",
                        "ram_mb",
                        "storage_mb",
                        "mips_per_core",
                        "uplink_bandwidth",
                        "downlink_bandwidth",
                        "processing_rate",
                        "power_model_parameters",
                    )
                },
            }
            for spec in devices
        ],
    }
    return public_devices, links, {
        **topology_metadata,
        "device_id_by_node": device_id_by_node,
        "gateway_ids": sorted(spec["device_id"] for spec in original_specs)
        or [root_spec["device_id"]],
    }


def build_task_spec(
    task: dict[str, Any],
    *,
    requirements: dict[str, float],
    mips_per_core: int,
    gateway_ids: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    source = task.get("source_observation")
    synthetic = task.get("synthetic_workload")
    if isinstance(synthetic, dict):
        if (
            synthetic.get("label") != "SYNTHETIC"
            or synthetic.get("sensor_observation_included") is not False
            or not isinstance(synthetic.get("profile"), str)
        ):
            raise ValueError(
                f"Task {task.get('task_id', '<unknown>')} has an invalid synthetic workload descriptor."
            )
        input_type = "synthetic"
        value = None
        parsed_timestamp = None
        gateway = _synthetic_gateway(task["task_id"], gateway_ids)
    else:
        if not isinstance(source, dict) or source.get("source") != "openaq":
            raise ValueError(
                f"Task {task.get('task_id', '<unknown>')} does not reference a persisted OpenAQ observation."
            )
        value = source.get("value")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise ValueError(
                f"Task {task['task_id']} has no finite OpenAQ input value."
            )
        timestamp = source.get("timestamp_utc")
        if not isinstance(timestamp, str):
            raise ValueError(f"Task {task['task_id']} has no OpenAQ timestamp.")
        try:
            parsed_timestamp = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise ValueError(
                f"Task {task['task_id']} has an invalid OpenAQ timestamp."
            ) from exc
        if parsed_timestamp.utcoffset() is None:
            raise ValueError(
                f"Task {task['task_id']} OpenAQ timestamp must include a UTC offset."
            )
        input_type = "openaq"
        gateway = _sensor_gateway(source.get("sensor_id"), gateway_ids)

    estimate = task.get("resource_estimate")
    if not isinstance(estimate, dict):
        raise ValueError(f"Task {task['task_id']} has no resource estimate.")
    cpu_cores = float(requirements.get("cpu_cores", estimate["cpu_cores"]))
    if cpu_cores > 1:
        raise ValueError(
            f"Task {task['task_id']} requests more than one CPU core; the current adapter models one processing element per task."
        )
    memory_mb = float(requirements.get("memory_mb", estimate["memory_mb"]))
    storage_mb = float(requirements.get("storage_mb", estimate["storage_mb"]))
    payload_mb = float(
        requirements.get("network_payload_mb", estimate["network_payload_mb"])
    )
    if requirements.get("network_bandwidth_mbps", 0) > 0:
        raise ValueError(
            "The current iFogSim2 adapter does not accept per-task required network bandwidth."
        )
    if "deadline_seconds" in requirements:
        raise ValueError(
            "The current iFogSim2 adapter does not model task deadlines."
        )
    estimated_processing_ms = estimate.get("estimated_processing_ms")
    if (
        isinstance(estimated_processing_ms, bool)
        or not isinstance(estimated_processing_ms, (int, float))
        or not math.isfinite(float(estimated_processing_ms))
        or estimated_processing_ms <= 0
    ):
        raise ValueError(
            f"Task {task['task_id']} has no positive uncalibrated processing estimate."
        )

    mips = max(1, math.ceil(cpu_cores * mips_per_core))
    exact_work_length_mi = float(estimated_processing_ms) * mips / 1000.0
    work_length_mi = max(1, math.ceil(exact_work_length_mi))
    adapter_task = {
        "task_id": task["task_id"],
        "operation": task["operation"],
        "input_type": input_type,
        "sensor_gateway_device_id": gateway,
        "cpu_requirement": cpu_cores,
        "ram_requirement_mb": math.ceil(memory_mb),
        "storage_requirement_mb": math.ceil(storage_mb),
        "network_payload_mb": payload_mb,
        "estimated_work_length": work_length_mi,
    }
    if input_type == "openaq":
        adapter_task.update(
            {
                "input_observation_id": str(source["measurement_id"]),
                "input_observation_source": source["source"],
                "input_value": float(value),
                "input_unit": source["unit"],
                "input_timestamp": parsed_timestamp.isoformat(),
            }
        )
    else:
        adapter_descriptor = {
            key: copy.deepcopy(synthetic[key])
            for key in (
                "label",
                "profile",
                "task_index",
                "random_seed",
                "calibration_status",
                "sensor_observation_included",
            )
        }
        adapter_descriptor["resource_estimate"] = {
            key: copy.deepcopy(synthetic["resource_estimate"][key])
            for key in (
                "cpu_cores",
                "memory_mb",
                "storage_mb",
                "network_payload_mb",
                "estimated_processing_ms",
            )
        }
        adapter_task["synthetic_workload"] = adapter_descriptor
    metadata = {
        "task_id": task["task_id"],
        "workload_mode": (
            "SYNTHETIC" if input_type == "synthetic" else "OPENAQ"
        ),
        "source_observation_id": (
            None if input_type == "synthetic" else source["measurement_id"]
        ),
        "input_observation_ids": (
            []
            if input_type == "synthetic"
            else task.get(
                "input_observation_ids", [source["measurement_id"]]
            )
        ),
        "input_observation": (
            None
            if input_type == "synthetic"
            else {
                "source": source["source"],
                "value": source["value"],
                "unit": source["unit"],
                "timestamp_utc": source["timestamp_utc"],
            }
        ),
        "synthetic_workload": copy.deepcopy(synthetic)
        if input_type == "synthetic"
        else None,
        "sensor_gateway_device_id": gateway,
        "workload_calibration": (
            "SYNTHETIC_UNCALIBRATED_PROFILE"
            if input_type == "synthetic"
            else WORKLOAD_CALIBRATION
        ),
        "workload_mapping": {
            "original_estimated_processing_ms": estimated_processing_ms,
            "mips_per_core": mips_per_core,
            "module_mips": mips,
            "unrounded_work_length_mi": exact_work_length_mi,
            "simulation_work_length_mi": work_length_mi,
            "rounding": "ceil to whole MI; adapter requires at least one MI",
        },
    }
    return adapter_task, metadata


def run_ifogsim2_experiment(
    lab: Any,
    *,
    runner: IFogSim2Runner,
    experiment_id: str,
    tasks: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    algorithms: list[str],
    repetitions: int,
    requirements: dict[str, float],
    weights: dict[str, float],
    random_seed: int,
    concurrent_tasks: int,
    configuration: dict[str, Any],
    mips_per_core: int,
    busy_watts_per_core: float,
    idle_watts_per_core: float,
    processing_rate: float,
    simulation_timeout_seconds: int,
    ifogsim2_parameters: dict[str, Any] | None = None,
    ifogsim2_topology: dict[str, Any] | None = None,
) -> dict[str, Any]:
    parameters = ifogsim2_parameters or {}
    mips_per_core = parameters.get("mips_per_core", mips_per_core)
    busy_watts_per_core = parameters.get(
        "busy_watts_per_core", busy_watts_per_core
    )
    idle_watts_per_core = parameters.get(
        "idle_watts_per_core", idle_watts_per_core
    )
    processing_rate = parameters.get("processing_rate", processing_rate)
    if ifogsim2_topology is None:
        devices, links, topology = build_topology(
            nodes,
            mips_per_core=mips_per_core,
            busy_watts_per_core=busy_watts_per_core,
            idle_watts_per_core=idle_watts_per_core,
            processing_rate=processing_rate,
        )
        topology_source = TOPOLOGY_SOURCE
    else:
        devices = copy.deepcopy(ifogsim2_topology["devices"])
        links = copy.deepcopy(ifogsim2_topology["network_topology"])
        root = next(
            device for device in devices if device["device_type"] == "cloud"
        )
        edge_ids = sorted(
            device["device_id"]
            for device in devices
            if device["device_type"] == "edge"
        )
        topology_source = "USER_CONFIGURED_IFOGSIM2_TOPOLOGY"
        topology = {
            "source": topology_source,
            "topology_id": ifogsim2_topology["topology_id"],
            "topology_name": ifogsim2_topology["name"],
            "root_device_id": root["device_id"],
            "root_label": root["device_name"],
            "synthetic_root": False,
            "rule": "Submitted user-configured iFogSim2 device and parent-child link snapshot.",
            "link_rule": "Configured parent-child latency and bandwidth are passed to the pinned adapter.",
            "gateway_rule": "Task gateways are assigned from the configured edge-device IDs.",
            "gateway_device_ids": edge_ids or [root["device_id"]],
            "devices": devices,
            "network_topology": links,
            "device_id_by_node": {
                device["device_id"]: device["device_id"] for device in devices
            },
            "gateway_ids": edge_ids or [root["device_id"]],
        }
    device_id_by_node = topology["device_id_by_node"]
    gateway_ids = topology["gateway_ids"]
    public_topology = {
        key: value
        for key, value in topology.items()
        if key not in {"device_id_by_node", "gateway_ids"}
    }

    task_specs: dict[str, dict[str, Any]] = {}
    task_workload_metadata: dict[str, dict[str, Any]] = {}
    for task in tasks:
        try:
            task_spec, metadata = build_task_spec(
                task,
                requirements=requirements,
                mips_per_core=mips_per_core,
                gateway_ids=gateway_ids,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise IFogSim2ExecutionError(
                "UNSUPPORTED_WORKLOAD",
                str(exc),
                400,
            ) from exc
        task_specs[task["task_id"]] = task_spec
        task_workload_metadata[task["task_id"]] = metadata

    readiness_error = None
    try:
        runner.verify_ready()
    except IFogSim2ExecutionError as exc:
        readiness_error = exc

    started = datetime.now(timezone.utc).isoformat()
    runs = []
    experiment_errors = []
    for repeat_index in range(1, repetitions + 1):
        for algorithm in algorithms:
            scheduler_run = lab._run_once(
                algorithm,
                tasks,
                nodes,
                repeat_index,
                requirements,
                weights,
                random_seed,
                processing_repetitions=1,
                concurrent_tasks=concurrent_tasks,
                plan_only=True,
            )
            planned_by_id = {
                outcome["task_id"]: outcome
                for outcome in scheduler_run["task_outcomes"]
            }
            placement_plan = []
            expected_placements: dict[str, dict[str, str]] = {}
            submitted_tasks = []
            for task in tasks:
                planned = planned_by_id[task["task_id"]]
                selected_node_id = planned["assigned_node_id"]
                mapped_device_id = (
                    device_id_by_node.get(selected_node_id)
                    if selected_node_id is not None
                    else None
                )
                placement_plan.append(
                    {
                        "task_id": task["task_id"],
                        "selected_node_id": selected_node_id,
                        "selected_device_id": mapped_device_id,
                        "scheduling_algorithm": algorithm,
                        "placement_source": PLACEMENT_SOURCE,
                        "scheduler_accepted": bool(planned["accepted"]),
                        "scheduler_rejection_reason": (
                            None
                            if planned["accepted"]
                            else planned.get("explanation")
                        ),
                    }
                )
                if selected_node_id is None:
                    continue
                if mapped_device_id is None:
                    raise IFogSim2ExecutionError(
                        "INVALID_FOGFLOW_PLACEMENT",
                        "The FogFlow scheduler selected a device outside the submitted topology.",
                        500,
                    )
                expected_placements[task["task_id"]] = {
                    "selected_device_id": mapped_device_id,
                    "scheduling_algorithm": algorithm,
                }
                task_spec = dict(task_specs[task["task_id"]])
                task_metadata = task_workload_metadata[task["task_id"]]
                if mapped_device_id != topology["root_device_id"]:
                    task_spec["sensor_gateway_device_id"] = mapped_device_id
                    task_metadata["sensor_gateway_device_id"] = mapped_device_id
                    task_metadata["gateway_assignment_reason"] = (
                        "Co-located with the selected edge placement; this is a "
                        "modeled workload gateway, not a physical sensor mapping."
                    )
                else:
                    task_metadata["gateway_assignment_reason"] = (
                        (
                            "Stable task-ID hash among modeled edge gateways; "
                            "no sensor observation is present."
                            if task.get("synthetic_workload") is not None
                            else "Stable sensor-ID hash among modeled edge gateways; "
                            "no persisted physical sensor-to-device mapping exists."
                        )
                    )
                submitted_tasks.append(task_spec)

            native_result = None
            java_duration_ms = None
            run_error = readiness_error if expected_placements else None
            submitted_request = None
            simulation_status = "not_run"
            if expected_placements and run_error is None:
                adapter_experiment_id = (
                    f"{experiment_id}-{algorithm}-r{repeat_index}"
                )
                submitted_request = {
                    "schema_version": "1.0",
                    "experiment_id": adapter_experiment_id,
                    "random_seed": (random_seed + repeat_index) % (2**32),
                    "engine": "ifogsim2",
                    "workload_mode": (
                        "synthetic"
                        if tasks[0].get("synthetic_workload") is not None
                        else "openaq"
                    ),
                    "simulation_timeout_seconds": simulation_timeout_seconds,
                    "devices": devices,
                    "network_topology": links,
                    "tasks": submitted_tasks,
                    "placement_plan": [
                        {
                            "task_id": task_id,
                            "selected_device_id": placement["selected_device_id"],
                            "scheduling_algorithm": placement[
                                "scheduling_algorithm"
                            ],
                        }
                        for task_id, placement in expected_placements.items()
                    ],
                }
                try:
                    native_result, java_duration_ms = runner.run(
                        submitted_request, expected_placements
                    )
                    simulation_status = native_result["status"]
                except IFogSim2ExecutionError as exc:
                    run_error = exc
                    java_duration_ms = exc.process_duration_ms
                    simulation_status = "failed"
            elif expected_placements and run_error is not None:
                simulation_status = "failed"

            metric_values, metric_availability = _normalized_metrics(
                native_result,
                processing_rate=processing_rate,
                skipped_reason=(
                    "No task passed the FogFlow scheduler's eligibility checks."
                    if not expected_placements
                    else str(run_error) if run_error else None
                ),
                trust_adapter_cost_availability=ifogsim2_topology is not None,
            )
            if run_error is not None:
                error = {
                    "code": run_error.code,
                    "message": str(run_error),
                }
                experiment_errors.append(
                    {
                        **error,
                        "algorithm": algorithm,
                        "repeat_index": repeat_index,
                    }
                )
            else:
                error = None

            native_tasks = (
                {
                    task_result["task_id"]: task_result
                    for task_result in native_result["tasks"]
                }
                if native_result is not None
                else {}
            )
            task_outcomes = []
            for task in tasks:
                planned = planned_by_id[task["task_id"]]
                native_task = native_tasks.get(task["task_id"])
                task_error = (
                    native_task.get("reason")
                    if native_task is not None
                    else None
                )
                if not planned["accepted"]:
                    status = "REJECTED"
                    accepted = False
                    admission_phase = "FOGFLOW_PYTHON_SCHEDULER"
                elif native_task is None:
                    status = "NOT_SIMULATED"
                    accepted = None
                    admission_phase = None
                    task_error = str(run_error) if run_error else (
                        "No iFogSim2 task was submitted."
                    )
                else:
                    status = native_task["status"]
                    accepted = native_task["accepted"]
                    admission_phase = (
                        "IFOGSIM2_ADAPTER"
                        if status == "REJECTED"
                        else "IFOGSIM2_SIMULATION"
                    )
                rejection_reasons = list(
                    planned.get("rejection_reasons", [])
                )
                if status == "REJECTED" and not rejection_reasons and task_error:
                    rejection_reasons = [task_error]
                task_outcomes.append(
                    {
                        "task_id": task["task_id"],
                        "status": status,
                        "accepted": accepted,
                        "rejection_reason": (
                            planned.get("rejection_reason")
                            or (task_error if status == "REJECTED" else None)
                        ),
                        "rejection_reasons": rejection_reasons,
                        "admission_phase": admission_phase,
                        "selected_node_id": planned["assigned_node_id"],
                        "assigned_node_id": (
                            native_task.get("assigned_device_id")
                            if native_task is not None
                            else None
                        ),
                        "workload_mode": (
                            "SYNTHETIC"
                            if task.get("synthetic_workload") is not None
                            else "OPENAQ"
                        ),
                        "source_observation_id": (
                            None
                            if task.get("synthetic_workload") is not None
                            else task.get("measurement_id")
                        ),
                        "input_observation_ids": (
                            []
                            if task.get("synthetic_workload") is not None
                            else task.get(
                                "input_observation_ids",
                                [task["measurement_id"]]
                                if task.get("measurement_id")
                                else [],
                            )
                        ),
                        "synthetic_workload": copy.deepcopy(
                            task.get("synthetic_workload")
                        ),
                        "operation": task["operation"],
                        "input_observation": task_workload_metadata[
                            task["task_id"]
                        ]["input_observation"],
                        "sensor_gateway_device_id": task_workload_metadata[
                            task["task_id"]
                        ]["sensor_gateway_device_id"],
                        "workload_mapping": task_workload_metadata[
                            task["task_id"]
                        ]["workload_mapping"],
                        "resource_requirements": planned.get(
                            "resource_requirements", {}
                        ),
                        "scheduling_overhead_ms": planned[
                            "scheduling_overhead_ms"
                        ],
                        "processing_duration_ms": None,
                        "simulated_loop_delay_ms": (
                            native_task.get("simulated_loop_delay_ms")
                            if native_task is not None
                            else None
                        ),
                        "simulated_cpu_execution_ms": (
                            native_task.get("simulated_cpu_execution_ms")
                            if native_task is not None
                            else None
                        ),
                        "result": None,
                        "error": task_error,
                        "explanation": (
                            planned.get("explanation")
                            if not planned["accepted"]
                            else task_error
                        ),
                        "eligibility_decisions": planned.get(
                            "eligibility_decisions", {}
                        ),
                        "excluded_nodes": planned.get("excluded_nodes", {}),
                        "provenance": "SIMULATED",
                    }
                )

            completed_count = sum(
                outcome["status"] == "COMPLETED" for outcome in task_outcomes
            )
            accepted_count = sum(
                outcome["accepted"] is True for outcome in task_outcomes
            )
            rejected_count = sum(
                outcome["status"] == "REJECTED" for outcome in task_outcomes
            )
            failed_count = sum(
                outcome["status"] in {"FAILED", "TIMED_OUT"}
                for outcome in task_outcomes
            )
            pending_count = sum(
                outcome["status"] in {"PENDING", "NOT_SIMULATED"}
                for outcome in task_outcomes
            )
            rejection_reason_counts: dict[str, int] = {}
            for outcome in task_outcomes:
                for reason in set(outcome.get("rejection_reasons", [])):
                    rejection_reason_counts[reason] = (
                        rejection_reason_counts.get(reason, 0) + 1
                    )
            simulated_makespan = metric_values["simulated_makespan_ms"]
            throughput = (
                completed_count / (simulated_makespan / 1000.0)
                if simulated_makespan is not None and simulated_makespan > 0
                else None
            )
            node_task_counts = {
                node["node_id"]: 0 for node in nodes
            }
            for outcome in task_outcomes:
                if (
                    outcome["status"] == "COMPLETED"
                    and outcome["assigned_node_id"] in node_task_counts
                ):
                    node_task_counts[outcome["assigned_node_id"]] += 1
            run = {
                "algorithm": algorithm,
                "algorithm_label": ALGORITHM_LABELS[algorithm],
                "repeat_index": repeat_index,
                "provenance": "SIMULATED",
                "engine": "ifogsim2",
                "admission_model": ADMISSION_MODEL,
                "placement_source": PLACEMENT_SOURCE,
                "task_count": len(tasks),
                "submitted_task_count": (
                    len(submitted_request["tasks"])
                    if submitted_request is not None
                    else 0
                ),
                "accepted_task_count": accepted_count,
                "successful_task_count": completed_count,
                "completed_task_count": completed_count,
                "failed_task_count": failed_count,
                "rejected_task_count": rejected_count,
                "pending_task_count": pending_count,
                "acceptance_rate_percent": (
                    accepted_count / len(tasks) * 100 if tasks else 0.0
                ),
                "rejection_rate_percent": (
                    rejected_count / len(tasks) * 100 if tasks else 0.0
                ),
                "completion_rate_percent": (
                    completed_count / len(tasks) * 100 if tasks else 0.0
                ),
                "failure_rate_percent": (
                    failed_count / len(tasks) * 100 if tasks else 0.0
                ),
                "rejection_reason_counts": rejection_reason_counts,
                "average_scheduling_overhead_ms": scheduler_run[
                    "average_scheduling_overhead_ms"
                ],
                "average_processing_duration_ms": None,
                "host_java_process_duration_ms": java_duration_ms,
                "throughput_tasks_per_second": throughput,
                "average_cpu_utilization_percent": None,
                "average_ram_utilization_percent": None,
                "average_host_cpu_percent": None,
                "average_host_memory_percent": None,
                "node_task_counts": node_task_counts,
                "node_cpu_utilization_percent": {
                    node["node_id"]: None for node in nodes
                },
                "node_ram_utilization_percent": {
                    node["node_id"]: None for node in nodes
                },
                "node_failure_count": 0,
                "node_recovery_count": 0,
                "task_outcomes": task_outcomes,
                "placement_plan": placement_plan,
                "simulation_status": simulation_status,
                "simulated_metrics": metric_values,
                "metric_availability": metric_availability,
                "native_result": native_result,
                "submitted_request": submitted_request,
                "errors": [error] if error else [],
                "timing_provenance": "IFOGSIM2_SIMULATED; JAVA_PROCESS_WALL_TIME_REPORTED_SEPARATELY",
                "resource_provenance": "SIMULATED_VIRTUAL_INFRASTRUCTURE",
                "workload_calibration": (
                    "SYNTHETIC_UNCALIBRATED_PROFILE"
                    if tasks[0].get("synthetic_workload") is not None
                    else WORKLOAD_CALIBRATION
                ),
            }
            runs.append(run)

    summaries = [
        _summarize_ifogsim2(algorithm, runs, nodes)
        for algorithm in algorithms
    ]
    successful_simulations = sum(
        run["native_result"] is not None for run in runs
    )
    if experiment_errors:
        status = "partial" if successful_simulations else "failed"
    else:
        status = "completed"
    ended = datetime.now(timezone.utc).isoformat()
    public_configuration = {
        **configuration,
        "engine": "ifogsim2",
        "ifogsim2_revision": PINNED_IFOGSIM2_REVISION,
        "admission_model": ADMISSION_MODEL,
        "placement_source": PLACEMENT_SOURCE,
        "topology_source": topology_source,
        "workload_calibration": (
            "SYNTHETIC_UNCALIBRATED_PROFILE"
            if tasks[0].get("synthetic_workload") is not None
            else WORKLOAD_CALIBRATION
        ),
        "cpu_conversion": (
            f"Task cores × {mips_per_core} MIPS/core, rounded up to whole MIPS; "
            "device core capacity remains a separate integer core count and is floored from the original virtual capacity."
        ),
        "ram_conversion": "Device capacity floored to whole MB; task requirement rounded up to whole MB.",
        "storage_conversion": "Device GB converted to MB using 1024 MB/GB and floored; task requirement rounded up to whole MB.",
        "bandwidth_conversion": "Configured Mbps reused for uplink and downlink; modeled parent-child bandwidth is the shared minimum.",
        "latency_conversion": "Child network_latency_ms is used as the modeled parent-child link latency.",
        "power_model": {
            "busy_watts_per_core": busy_watts_per_core,
            "idle_watts_per_core": idle_watts_per_core,
            "basis": "Configured simulation model; not measured physical power.",
        },
        "processing_rate": {
            "per_mips_cost_rate": processing_rate,
            "basis": "Configured simulation rate; not measured price.",
        },
        "simulation_timeout_seconds": simulation_timeout_seconds,
        "processing_repetitions": 1,
        "topology": public_topology,
        "provenance_details": {
            "engine": "ifogsim2",
            "execution_type": "SIMULATED",
            "placement_source": PLACEMENT_SOURCE,
            "topology_source": topology_source,
            "workload_calibration": WORKLOAD_CALIBRATION,
            "simulated_metrics_source": "IFOGSIM2_SIMULATION",
            "host_java_process_duration_source": "HOST_WALL_CLOCK",
            "python_handler_execution": False,
        },
    }
    return {
        "experiment_id": experiment_id,
        "name": experiment_id,
        "engine": "ifogsim2",
        "experiment_type": "REAL_SENSOR_SIMULATED_INFRASTRUCTURE",
        "status": status,
        "source_mode": "virtual",
        "provenance": "SIMULATED",
        "admission_model": ADMISSION_MODEL,
        "topology": public_topology,
        "provenance_details": public_configuration["provenance_details"],
        "errors": experiment_errors,
        "configuration": public_configuration,
        "source_observations": _unique_source_observations(tasks),
        "results": {
            "algorithms": summaries,
            "runs": runs,
            "errors": experiment_errors,
        },
        "started_at": started,
        "ended_at": ended,
        "created_at": started,
    }


def _normalized_metrics(
    native_result: dict[str, Any] | None,
    *,
    processing_rate: float,
    skipped_reason: str | None,
    trust_adapter_cost_availability: bool = False,
) -> tuple[dict[str, float | None], dict[str, dict[str, Any]]]:
    metric_names = (
        "average_loop_delay_ms",
        "average_task_cpu_execution_ms",
        "minimum_task_cpu_execution_ms",
        "maximum_task_cpu_execution_ms",
        "simulated_clock_duration_seconds",
        "simulated_makespan_ms",
        "simulated_energy_joules",
        "simulated_execution_cost",
        "network_usage_byte_seconds",
    )
    values = {}
    availability = {}
    raw_metrics = native_result.get("metrics", {}) if native_result else {}
    raw_availability = (
        native_result.get("metric_availability", {}) if native_result else {}
    )
    for name in metric_names:
        raw_value = raw_metrics.get(name)
        entry = raw_availability.get(name, {})
        value = (
            float(raw_value)
            if isinstance(raw_value, (int, float))
            and not isinstance(raw_value, bool)
            and math.isfinite(float(raw_value))
            else None
        )
        status = entry.get("status")
        if status is None:
            status = "AVAILABLE" if entry.get("available") else "UNAVAILABLE"
        reason = entry.get("reason")
        if native_result is None:
            status = "UNAVAILABLE"
            reason = skipped_reason or "No iFogSim2 simulation result is available."
            value = None
        if name == "simulated_execution_cost" and not trust_adapter_cost_availability:
            if processing_rate == 0:
                status = "UNAVAILABLE"
                reason = "No positive iFogSim2 processing cost rate is configured."
                value = None
            elif value is not None:
                status = "INCOMPLETE"
                reason = (
                    "The adapter does not flush the final execution-cost interval; "
                    "the value may omit cost after the last periodic update."
                )
        values[name] = value
        availability[name] = {
            **entry,
            "available": value is not None and status in {"AVAILABLE", "COMPLETE"},
            "status": status,
            "reason": reason,
        }
    return values, availability


def _summarize_ifogsim2(
    algorithm: str,
    runs: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    selected = [run for run in runs if run["algorithm"] == algorithm]
    task_count = sum(run["task_count"] for run in selected)
    completed = sum(run["completed_task_count"] for run in selected)
    rejected = sum(run["rejected_task_count"] for run in selected)
    accepted = sum(run["accepted_task_count"] for run in selected)
    completed_count = sum(run["completed_task_count"] for run in selected)
    failed_count = sum(run["failed_task_count"] for run in selected)
    pending_count = sum(run.get("pending_task_count", 0) for run in selected)
    rejection_reason_counts: dict[str, int] = {}
    for run in selected:
        for reason, count in run.get("rejection_reason_counts", {}).items():
            rejection_reason_counts[reason] = (
                rejection_reason_counts.get(reason, 0) + count
            )
    fields = (
        "average_scheduling_overhead_ms",
        "host_java_process_duration_ms",
        "throughput_tasks_per_second",
    )
    summary: dict[str, Any] = {
        "algorithm": algorithm,
        "algorithm_label": selected[0]["algorithm_label"],
        "repetition_count": len(selected),
        "generated_task_count": max(
            (run["task_count"] for run in selected), default=0
        ),
        "task_count": task_count,
        "submitted_task_count": sum(
            run.get("submitted_task_count", 0) for run in selected
        ),
        "accepted_task_count": accepted,
        "successful_task_count": completed,
        "completed_task_count": completed,
        "failed_task_count": sum(run["failed_task_count"] for run in selected),
        "rejected_task_count": rejected,
        "pending_task_count": pending_count,
        "acceptance_rate_percent": (
            accepted / task_count * 100 if task_count else None
        ),
        "rejection_rate_percent": (
            rejected / task_count * 100 if task_count else None
        ),
        "completion_rate_percent": (
            completed_count / task_count * 100 if task_count else None
        ),
        "failure_rate_percent": (
            failed_count / task_count * 100 if task_count else None
        ),
        "rejection_reason_counts": rejection_reason_counts,
        "success_rate_percent": completed / task_count * 100 if task_count else None,
        "node_failure_count": 0,
        "node_recovery_count": 0,
        "node_task_counts": {
            node["node_id"]: sum(
                run["node_task_counts"].get(node["node_id"], 0)
                for run in selected
            )
            for node in nodes
        },
        "node_cpu_utilization_percent": {
            node["node_id"]: None for node in nodes
        },
        "node_ram_utilization_percent": {
            node["node_id"]: None for node in nodes
        },
        "load_distribution": {},
        "provenance": "SIMULATED",
        "engine": "ifogsim2",
        "admission_model": ADMISSION_MODEL,
        "placement_source": PLACEMENT_SOURCE,
        "workload_calibration": WORKLOAD_CALIBRATION,
    }
    summary["load_distribution"] = summary["node_task_counts"]
    for field in fields:
        values = [run[field] for run in selected if run[field] is not None]
        summary[field] = statistics.fmean(values) if values else None
    metric_names = (
        "average_loop_delay_ms",
        "average_task_cpu_execution_ms",
        "minimum_task_cpu_execution_ms",
        "maximum_task_cpu_execution_ms",
        "simulated_clock_duration_seconds",
        "simulated_makespan_ms",
        "simulated_energy_joules",
        "simulated_execution_cost",
        "network_usage_byte_seconds",
    )
    summary_metrics: dict[str, float | None] = {}
    summary_availability: dict[str, dict[str, Any]] = {}
    for name in metric_names:
        values = [
            run["simulated_metrics"][name]
            for run in selected
            if run["simulated_metrics"][name] is not None
        ]
        entries = [run["metric_availability"][name] for run in selected]
        statuses = {entry["status"] for entry in entries}
        if "INCOMPLETE" in statuses:
            status = "INCOMPLETE"
        elif "COMPLETE" in statuses and statuses == {"COMPLETE"}:
            status = "COMPLETE"
        elif "UNAVAILABLE" in statuses or not values:
            status = "UNAVAILABLE"
        else:
            status = "AVAILABLE"
        reasons = sorted(
            {entry["reason"] for entry in entries if entry.get("reason")}
        )
        summary_metrics[name] = statistics.fmean(values) if values else None
        summary_availability[name] = {
            "available": bool(values) and status in {"AVAILABLE", "COMPLETE"},
            "status": status,
            "unit": entries[0].get("unit") if entries else None,
            "reason": "; ".join(reasons) if reasons else None,
        }
    summary["simulated_metrics"] = summary_metrics
    summary["metric_availability"] = summary_availability
    summary["average_processing_duration_ms"] = None
    summary["average_cpu_utilization_percent"] = None
    summary["average_ram_utilization_percent"] = None
    summary["average_host_cpu_percent"] = None
    summary["average_host_memory_percent"] = None
    return summary


def _unique_source_observations(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    observations = []
    seen = set()
    for task in tasks:
        source = task.get("source_observation")
        if not isinstance(source, dict):
            continue
        measurement_id = source["measurement_id"]
        if measurement_id not in seen:
            observations.append(source)
            seen.add(measurement_id)
    return observations


def _sensor_gateway(sensor_id: Any, gateway_ids: list[str]) -> str:
    if not isinstance(sensor_id, str) or not sensor_id:
        raise ValueError("A persisted observation must include a sensor_id.")
    if not gateway_ids:
        raise ValueError("The modeled topology contains no sensor gateway.")
    index = int.from_bytes(
        hashlib.sha256(sensor_id.encode("utf-8")).digest()[:8], "big"
    ) % len(gateway_ids)
    return gateway_ids[index]


def _synthetic_gateway(task_id: str, gateway_ids: list[str]) -> str:
    if not gateway_ids:
        raise ValueError("The modeled topology contains no synthetic workload gateway.")
    digest = hashlib.sha256(task_id.encode("utf-8")).digest()
    index = int.from_bytes(digest[:8], "big") % len(gateway_ids)
    return gateway_ids[index]


def _validate_adapter_response(
    response: Any,
    request: dict[str, Any],
    expected_placements: dict[str, dict[str, str]],
) -> None:
    if not isinstance(response, dict):
        raise ValueError("Response root must be an object.")
    if response.get("schema_version") != "1.0":
        raise ValueError("Unexpected adapter schema version.")
    if response.get("engine") != "ifogsim2":
        raise ValueError("Unexpected adapter engine.")
    if response.get("experiment_id") != request["experiment_id"]:
        raise ValueError("Adapter experiment_id does not match the request.")
    if "workload_mode" in request and response.get("workload_mode") != request[
        "workload_mode"
    ]:
        raise ValueError("Adapter workload mode does not match the request.")
    simulation = response.get("simulation")
    if not isinstance(simulation, dict):
        raise ValueError("Adapter response is missing simulation status.")
    status = response.get("status")
    executed = simulation.get("executed")
    if not (
        (status == "completed" and executed is True)
        or (status == "rejected" and executed is False)
    ):
        raise ValueError("Adapter did not report an executed simulation.")
    provenance = response.get("provenance")
    if (
        not isinstance(provenance, dict)
        or provenance.get("execution_type") != "SIMULATED"
        or provenance.get("placement_source") != "FOGFLOW_PROVIDED_PLAN"
        or provenance.get("scheduling_policy_executed_in_java") is not False
    ):
        raise ValueError("Adapter provenance does not identify a FogFlow-provided placement plan.")
    errors = response.get("errors")
    if not isinstance(errors, list) or errors:
        raise ValueError("Adapter reported simulation errors.")
    tasks = response.get("tasks")
    placements = response.get("placements")
    metrics = response.get("metrics")
    availability = response.get("metric_availability")
    if (
        not isinstance(tasks, list)
        or not isinstance(placements, list)
        or not isinstance(metrics, dict)
        or not isinstance(availability, dict)
    ):
        raise ValueError("Adapter response is missing task, placement, or metric data.")

    tasks_by_id = {item.get("task_id"): item for item in tasks if isinstance(item, dict)}
    placements_by_id = {
        item.get("task_id"): item for item in placements if isinstance(item, dict)
    }
    if set(tasks_by_id) != set(expected_placements) or set(placements_by_id) != set(
        expected_placements
    ):
        raise ValueError("Adapter task and placement IDs differ from the request.")
    if status == "rejected" and any(
        task.get("status") != "REJECTED" or task.get("accepted") is not False
        for task in tasks_by_id.values()
    ):
        raise ValueError(
            "Adapter reported an unexecuted rejected run containing non-rejected tasks."
        )
    for task_id, expected in expected_placements.items():
        task = tasks_by_id[task_id]
        placement = placements_by_id[task_id]
        request_task = next(
            item for item in request["tasks"] if item["task_id"] == task_id
        )
        if request_task.get("input_type") == "synthetic":
            descriptor = task.get("synthetic_workload")
            if (
                task.get("input_observation") is not None
                or not isinstance(descriptor, dict)
                or descriptor.get("label") != "SYNTHETIC"
                or descriptor.get("sensor_observation_included") is not False
            ):
                raise ValueError(
                    f"Adapter fabricated or omitted synthetic workload provenance for task {task_id}."
                )
        selected_device = expected["selected_device_id"]
        algorithm = expected["scheduling_algorithm"]
        if (
            placement.get("selected_device_id") != selected_device
            or placement.get("scheduling_algorithm") != algorithm
            or placement.get("placement_source") != "FOGFLOW_PROVIDED_PLAN"
        ):
            raise ValueError(f"Adapter placement changed for task {task_id}.")
        if (
            task.get("selected_device_id") != selected_device
            or task.get("scheduling_algorithm") != algorithm
        ):
            raise ValueError(f"Adapter task placement changed for task {task_id}.")
        status = task.get("status")
        accepted = task.get("accepted")
        assigned = task.get("assigned_device_id")
        if status == "REJECTED":
            if (
                accepted is not False
                or assigned is not None
                or placement.get("actual_device_id") is not None
                or placement.get("placement_verified") is not False
            ):
                raise ValueError(f"Rejected task {task_id} has inconsistent admission data.")
        elif status == "COMPLETED":
            if (
                accepted is not True
                or assigned != selected_device
                or placement.get("actual_device_id") != selected_device
                or placement.get("placement_verified") is not True
            ):
                raise ValueError(f"Completed task {task_id} violates the placement plan.")
        elif status == "TIMED_OUT":
            if (
                accepted is not True
                or assigned is not None
                or placement.get("actual_device_id") != selected_device
                or placement.get("placement_verified") is not True
            ):
                raise ValueError(f"Timed-out task {task_id} has inconsistent admission data.")
        else:
            raise ValueError(f"Unknown adapter task status for {task_id}.")

    if set(metrics) != set(availability):
        raise ValueError("Metric values and availability keys differ.")
    for name, value in metrics.items():
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise ValueError(f"Metric {name} is not finite JSON numeric data or null.")
        entry = availability[name]
        if not isinstance(entry, dict) or not isinstance(entry.get("available"), bool):
            raise ValueError(f"Metric availability for {name} is malformed.")
        if entry["available"] and value is None:
            raise ValueError(f"Metric {name} is available but has no value.")


def _safe_adapter_error(response: Any) -> str:
    errors = response.get("errors") if isinstance(response, dict) else None
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict) and isinstance(first.get("message"), str):
            return "The iFogSim2 adapter failed to execute the experiment."
    return "The iFogSim2 adapter failed to execute the experiment."


def _decode_process_output(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")[:8000]
    return str(value or "")[:8000]
