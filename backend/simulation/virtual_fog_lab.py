import copy
import hashlib
import math
import json
import random
import secrets
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any

import psutil

from real_world import ProviderError
from simulation.adaptive_orchestration import (
    ADAPTIVE_OBJECTIVES,
    prediction_unavailable,
    score_plan_results,
    workload_features,
)
from simulation.ifogsim2_engine import (
    IFogSim2ExecutionError,
    IFogSim2Runner,
    run_ifogsim2_experiment,
)
from simulation.models import AllocationCandidate, Node, Task
from simulation.scheduler import (
    ALGORITHMS,
    ALGORITHM_LABELS,
    SchedulerState,
    choose_candidate,
    eligible_candidates,
    resource_ineligibility_reason,
    validate_weights,
)
from task_handlers import execute_allowed_task


EXPERIMENT_TYPE = "REAL_SENSOR_SIMULATED_INFRASTRUCTURE"
OPERATIONS = {
    "air_quality_classification",
    "anomaly_analysis",
    "trend_analysis",
    "regional_aggregation",
    "sensor_data_processing",
}
ESTIMATES = {
    "air_quality_classification": (0.05, 16, 0.02),
    "anomaly_analysis": (0.1, 32, 0.05),
    "trend_analysis": (0.12, 48, 0.08),
    "regional_aggregation": (0.15, 64, 0.1),
    "sensor_data_processing": (0.04, 16, 0.02),
}
PROFILES = {
    "homogeneous": {
        "cpu_cores": 4,
        "ram_mb": 8192,
        "storage_gb": 128,
        "network_latency_ms": 10,
        "bandwidth_mbps": 100,
    },
    "heterogeneous": (
        {
            "cpu_cores": 2,
            "ram_mb": 4096,
            "storage_gb": 64,
            "network_latency_ms": 15,
            "bandwidth_mbps": 50,
        },
        {
            "cpu_cores": 4,
            "ram_mb": 8192,
            "storage_gb": 128,
            "network_latency_ms": 8,
            "bandwidth_mbps": 100,
        },
        {
            "cpu_cores": 8,
            "ram_mb": 16384,
            "storage_gb": 512,
            "network_latency_ms": 4,
            "bandwidth_mbps": 500,
        },
    ),
    "edge_cloud": {
        "edge": {
            "cpu_cores": 4,
            "ram_mb": 8192,
            "storage_gb": 128,
            "network_latency_ms": 8,
            "bandwidth_mbps": 100,
        },
        "cloud": {
            "cpu_cores": 16,
            "ram_mb": 65536,
            "storage_gb": 2048,
            "network_latency_ms": 38,
            "bandwidth_mbps": 1000,
        },
    },
}
UTILIZATION = {"low": (5, 25), "medium": (30, 60), "high": (65, 90), "variable": (10, 70)}
RESOURCE_PROFILE_VERSION = "op-resource-v3"
MAX_PROCESSING_REPETITIONS = 1_000
MAX_TOTAL_PROCESSING_OPERATIONS = 100_000
RANDOM_HARDWARE_BOUNDS = {
    "cpu_cores": (2, 32),
    "ram_mb": (2048, 131072),
    "storage_gb": (32, 4096),
    "network_latency_ms": (1, 200),
    "bandwidth_mbps": (10, 10000),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _number(
    value: Any, name: str, *, minimum: float = 0, maximum: float | None = None
) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < minimum
        or (maximum is not None and value > maximum)
    ):
        bounds = f" between {minimum:g} and {maximum:g}" if maximum is not None else f" at least {minimum:g}"
        raise ProviderError("virtual_fog_lab", f"{name} must be a finite number{bounds}.", 400)
    return float(value)


class VirtualFogLab:
    def __init__(
        self, database: Any, ifogsim2_runner: IFogSim2Runner | None = None
    ):
        self.database = database
        self.ifogsim2_runner = ifogsim2_runner

    def list_nodes(self) -> dict[str, Any]:
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "nodes": self.database.list_virtual_fog_nodes(),
        }

    def clear_nodes(self) -> dict[str, Any]:
        return {
            "source_mode": "virtual",
            "deleted_count": self.database.clear_virtual_fog_nodes(),
        }

    def generate_nodes(
        self,
        count: Any,
        hardware_profile: Any,
        utilization: Any,
        *,
        overrides: dict[str, Any] | None = None,
        availability_percent: Any = 100,
        failure_probability: Any = 0,
        recovery_probability: Any = 0,
        randomize: Any = False,
        random_seed: Any = None,
    ) -> dict[str, Any]:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 20:
            raise ProviderError("virtual_fog_lab", "count must be an integer between 1 and 20.", 400)
        if hardware_profile not in PROFILES:
            raise ProviderError("virtual_fog_lab", "hardware_profile must be homogeneous, heterogeneous, or edge_cloud.", 400)
        if utilization not in UTILIZATION:
            raise ProviderError("virtual_fog_lab", "utilization must be low, medium, or high.", 400)
        if not isinstance(randomize, bool):
            raise ProviderError("virtual_fog_lab", "randomize must be a boolean.", 400)
        if random_seed is None:
            random_seed = secrets.randbits(32)
        if isinstance(random_seed, bool) or not isinstance(random_seed, int) or not 0 <= random_seed <= 2**32 - 1:
            raise ProviderError("virtual_fog_lab", "random_seed must be an integer between 0 and 4294967295.", 400)
        availability = _number(availability_percent, "availability_percent", maximum=100)
        failure = _number(failure_probability, "failure_probability", maximum=1)
        recovery = _number(recovery_probability, "recovery_probability", maximum=1)
        if failure or recovery:
            raise ProviderError(
                "virtual_fog_lab",
                "Random node failures and recoveries are disabled. Configure initial node availability instead.",
                400,
            )
        if overrides is None:
            overrides = {}
        if not isinstance(overrides, dict):
            raise ProviderError("virtual_fog_lab", "overrides must be an object.", 400)
        allowed = {
            "cpu_cores",
            "ram_mb",
            "storage_gb",
            "network_latency_ms",
            "bandwidth_mbps",
        }
        if set(overrides) - allowed:
            raise ProviderError("virtual_fog_lab", "Unsupported virtual hardware override.", 400)
        normalized_overrides = {}
        for key, value in overrides.items():
            minimum = (
                0 if key in {"network_latency_ms", "bandwidth_mbps"}
                else RANDOM_HARDWARE_BOUNDS[key][0]
            )
            maximum = RANDOM_HARDWARE_BOUNDS[key][1]
            normalized_overrides[key] = _number(value, key, minimum=minimum, maximum=maximum)

        existing = self.database.list_virtual_fog_nodes()
        edge_index = self._largest_name_index(existing, "VFOG-EDGE-")
        cloud_index = self._largest_name_index(existing, "VFOG-CLOUD-")
        rng = random.Random(random_seed)
        nodes = []
        for index in range(count):
            edge_count = (
                1
                if count == 1
                else min(count - 1, max(1, math.ceil(count * 0.8)))
            )
            is_cloud = hardware_profile == "edge_cloud" and index >= edge_count
            device_type = "cloud" if is_cloud else "edge"
            if hardware_profile == "homogeneous":
                hardware = dict(PROFILES["homogeneous"])
            elif hardware_profile == "heterogeneous":
                hardware = dict(PROFILES["heterogeneous"][index % len(PROFILES["heterogeneous"])])
            else:
                hardware = dict(PROFILES["edge_cloud"][device_type])
            if randomize:
                hardware = self._random_hardware(
                    rng, hardware_profile, device_type
                )
            hardware.update(normalized_overrides)
            low, high = UTILIZATION[utilization]
            cpu_utilization = (
                float(low) if low == high else float(rng.randint(low, high))
            )
            ram_utilization = (
                float(low) if low == high else float(rng.randint(low, high))
            )
            if device_type == "cloud":
                cloud_index += 1
                name = f"VFOG-CLOUD-{cloud_index:03d}"
            else:
                edge_index += 1
                name = f"VFOG-EDGE-{edge_index:03d}"
            nodes.append(
                {
                    "node_id": f"vnode-{uuid.uuid4().hex}",
                    "name": name,
                    "hardware_profile": hardware_profile,
                    "experiment_type": EXPERIMENT_TYPE,
                    "provenance": "SIMULATED",
                    "config": {
                        **hardware,
                        "node_type": device_type,
                        "cpu_utilization_percent": cpu_utilization,
                        "ram_utilization_percent": ram_utilization,
                        "cpu_available_cores": round(
                            hardware["cpu_cores"] * (1 - cpu_utilization / 100), 4
                        ),
                        "ram_available_mb": round(
                            hardware["ram_mb"] * (1 - ram_utilization / 100), 2
                        ),
                        "storage_used_gb": 0.0,
                        "storage_free_gb": hardware["storage_gb"],
                        "online": rng.random() * 100 < availability,
                        "availability_percent": availability,
                        "failure_probability": failure,
                        "recovery_probability": recovery,
                        "utilization_profile": utilization,
                        "random_seed": random_seed,
                        "randomized_configuration": randomize,
                        "metric_provenance": "SIMULATED_VIRTUAL_INFRASTRUCTURE",
                    },
                    "created_at": _now(),
                }
            )
        saved = self.database.save_virtual_fog_nodes(nodes)
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "random_seed": random_seed,
            "nodes": saved,
        }

    @staticmethod
    def _largest_name_index(nodes: list[dict[str, Any]], prefix: str) -> int:
        indices = []
        for node in nodes:
            name = node["name"]
            if name.startswith(prefix):
                try:
                    indices.append(int(name[len(prefix):]))
                except ValueError:
                    continue
        return max(indices, default=0)

    @staticmethod
    def _random_hardware(
        rng: random.Random, hardware_profile: str, device_type: str
    ) -> dict[str, int]:
        bounds = RANDOM_HARDWARE_BOUNDS
        if hardware_profile == "edge_cloud":
            bounds = (
                {
                    "cpu_cores": (8, 32),
                    "ram_mb": (16384, 131072),
                    "storage_gb": (512, 4096),
                    "network_latency_ms": (20, 200),
                    "bandwidth_mbps": (100, 10000),
                }
                if device_type == "cloud"
                else {
                    "cpu_cores": (2, 8),
                    "ram_mb": (2048, 32768),
                    "storage_gb": (32, 1024),
                    "network_latency_ms": (1, 40),
                    "bandwidth_mbps": (10, 2000),
                }
            )
        return {key: rng.randint(*limits) for key, limits in bounds.items()}

    def regenerate_nodes(
        self, node_ids: Any, random_seed: Any
    ) -> dict[str, Any]:
        if (
            not isinstance(node_ids, list)
            or not node_ids
            or any(not isinstance(node_id, str) or not node_id for node_id in node_ids)
            or len(set(node_ids)) != len(node_ids)
        ):
            raise ProviderError("virtual_fog_lab", "node_ids must be a non-empty list of unique virtual node IDs.", 400)
        if (
            isinstance(random_seed, bool)
            or not isinstance(random_seed, int)
            or not 0 <= random_seed <= 2**32 - 1
        ):
            raise ProviderError("virtual_fog_lab", "random_seed must be an integer between 0 and 4294967295.", 400)
        all_nodes = self.database.list_virtual_fog_nodes()
        selected = {node["node_id"]: node for node in all_nodes if node["node_id"] in node_ids}
        if len(selected) != len(node_ids):
            raise ProviderError("virtual_fog_lab", "One or more selected virtual devices were not found.", 404)
        rng = random.Random(random_seed)
        regenerated = []
        for node_id in node_ids:
            node = selected[node_id]
            config = dict(node["config"])
            hardware = self._random_hardware(
                rng, node["hardware_profile"], config["node_type"]
            )
            config.update(hardware)
            low, high = UTILIZATION.get(config.get("utilization_profile", "medium"), UTILIZATION["medium"])
            config["cpu_utilization_percent"] = rng.randint(low, high)
            config["ram_utilization_percent"] = rng.randint(low, high)
            config["cpu_available_cores"] = config["cpu_cores"] * (
                1 - config["cpu_utilization_percent"] / 100
            )
            config["ram_available_mb"] = config["ram_mb"] * (
                1 - config["ram_utilization_percent"] / 100
            )
            config["storage_used_gb"] = 0.0
            config["storage_free_gb"] = config["storage_gb"]
            config["online"] = (
                rng.random() * 100 < config.get("availability_percent", 100)
            )
            config["random_seed"] = random_seed
            config["randomized_configuration"] = True
            node["config"] = config
            regenerated.append(node)
        saved = self.database.update_virtual_fog_nodes(regenerated)
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "random_seed": random_seed,
            "nodes": saved,
        }

    def list_observations(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        observations, total = self.database.list_real_measurements(
            limit=limit, offset=offset, source="openaq"
        )
        return {
            "source_mode": "virtual",
            "provenance": "REAL_SENSOR_OBSERVATIONS",
            "observations": observations,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def generate_tasks(
        self,
        *,
        count: Any,
        operations: Any,
        measurement_ids: Any = None,
        random_seed: Any = None,
        observations_per_task: Any = 1,
    ) -> dict[str, Any]:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 500:
            raise ProviderError("virtual_fog_lab", "count must be an integer between 1 and 500.", 400)
        if (
            not isinstance(operations, list)
            or not operations
            or any(not isinstance(item, str) or item not in OPERATIONS for item in operations)
            or len(set(operations)) != len(operations)
        ):
            raise ProviderError("virtual_fog_lab", "Select one or more supported operations without duplicates.", 400)
        if (
            isinstance(observations_per_task, bool)
            or not isinstance(observations_per_task, int)
            or not 1 <= observations_per_task <= 500
        ):
            raise ProviderError(
                "virtual_fog_lab",
                "observations_per_task must be an integer between 1 and 500.",
                400,
            )
        if measurement_ids is not None and (
            not isinstance(measurement_ids, list)
            or not measurement_ids
            or any(
                isinstance(item, bool) or not isinstance(item, int) or item < 1
                for item in measurement_ids
            )
        ):
            raise ProviderError("virtual_fog_lab", "measurement_ids must be a non-empty list of positive integers.", 400)

        if measurement_ids is None:
            observations, total = self.database.list_real_measurements(
                limit=500, offset=0, source="openaq"
            )
            if total == 0:
                raise ProviderError(
                    "virtual_fog_lab",
                    "No stored OpenAQ observations are available. Refresh OpenAQ in Environmental Sensors, then try again.",
                    409,
                )
        else:
            observations = []
            for measurement_id in measurement_ids:
                observation = self.database.get_real_measurement(measurement_id)
                if observation is not None and observation["source"] == "openaq":
                    observations.append(observation)
            if not observations:
                raise ProviderError(
                    "virtual_fog_lab", "Selected observations are not stored OpenAQ measurements.", 409
                )

        if random_seed is not None and (
            isinstance(random_seed, bool)
            or not isinstance(random_seed, int)
            or not 0 <= random_seed <= 2**32 - 1
        ):
            raise ProviderError("virtual_fog_lab", "random_seed must be an integer between 0 and 4294967295.", 400)
        observations = sorted(
            observations,
            key=lambda item: (item["timestamp_utc"], item["measurement_id"]),
        )
        if random_seed is not None:
            random.Random(random_seed).shuffle(observations)
        all_observations, _ = self.database.list_real_measurements(
            limit=500, offset=0, source="openaq"
        )
        tasks = []
        inserted = 0
        for observation in observations:
            for operation in operations:
                if len(tasks) >= count:
                    break
                matching_observations = self._operation_observations(
                    operation, observation, all_observations
                )
                operation_observations = matching_observations[-observations_per_task:]
                if observation["measurement_id"] not in {
                    item["measurement_id"] for item in operation_observations
                }:
                    operation_observations = [
                        observation,
                        *operation_observations[1:],
                    ]
                    operation_observations.sort(
                        key=lambda item: (
                            item["timestamp_utc"],
                            item["measurement_id"],
                        )
                    )
                payload = {
                    "operation": operation,
                    "observations": operation_observations,
                }
                payload_bytes = len(
                    json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
                )
                cpu_cores, base_memory_mb, base_cpu_ms = ESTIMATES[operation]
                payload_mb = payload_bytes / (1024 * 1024)
                observation_count = len(operation_observations)
                memory_mb = base_memory_mb + payload_bytes / 1024 * 1.5
                cpu_estimate = cpu_cores + payload_mb * 4 + max(0, observation_count - 1) * 0.001
                task = {
                    "task_id": f"vtask-{uuid.uuid4().hex}",
                    "measurement_id": observation["measurement_id"],
                    "operation": operation,
                    "source_mode": "virtual",
                    "provenance": "SIMULATED",
                    "experiment_type": EXPERIMENT_TYPE,
                    "source_observation": observation,
                    "input_observations": operation_observations,
                    "input_observation_ids": [
                        item["measurement_id"] for item in operation_observations
                    ],
                    "resource_estimate": {
                        "cpu_cores": round(cpu_estimate, 6),
                        "memory_mb": memory_mb,
                        "storage_mb": round(payload_bytes / 1024, 4),
                        "network_payload_mb": round(payload_mb, 8),
                        "estimated_processing_ms": base_cpu_ms,
                        "payload_bytes": payload_bytes,
                        "observation_count": observation_count,
                        "observations_requested_per_task": observations_per_task,
                        "resource_profile": {
                            "operation_base_cpu_cores": cpu_cores,
                            "operation_base_memory_mb": base_memory_mb,
                            "payload_bytes": payload_bytes,
                            "observation_count": observation_count,
                            "cpu_estimate_formula": (
                                "operation base + serialized payload MB × 4 "
                                "+ 0.001 cores per observation after the first"
                            ),
                            "memory_estimate_formula": (
                                "operation base + serialized payload KiB × 1.5"
                            ),
                        },
                        "method": RESOURCE_PROFILE_VERSION,
                        "calibration_status": "not_calibrated",
                        "label": "estimated requirements; not measured consumption",
                    },
                    "random_seed": random_seed,
                    "created_at": _now(),
                }
                saved, created = self.database.create_virtual_fog_task(task)
                tasks.append(saved)
                inserted += int(created)
            if len(tasks) >= count:
                break
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "tasks": tasks,
            "created_count": inserted,
            "duplicate_count": len(tasks) - inserted,
            "preview": tasks,
            "random_seed": random_seed,
        }

    @staticmethod
    def _operation_observations(
        operation: str,
        observation: dict[str, Any],
        observations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if operation in {
            "air_quality_classification",
            "sensor_data_processing",
            "anomaly_analysis",
            "trend_analysis",
        }:
            matches = [
                item for item in observations
                if item["sensor_id"] == observation["sensor_id"]
                and item["parameter"] == observation["parameter"]
                and item["unit"] == observation["unit"]
            ]
        else:
            matches = [
                item for item in observations
                if item["region"] == observation["region"]
                and item["parameter"] == observation["parameter"]
                and item["unit"] == observation["unit"]
            ]
        if observation["measurement_id"] not in {
            item["measurement_id"] for item in matches
        }:
            matches.append(observation)
        return sorted(
            matches,
            key=lambda item: (item["timestamp_utc"], item["measurement_id"]),
        )

    def list_tasks(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "tasks": self.database.list_virtual_fog_tasks(limit=limit, offset=offset),
            "limit": limit,
            "offset": offset,
        }

    def clear_tasks(self) -> dict[str, Any]:
        return {
            "source_mode": "virtual",
            "deleted_count": self.database.clear_virtual_fog_tasks(),
        }

    def run_experiment(
        self,
        *,
        task_ids: Any,
        algorithms: Any,
        repetitions: Any,
        requirements: Any = None,
        failure_probability: Any = 0,
        recovery_probability: Any = 0,
        adaptive_weights: Any = None,
        selected_node_ids: Any = None,
        random_seed: Any = None,
        processing_repetitions: Any = 1,
        concurrent_tasks: Any = 1,
        engine: Any = "python",
        scheduling_mode: Any = "manual",
        adaptive_objective: Any = "balanced",
        fault_injections: Any = None,
        _canonical_tasks: list[dict[str, Any]] | None = None,
        _canonical_nodes: list[dict[str, Any]] | None = None,
        _simulation_timeout_seconds: int | None = None,
        _experiment_id: str | None = None,
        _persist: bool = True,
        _benchmark_mode: bool = False,
        _ifogsim2_parameters: dict[str, Any] | None = None,
        _ifogsim2_topology: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(engine, str) or engine not in {"python", "ifogsim2"}:
            raise ProviderError(
                "virtual_fog_lab",
                "engine must be either 'python' or 'ifogsim2'.",
                400,
            )
        if scheduling_mode not in {"manual", "adaptive"}:
            raise ProviderError(
                "virtual_fog_lab",
                "scheduling_mode must be 'manual' or 'adaptive'.",
                400,
            )
        if adaptive_objective not in ADAPTIVE_OBJECTIVES:
            raise ProviderError(
                "virtual_fog_lab",
                "adaptive_objective must be balanced, latency, or resource_utilization.",
                400,
            )
        if not isinstance(algorithms, list) or not algorithms or any(
            not isinstance(item, str) or item not in ALGORITHMS for item in algorithms
        ) or len(set(algorithms)) != len(algorithms):
            raise ProviderError("virtual_fog_lab", "Select one or more of the eight existing scheduling algorithms.", 400)
        if isinstance(repetitions, bool) or not isinstance(repetitions, int) or not 1 <= repetitions <= 10:
            raise ProviderError("virtual_fog_lab", "repetitions must be an integer between 1 and 10.", 400)
        all_nodes = (
            _canonical_nodes
            if _canonical_nodes is not None
            else self.database.list_virtual_fog_nodes()
        )
        if not all_nodes:
            raise ProviderError("virtual_fog_lab", "Generate at least one virtual fog device before running an experiment.", 409)
        if selected_node_ids is None:
            nodes = all_nodes
        elif (
            isinstance(selected_node_ids, list)
            and selected_node_ids
            and all(isinstance(item, str) and item for item in selected_node_ids)
            and len(set(selected_node_ids)) == len(selected_node_ids)
        ):
            by_id = {node["node_id"]: node for node in all_nodes}
            if any(node_id not in by_id for node_id in selected_node_ids):
                raise ProviderError("virtual_fog_lab", "One or more selected virtual devices were not found.", 404)
            nodes = [by_id[node_id] for node_id in selected_node_ids]
        else:
            raise ProviderError("virtual_fog_lab", "selected_node_ids must be a non-empty list of unique virtual node IDs.", 400)
        if task_ids is None:
            tasks = (
                _canonical_tasks
                if _canonical_tasks is not None
                else self.database.list_virtual_fog_tasks(limit=100, offset=0)
            )
        elif (
            isinstance(task_ids, list)
            and task_ids
            and all(isinstance(item, str) and item for item in task_ids)
            and len(set(task_ids)) == len(task_ids)
        ):
            if _canonical_tasks is None:
                tasks = self.database.get_virtual_fog_tasks(task_ids)
            else:
                tasks_by_id = {
                    task["task_id"]: task for task in _canonical_tasks
                }
                tasks = [
                    tasks_by_id[task_id]
                    for task_id in task_ids
                    if task_id in tasks_by_id
                ]
        else:
            raise ProviderError("virtual_fog_lab", "task_ids must be a non-empty list of unique virtual task IDs.", 400)
        if task_ids is not None and len(tasks) != len(task_ids):
            raise ProviderError("virtual_fog_lab", "One or more selected virtual tasks were not found.", 404)
        if not tasks:
            raise ProviderError("virtual_fog_lab", "Generate virtual tasks from stored OpenAQ observations before running an experiment.", 409)
        task_limit = 500 if _benchmark_mode or engine == "ifogsim2" else 100
        if len(tasks) > task_limit:
            raise ProviderError(
                "virtual_fog_lab",
                f"Experiments are limited to {task_limit} tasks per matched run.",
                400,
            )
        if requirements is None:
            requirements = {}
        if not isinstance(requirements, dict) or set(requirements) - {
            "cpu_cores", "memory_mb", "storage_mb", "network_payload_mb",
                "network_bandwidth_mbps", "deadline_seconds",
        }:
            raise ProviderError("virtual_fog_lab", "requirements contains unsupported fields.", 400)
        normalized_requirements = {
            key: _number(value, key)
            for key, value in requirements.items()
        }
        if "cpu_cores" in normalized_requirements and normalized_requirements["cpu_cores"] == 0:
            raise ProviderError("virtual_fog_lab", "cpu_cores must be greater than zero.", 400)
        if random_seed is None:
            random_seed = secrets.randbits(32)
        if isinstance(random_seed, bool) or not isinstance(random_seed, int) or not 0 <= random_seed <= 2**32 - 1:
            raise ProviderError("virtual_fog_lab", "random_seed must be an integer between 0 and 4294967295.", 400)
        if (
            isinstance(processing_repetitions, bool)
            or not isinstance(processing_repetitions, int)
            or not 1 <= processing_repetitions <= MAX_PROCESSING_REPETITIONS
        ):
            raise ProviderError("virtual_fog_lab", f"processing_repetitions must be an integer between 1 and {MAX_PROCESSING_REPETITIONS}.", 400)
        if engine == "ifogsim2" and processing_repetitions != 1:
            raise ProviderError(
                "virtual_fog_lab",
                "The iFogSim2 adapter runs one simulation workload per generated task; processing_repetitions must be 1.",
                400,
            )
        if (
            isinstance(concurrent_tasks, bool)
            or not isinstance(concurrent_tasks, int)
            or not 1 <= concurrent_tasks <= 20
        ):
            raise ProviderError(
                "virtual_fog_lab",
                "concurrent_tasks must be an integer between 1 and 20.",
                400,
            )
        normalized_fault_injections = self._validate_fault_injections(
            fault_injections,
            tasks=tasks,
            nodes=nodes,
            concurrent_tasks=concurrent_tasks,
        )
        if normalized_fault_injections and engine != "python":
            raise ProviderError(
                "virtual_fog_lab",
                "Controlled availability fault injection is supported only by the Python simulation engine; iFogSim2 device-failure behavior is not modeled.",
                400,
            )
        if (
            len(tasks) * len(algorithms) * repetitions * processing_repetitions
            > MAX_TOTAL_PROCESSING_OPERATIONS
        ):
            raise ProviderError(
                "virtual_fog_lab",
                f"Task count × algorithms × experiment repetitions × processing repetitions cannot exceed {MAX_TOTAL_PROCESSING_OPERATIONS}.",
                400,
            )
        failure_probability = _number(failure_probability, "failure_probability", maximum=1)
        recovery_probability = _number(recovery_probability, "recovery_probability", maximum=1)
        if failure_probability or recovery_probability:
            raise ProviderError(
                "virtual_fog_lab",
                "Random node failures and recoveries are disabled. Configure initial node availability instead.",
                400,
            )
        try:
            weights = validate_weights(adaptive_weights)
        except ValueError as exc:
            raise ProviderError("virtual_fog_lab", str(exc), 400) from exc
        candidate_algorithms = list(algorithms)
        adaptive_selection = None
        if scheduling_mode == "adaptive":
            adaptive_selection = self._select_adaptive_algorithm(
                tasks=tasks,
                nodes=nodes,
                candidate_algorithms=candidate_algorithms,
                requirements=normalized_requirements,
                weights=weights,
                random_seed=random_seed,
                repeat_index=1,
                processing_repetitions=processing_repetitions,
                concurrent_tasks=concurrent_tasks,
                objective=adaptive_objective,
                fault_injections=normalized_fault_injections,
            )
            algorithms = [adaptive_selection["selected_algorithm"]]
        configuration = {
            "engine": engine,
            "scheduling_mode": scheduling_mode,
            "candidate_algorithms": candidate_algorithms,
            "adaptive_objective": (
                adaptive_objective if scheduling_mode == "adaptive" else None
            ),
            "adaptive_selection": adaptive_selection,
            "prediction": (
                adaptive_selection["prediction"]
                if adaptive_selection is not None
                else prediction_unavailable()
            ),
            "fault_injections": copy.deepcopy(normalized_fault_injections),
            "fault_model": (
                "PRE_DISPATCH_VIRTUAL_AVAILABILITY_TRANSITIONS"
                if normalized_fault_injections
                else None
            ),
            "workload_mode": (
                "SYNTHETIC"
                if tasks[0].get("synthetic_workload") is not None
                else "OPENAQ"
            ),
            "algorithms": algorithms,
            "repetitions": repetitions,
            "processing_repetitions": processing_repetitions,
            "concurrent_tasks": concurrent_tasks,
            "random_seed": random_seed,
            "task_ids": [task["task_id"] for task in tasks],
            "requirements": normalized_requirements,
            "failure_probability": failure_probability,
            "recovery_probability": recovery_probability,
            "adaptive_weights": weights,
            "virtual_nodes": nodes,
            "resource_profile_version": RESOURCE_PROFILE_VERSION,
            "resource_estimates_are_calibrated": False,
            "match_policy": "same_task_order_and_initial_node_state_per_repetition",
        }

        experiment_id = _experiment_id or self._next_experiment_id()
        started = _now()
        input_observations = []
        seen_observations: set[int] = set()
        for task in tasks:
            measurement = task.get("source_observation")
            if not isinstance(measurement, dict):
                continue
            if measurement["measurement_id"] not in seen_observations:
                input_observations.append(measurement)
                seen_observations.add(measurement["measurement_id"])
        if engine == "ifogsim2":
            if self.ifogsim2_runner is None:
                raise ProviderError(
                    "ifogsim2",
                    "The iFogSim2 execution service is not configured.",
                    503,
                )
            try:
                experiment = run_ifogsim2_experiment(
                    self,
                    runner=self.ifogsim2_runner,
                    experiment_id=experiment_id,
                    tasks=tasks,
                    nodes=nodes,
                    algorithms=algorithms,
                    repetitions=repetitions,
                    requirements=normalized_requirements,
                    weights=weights,
                    random_seed=random_seed,
                    concurrent_tasks=concurrent_tasks,
                    configuration=configuration,
                    mips_per_core=self.ifogsim2_runner.mips_per_core,
                    busy_watts_per_core=self.ifogsim2_runner.busy_watts_per_core,
                    idle_watts_per_core=self.ifogsim2_runner.idle_watts_per_core,
                    processing_rate=self.ifogsim2_runner.processing_rate,
                    simulation_timeout_seconds=(
                        _simulation_timeout_seconds
                        or self.ifogsim2_runner.simulation_timeout_seconds
                    ),
                    ifogsim2_parameters=_ifogsim2_parameters,
                    ifogsim2_topology=_ifogsim2_topology,
                )
            except IFogSim2ExecutionError as exc:
                raise ProviderError("ifogsim2", str(exc), exc.status_code) from exc
            except ValueError as exc:
                raise ProviderError("ifogsim2", str(exc), 400) from exc
            if adaptive_selection is not None:
                for run in experiment["results"]["runs"]:
                    run["adaptive_selection"] = adaptive_selection
            return (
                self.database.save_virtual_fog_experiment(experiment)
                if _persist
                else experiment
            )
        runs = []
        for repeat_index in range(1, repetitions + 1):
            for algorithm in algorithms:
                runs.append(
                    self._run_once(
                        algorithm,
                        tasks,
                        nodes,
                        repeat_index,
                        normalized_requirements,
                        weights,
                        random_seed,
                        processing_repetitions,
                        concurrent_tasks,
                        fault_injections=normalized_fault_injections,
                    )
                )
                if adaptive_selection is not None:
                    runs[-1]["adaptive_selection"] = adaptive_selection
        summaries = [self._summarize(algorithm, runs) for algorithm in algorithms]
        ended = _now()
        experiment = {
            "experiment_id": experiment_id,
            "name": experiment_id,
            "engine": "python",
            "experiment_type": EXPERIMENT_TYPE,
            "status": "completed",
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "configuration": configuration,
            "source_observations": input_observations,
            "results": {"algorithms": summaries, "runs": runs},
            "started_at": started,
            "ended_at": ended,
            "created_at": started,
        }
        return (
            self.database.save_virtual_fog_experiment(experiment)
            if _persist
            else experiment
        )

    @staticmethod
    def _available_resources(
        config: dict[str, Any], reservations: dict[str, float]
    ) -> dict[str, float | bool]:
        cpu_total = float(config["cpu_cores"])
        memory_total = float(config["ram_mb"])
        storage_total = float(config["storage_gb"]) * 1024
        bandwidth_total = float(config["bandwidth_mbps"])
        return {
            "online": bool(config["online"]),
            "cpu_total_cores": cpu_total,
            "cpu_available_cores": max(
                0.0,
                cpu_total * (1 - config["cpu_utilization_percent"] / 100)
                - reservations["cpu_cores"],
            ),
            "cpu_reserved_cores": reservations["cpu_cores"],
            "ram_total_mb": memory_total,
            "ram_available_mb": max(
                0.0,
                memory_total * (1 - config["ram_utilization_percent"] / 100)
                - reservations["memory_mb"],
            ),
            "ram_reserved_mb": reservations["memory_mb"],
            "storage_total_mb": storage_total,
            "storage_available_mb": max(
                0.0,
                storage_total
                - float(config.get("storage_used_gb", 0)) * 1024
                - reservations["storage_mb"],
            ),
            "storage_reserved_mb": reservations["storage_mb"],
            "bandwidth_total_mbps": bandwidth_total,
            "bandwidth_available_mbps": max(
                0.0, bandwidth_total - reservations["bandwidth_mbps"]
            ),
            "bandwidth_reserved_mbps": reservations["bandwidth_mbps"],
            "cpu_utilization_percent": min(
                100.0,
                100
                - max(
                    0.0,
                    cpu_total * (1 - config["cpu_utilization_percent"] / 100)
                    - reservations["cpu_cores"],
                )
                / cpu_total
                * 100,
            ),
            "ram_utilization_percent": min(
                100.0,
                100
                - max(
                    0.0,
                    memory_total * (1 - config["ram_utilization_percent"] / 100)
                    - reservations["memory_mb"],
                )
                / memory_total
                * 100,
            ),
        }

    @staticmethod
    def _rejection_reasons(
        eligibility: dict[str, dict[str, Any]],
    ) -> list[str]:
        reasons = {detail["reason"] for detail in eligibility.values()}
        if not reasons or reasons == {"node is offline"}:
            return ["No eligible connected node"]

        labels = []
        for reason in sorted(reasons):
            lowered = reason.lower()
            if "cpu" in lowered or "capacity exceeded" in lowered:
                label = "Insufficient CPU"
            elif "ram" in lowered:
                label = "Insufficient RAM"
            elif "storage" in lowered:
                label = "Insufficient storage"
            elif "bandwidth" in lowered:
                label = "Insufficient bandwidth"
            elif "deadline" in lowered:
                label = "Deadline constraint"
            elif "offline" in lowered:
                label = "No eligible connected node"
            else:
                label = reason
            if label not in labels:
                labels.append(label)
        return labels

    def _select_adaptive_algorithm(
        self,
        *,
        tasks: list[dict[str, Any]],
        nodes: list[dict[str, Any]],
        candidate_algorithms: list[str],
        requirements: dict[str, float],
        weights: dict[str, float],
        random_seed: int,
        repeat_index: int,
        processing_repetitions: int,
        concurrent_tasks: int,
        objective: str,
        fault_injections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        started = time.perf_counter()
        nodes_by_id = {node["node_id"]: node for node in nodes}
        plan_results = {}
        for algorithm in sorted(candidate_algorithms):
            plan = self._run_once(
                algorithm,
                tasks,
                nodes,
                repeat_index,
                requirements,
                weights,
                random_seed,
                processing_repetitions,
                concurrent_tasks,
                plan_only=True,
                fault_injections=fault_injections,
            )
            plan["_nodes"] = nodes_by_id
            plan_results[algorithm] = plan
        decision = score_plan_results(
            plan_results,
            objective=objective,
            features=workload_features(tasks, nodes, requirements),
        )
        decision["selection_duration_ms"] = (
            time.perf_counter() - started
        ) * 1000
        decision["provenance"] = "FOGFLOW_PLAN_ONLY_POLICY_EVALUATION"
        return decision

    @staticmethod
    def _validate_fault_injections(
        value: Any,
        *,
        tasks: list[dict[str, Any]],
        nodes: list[dict[str, Any]],
        concurrent_tasks: int,
    ) -> list[dict[str, Any]]:
        if value is None:
            return []
        if (
            not isinstance(value, list)
            or len(value) > len(tasks)
        ):
            raise ProviderError(
                "virtual_fog_lab",
                "fault_injections must be a list with at most one availability transition per task.",
                400,
            )
        task_indexes = {
            task["task_id"]: index for index, task in enumerate(tasks)
        }
        node_by_id = {node["node_id"]: node for node in nodes}
        available = {
            node_id: bool(node["config"]["online"])
            for node_id, node in node_by_id.items()
        }
        faulted_nodes: set[str] = set()
        normalized = []
        previous_task_index = -1
        seen_tasks = set()
        for index, event in enumerate(value):
            if not isinstance(event, dict) or set(event) != {
                "before_task_id",
                "node_id",
                "available",
            }:
                raise ProviderError(
                    "virtual_fog_lab",
                    f"fault_injections[{index}] requires before_task_id, node_id, and available.",
                    400,
                )
            task_id = event["before_task_id"]
            node_id = event["node_id"]
            target_available = event["available"]
            if (
                not isinstance(task_id, str)
                or task_id not in task_indexes
                or not isinstance(node_id, str)
                or node_id not in node_by_id
                or not isinstance(target_available, bool)
            ):
                raise ProviderError(
                    "virtual_fog_lab",
                    f"fault_injections[{index}] references an unknown task/device or has a non-boolean available value.",
                    400,
                )
            task_index = task_indexes[task_id]
            if (
                task_index % concurrent_tasks != 0
                or task_index <= previous_task_index
                or task_id in seen_tasks
            ):
                raise ProviderError(
                    "virtual_fog_lab",
                    "Fault transitions must target distinct task IDs at the start of a task batch, in workload order.",
                    400,
                )
            if target_available == available[node_id]:
                raise ProviderError(
                    "virtual_fog_lab",
                    f"fault_injections[{index}] does not change availability for device {node_id}.",
                    400,
                )
            if target_available:
                if node_id not in faulted_nodes:
                    raise ProviderError(
                        "virtual_fog_lab",
                        f"Device {node_id} can recover only after an injected outage; initially unavailable devices cannot be brought online.",
                        400,
                    )
                faulted_nodes.remove(node_id)
            else:
                if not node_by_id[node_id]["config"]["online"]:
                    raise ProviderError(
                        "virtual_fog_lab",
                        f"Initially unavailable device {node_id} cannot receive another outage transition.",
                        400,
                    )
                faulted_nodes.add(node_id)
            available[node_id] = target_available
            normalized.append(
                {
                    "before_task_id": task_id,
                    "node_id": node_id,
                    "available": target_available,
                    "event": "NODE_RECOVERED"
                    if target_available
                    else "NODE_UNAVAILABLE",
                    "provenance": "CONTROLLED_SIMULATION_FAULT_INJECTION",
                }
            )
            previous_task_index = task_index
            seen_tasks.add(task_id)
        return normalized

    def _run_once(
        self,
        algorithm: str,
        tasks: list[dict[str, Any]],
        node_records: list[dict[str, Any]],
        repeat_index: int,
        requirements: dict[str, float],
        weights: dict[str, float],
        random_seed: int,
        processing_repetitions: int,
        concurrent_tasks: int,
        plan_only: bool = False,
        fault_injections: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        run_seed = (random_seed + repeat_index) % (2**32)
        state = SchedulerState(run_seed)
        round_robin_offset = 0
        runtime_nodes = [
            {
                **record,
                "config": {**record["config"], "online": record["config"]["online"]},
                "reservations": {
                    "cpu_cores": 0.0,
                    "memory_mb": 0.0,
                    "storage_mb": 0.0,
                    "bandwidth_mbps": 0.0,
                },
            }
            for record in node_records
        ]
        node_totals = {
            node["node_id"]: {"tasks": 0, "cpu": [], "ram": []}
            for node in runtime_nodes
        }
        outcomes_by_task: dict[str, dict[str, Any]] = {}
        reservation_history: list[dict[str, Any]] = []
        overheads: list[float] = []
        processing_durations: list[float] = []
        host_cpu_samples: list[float] = []
        host_memory_samples: list[float] = []
        run_started = time.perf_counter()
        fault_history = []
        fault_events_by_task = {
            item["before_task_id"]: item for item in (fault_injections or [])
        }

        for batch_start in range(0, len(tasks), concurrent_tasks):
            batch = tasks[batch_start : batch_start + concurrent_tasks]
            first_task_id = batch[0]["task_id"]
            fault_event = fault_events_by_task.get(first_task_id)
            if fault_event is not None:
                affected_node = next(
                    node
                    for node in runtime_nodes
                    if node["node_id"] == fault_event["node_id"]
                )
                previous_state = affected_node["config"]["online"]
                affected_node["config"]["online"] = fault_event["available"]
                fault_history.append(
                    {
                        **fault_event,
                        "event": "NODE_RECOVERED"
                        if fault_event["available"]
                        else "NODE_UNAVAILABLE",
                        "before_state": previous_state,
                        "after_state": fault_event["available"],
                        "applied_at_task_boundary": first_task_id,
                        "provenance": "CONTROLLED_SIMULATION_FAULT_INJECTION",
                    }
                )
            accepted_batch: list[dict[str, Any]] = []

            for source_task in batch:
                task_estimate = source_task["resource_estimate"]
                task_requirements = {
                    "cpu_cores": requirements.get(
                        "cpu_cores", task_estimate["cpu_cores"]
                    ),
                    "memory_mb": requirements.get(
                        "memory_mb", task_estimate["memory_mb"]
                    ),
                    "storage_mb": requirements.get(
                        "storage_mb", task_estimate["storage_mb"]
                    ),
                    "network_payload_mb": requirements.get(
                        "network_payload_mb", task_estimate["network_payload_mb"]
                    ),
                    "network_bandwidth_mbps": requirements.get(
                        "network_bandwidth_mbps",
                        task_estimate.get("network_bandwidth_mbps", 0.0),
                    ),
                }
                deadline = requirements.get("deadline_seconds")
                model_task = Task(
                    task_id=f"{source_task['task_id']}-r{repeat_index}",
                    source_sensor_id=(
                        source_task["source_observation"]["sensor_id"]
                        if isinstance(source_task.get("source_observation"), dict)
                        else "synthetic-workload"
                    ),
                    task_type=source_task["operation"],
                    cpu_demand=task_requirements["cpu_cores"],
                    data_size_mb=task_requirements["network_payload_mb"],
                    priority=1,
                    deadline_seconds=deadline,
                    arrival_time=_now(),
                    arrival_clock=0,
                )
                candidates: list[Node] = []
                scheduler_tasks: dict[str, Task] = {}
                eligibility: dict[str, dict[str, Any]] = {}
                scheduling_started = time.perf_counter()

                for record in runtime_nodes:
                    config = record["config"]
                    reserved = record["reservations"]
                    available = self._available_resources(config, reserved)
                    reason = resource_ineligibility_reason(
                        task_requirements, available
                    )
                    eligibility[record["node_id"]] = {
                        "eligible": reason is None,
                        "reason": reason or "eligible",
                        "available_resources_before": available,
                    }
                    if reason is not None:
                        continue

                    background_task_id = f"background-load-{record['node_id']}"
                    queue_ids = []
                    node = Node(
                        node_id=record["node_id"],
                        name=record["name"],
                        node_type=config["node_type"],
                        processing_capacity=float(config["cpu_cores"]),
                        processing_rate=float(config["cpu_cores"]),
                        network_latency_ms=float(config["network_latency_ms"]),
                        online=True,
                        active_task_id=background_task_id,
                    )
                    scheduler_tasks[background_task_id] = Task(
                        task_id=background_task_id,
                        source_sensor_id="virtual-infrastructure",
                        task_type="configured_initial_utilization",
                        cpu_demand=(
                            float(config["cpu_cores"])
                            * config["cpu_utilization_percent"]
                            / 100
                        ),
                        data_size_mb=0,
                        priority=1,
                        deadline_seconds=None,
                        arrival_time=_now(),
                        arrival_clock=0,
                    )
                    for reservation_id, reservation in record.get(
                        "active_reservations", {}
                    ).items():
                        queue_ids.append(reservation_id)
                        scheduler_tasks[reservation_id] = Task(
                            task_id=reservation_id,
                            source_sensor_id="virtual-reservation",
                            task_type="reserved_virtual_task",
                            cpu_demand=reservation["cpu_cores"],
                            data_size_mb=0,
                            priority=1,
                            deadline_seconds=None,
                            arrival_time=_now(),
                            arrival_clock=0,
                        )
                    node.queue = queue_ids
                    if task_requirements["network_payload_mb"] > 0:
                        node.network_latency_ms += (
                            task_requirements["network_payload_mb"]
                            * 8_000
                            / max(float(config["bandwidth_mbps"]), 0.000001)
                        )
                    candidates.append(node)

                scheduler_candidates, scheduler_excluded = eligible_candidates(
                    candidates, scheduler_tasks, model_task, 0
                )
                for node_id, reason in scheduler_excluded.items():
                    eligibility[node_id] = {
                        **eligibility.get(node_id, {}),
                        "eligible": False,
                        "reason": reason,
                    }
                by_node_id = {node["node_id"]: node for node in runtime_nodes}
                selection = None
                explanation = (
                    "No virtual node has sufficient unreserved CPU, RAM, storage, "
                    "network capacity, availability, and deadline."
                )
                if scheduler_candidates:
                    selection, explanation = choose_candidate(
                        algorithm,
                        scheduler_candidates,
                        round_robin_offset,
                        weights,
                        state,
                    )
                    if algorithm in {"round_robin", "weighted_round_robin"}:
                        round_robin_offset += 1
                overhead_ms = (time.perf_counter() - scheduling_started) * 1000
                overheads.append(overhead_ms)

                if selection is None:
                    rejection_reasons = self._rejection_reasons(eligibility)
                    outcomes_by_task[source_task["task_id"]] = {
                        "task_id": source_task["task_id"],
                        "status": "REJECTED",
                        "accepted": False,
                        "rejection_reasons": rejection_reasons,
                        "rejection_reason": "; ".join(rejection_reasons),
                        "assigned_node_id": None,
                        "processing_duration_ms": None,
                        "scheduling_overhead_ms": overhead_ms,
                        "resource_requirements": task_requirements,
                        "excluded_nodes": {
                            node_id: detail["reason"]
                            for node_id, detail in eligibility.items()
                        },
                        "eligibility_decisions": eligibility,
                        **self._task_provenance_fields(source_task),
                        "operation": source_task["operation"],
                        "result": None,
                        "explanation": explanation,
                        "provenance": "SIMULATED",
                    }
                    continue

                chosen = by_node_id[selection.node.node_id]
                reservation_id = (
                    f"{source_task['task_id']}-r{repeat_index}-"
                    f"{len(reservation_history) + 1}"
                )
                resource_amounts = {
                    "cpu_cores": task_requirements["cpu_cores"],
                    "memory_mb": task_requirements["memory_mb"],
                    "storage_mb": task_requirements["storage_mb"],
                    "bandwidth_mbps": task_requirements["network_bandwidth_mbps"],
                }
                before_reservation = self._available_resources(
                    chosen["config"], chosen["reservations"]
                )
                for resource_name, amount in resource_amounts.items():
                    chosen["reservations"][resource_name] += amount
                chosen.setdefault("active_reservations", {})[reservation_id] = {
                    **resource_amounts,
                    "cpu_cores": resource_amounts["cpu_cores"],
                }
                after_reservation = self._available_resources(
                    chosen["config"], chosen["reservations"]
                )
                selected_id = chosen["node_id"]
                for node_id, decision in eligibility.items():
                    if decision["eligible"]:
                        decision["reason"] = (
                            explanation
                            if node_id == selected_id
                            else "eligible but not selected by this scheduler"
                        )
                event = {
                    "event": "RESERVED",
                    "reservation_id": reservation_id,
                    "task_id": source_task["task_id"],
                    "node_id": selected_id,
                    "at": _now(),
                    "resources": resource_amounts,
                    "available_before": before_reservation,
                    "available_after": after_reservation,
                }
                reservation_history.append(event)
                node_totals[selected_id]["cpu"].append(
                    after_reservation["cpu_utilization_percent"]
                )
                node_totals[selected_id]["ram"].append(
                    after_reservation["ram_utilization_percent"]
                )
                accepted_batch.append(
                    {
                        "source_task": source_task,
                        "chosen": chosen,
                        "reservation_id": reservation_id,
                        "resource_amounts": resource_amounts,
                        "requirements": task_requirements,
                        "overhead_ms": overhead_ms,
                        "explanation": explanation,
                        "eligibility": eligibility,
                        "virtual_before": before_reservation,
                        "virtual_reserved": after_reservation,
                    }
                )

            if not accepted_batch:
                continue
            if plan_only:
                for item in accepted_batch:
                    chosen = item["chosen"]
                    reservation_id = item["reservation_id"]
                    for resource_name, amount in item["resource_amounts"].items():
                        chosen["reservations"][resource_name] -= amount
                    chosen["active_reservations"].pop(reservation_id)
                    available_after_release = self._available_resources(
                        chosen["config"], chosen["reservations"]
                    )
                    release_event = {
                        "event": "RELEASED",
                        "reservation_id": reservation_id,
                        "task_id": item["source_task"]["task_id"],
                        "node_id": chosen["node_id"],
                        "at": _now(),
                        "resources": item["resource_amounts"],
                        "available_after": available_after_release,
                    }
                    reservation_history.append(release_event)
                    node_totals[chosen["node_id"]]["tasks"] += 1
                    source_task = item["source_task"]
                    outcomes_by_task[source_task["task_id"]] = {
                        "task_id": source_task["task_id"],
                        "status": "PLANNED",
                        "accepted": True,
                        "rejection_reasons": [],
                        "rejection_reason": None,
                        "assigned_node_id": chosen["node_id"],
                        "processing_duration_ms": None,
                        "scheduling_overhead_ms": item["overhead_ms"],
                        "resource_requirements": item["requirements"],
                        "resource_reservation": {
                            "reservation_id": reservation_id,
                            "resources": item["resource_amounts"],
                            "available_after_reservation": item["virtual_reserved"],
                        },
                        "resource_release": release_event,
                        "excluded_nodes": {
                            node_id: detail["reason"]
                            for node_id, detail in item["eligibility"].items()
                            if not detail["eligible"]
                        },
                        "eligibility_decisions": item["eligibility"],
                        **self._task_provenance_fields(source_task),
                        "operation": source_task["operation"],
                        "result": None,
                        "error": None,
                        "explanation": item["explanation"],
                        "provenance": "SIMULATED",
                    }
                continue

            def execute_batch_item(item: dict[str, Any]) -> dict[str, Any]:
                source_task = item["source_task"]
                host_before = self._host_resource_observation()
                processing_started_at = _now()
                processing_started = time.perf_counter()
                result = None
                execution_error = None
                try:
                    for _ in range(processing_repetitions):
                        result = self._execute_simulated_task(source_task)
                except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                    execution_error = str(exc)
                processing_duration_ms = (
                    time.perf_counter() - processing_started
                ) * 1000
                processing_completed_at = _now()
                host_after = self._host_resource_observation()
                return {
                    "result": result,
                    "error": execution_error,
                    "started_at": processing_started_at,
                    "completed_at": processing_completed_at,
                    "duration_ms": processing_duration_ms,
                    "host_before": host_before,
                    "host_after": host_after,
                }

            with ThreadPoolExecutor(
                max_workers=min(concurrent_tasks, len(accepted_batch))
            ) as executor:
                futures = {
                    executor.submit(execute_batch_item, item): item
                    for item in accepted_batch
                }
                for future in as_completed(futures):
                    item = futures[future]
                    execution = future.result()
                    chosen = item["chosen"]
                    reservation_id = item["reservation_id"]
                    for resource_name, amount in item["resource_amounts"].items():
                        chosen["reservations"][resource_name] -= amount
                    chosen["active_reservations"].pop(reservation_id)
                    available_after_release = self._available_resources(
                        chosen["config"], chosen["reservations"]
                    )
                    release_event = {
                        "event": "RELEASED",
                        "reservation_id": reservation_id,
                        "task_id": item["source_task"]["task_id"],
                        "node_id": chosen["node_id"],
                        "at": _now(),
                        "resources": item["resource_amounts"],
                        "available_after": available_after_release,
                    }
                    reservation_history.append(release_event)
                    processing_durations.append(execution["duration_ms"])
                    for sample in (
                        execution["host_before"],
                        execution["host_after"],
                    ):
                        if sample.get("cpu_percent") is not None:
                            host_cpu_samples.append(sample["cpu_percent"])
                        if sample.get("memory_percent") is not None:
                            host_memory_samples.append(sample["memory_percent"])
                    node_totals[chosen["node_id"]]["tasks"] += 1
                    source_task = item["source_task"]
                    outcomes_by_task[source_task["task_id"]] = {
                        "task_id": source_task["task_id"],
                        "status": (
                            "FAILED" if execution["error"] is not None else "COMPLETED"
                        ),
                        "accepted": True,
                        "rejection_reasons": [],
                        "rejection_reason": None,
                        "assigned_node_id": chosen["node_id"],
                        "processing_started_at": execution["started_at"],
                        "processing_completed_at": execution["completed_at"],
                        "processing_duration_ms": execution["duration_ms"],
                        "scheduling_overhead_ms": item["overhead_ms"],
                        "resource_requirements": item["requirements"],
                        "resource_reservation": {
                            "reservation_id": reservation_id,
                            "resources": item["resource_amounts"],
                            "reserved_at": next(
                                event["at"]
                                for event in reservation_history
                                if event["reservation_id"] == reservation_id
                                and event["event"] == "RESERVED"
                            ),
                            "available_after_reservation": item["virtual_reserved"],
                        },
                        "resource_release": release_event,
                        "excluded_nodes": {
                            node_id: detail["reason"]
                            for node_id, detail in item["eligibility"].items()
                            if not detail["eligible"]
                        },
                        "eligibility_decisions": item["eligibility"],
                        **self._task_provenance_fields(source_task),
                        "operation": source_task["operation"],
                        "result": execution["result"],
                        "error": execution["error"],
                        "explanation": item["explanation"],
                        "host_resource_observations": {
                            "before": execution["host_before"],
                            "after": execution["host_after"],
                            "provenance": "HOST_OBSERVATION",
                        },
                        "virtual_node_resource_observations": {
                            "before": item["virtual_before"],
                            "during_reservation": item["virtual_reserved"],
                            "after_release": available_after_release,
                            "provenance": "SIMULATED_VIRTUAL_INFRASTRUCTURE",
                        },
                        "provenance": "SIMULATED",
                    }

        elapsed_ms = (time.perf_counter() - run_started) * 1000
        outcomes = [outcomes_by_task[task["task_id"]] for task in tasks]
        for outcome in outcomes:
            outcome["retry_count"] = 0
            outcome["retry_history"] = []
        accepted = sum(outcome["accepted"] for outcome in outcomes)
        completed = sum(outcome["status"] == "COMPLETED" for outcome in outcomes)
        failed = sum(outcome["status"] == "FAILED" for outcome in outcomes)
        rejected = sum(outcome["status"] == "REJECTED" for outcome in outcomes)
        pending = sum(
            outcome["status"] in {"PENDING", "NOT_SIMULATED"}
            for outcome in outcomes
        )
        rejection_reason_counts: dict[str, int] = {}
        for outcome in outcomes:
            for reason in set(outcome.get("rejection_reasons", [])):
                rejection_reason_counts[reason] = (
                    rejection_reason_counts.get(reason, 0) + 1
                )
        cpu_samples = [
            value for total in node_totals.values() for value in total["cpu"]
        ]
        ram_samples = [
            value for total in node_totals.values() for value in total["ram"]
        ]
        return {
            "algorithm": algorithm,
            "algorithm_label": ALGORITHM_LABELS[algorithm],
            "repeat_index": repeat_index,
            "concurrent_tasks": concurrent_tasks,
            "provenance": "SIMULATED",
            "task_count": len(tasks),
            "accepted_task_count": accepted,
            "successful_task_count": completed,
            "completed_task_count": completed,
            "failed_task_count": failed,
            "rejected_task_count": rejected,
            "pending_task_count": pending,
            "acceptance_rate_percent": accepted / len(tasks) * 100 if tasks else 0.0,
            "rejection_rate_percent": rejected / len(tasks) * 100 if tasks else 0.0,
            "completion_rate_percent": completed / len(tasks) * 100 if tasks else 0.0,
            "failure_rate_percent": failed / len(tasks) * 100 if tasks else 0.0,
            "rejection_reason_counts": rejection_reason_counts,
            "average_scheduling_overhead_ms": (
                statistics.fmean(overheads) if overheads else None
            ),
            "average_processing_duration_ms": (
                statistics.fmean(processing_durations)
                if processing_durations
                else None
            ),
            "measured_wall_duration_ms": elapsed_ms,
            "simulated_duration_ms": None,
            "throughput_tasks_per_second": (
                completed / (elapsed_ms / 1000) if elapsed_ms > 0 else 0.0
            ),
            "average_cpu_utilization_percent": (
                statistics.fmean(cpu_samples) if cpu_samples else None
            ),
            "average_ram_utilization_percent": (
                statistics.fmean(ram_samples) if ram_samples else None
            ),
            "average_host_cpu_percent": (
                statistics.fmean(host_cpu_samples) if host_cpu_samples else None
            ),
            "average_host_memory_percent": (
                statistics.fmean(host_memory_samples)
                if host_memory_samples
                else None
            ),
            "node_task_counts": {
                node_id: values["tasks"] for node_id, values in node_totals.items()
            },
            "node_cpu_utilization_percent": {
                node_id: statistics.fmean(values["cpu"]) if values["cpu"] else None
                for node_id, values in node_totals.items()
            },
            "node_ram_utilization_percent": {
                node_id: statistics.fmean(values["ram"]) if values["ram"] else None
                for node_id, values in node_totals.items()
            },
            "node_failure_count": 0,
            "node_recovery_count": 0,
            "task_outcomes": outcomes,
            "reservation_history": reservation_history,
            "fault_history": fault_history,
            "retry_policy": (
                "No automatic retry. Fault transitions occur before placement of "
                "unstarted task batches; already-started work is never replayed."
            ),
            "timing_provenance": "MEASURED_ON_HOST_WITH_PERF_COUNTER",
            "resource_provenance": "HOST_OBSERVATION_AND_SIMULATED_VIRTUAL_INFRASTRUCTURE",
        }

    def _execute_simulated_task(self, task: dict[str, Any]) -> dict[str, Any]:
        synthetic_workload = task.get("synthetic_workload")
        if isinstance(synthetic_workload, dict):
            return {
                "handler": "synthetic_workload_descriptor",
                "workload_mode": "SYNTHETIC",
                "synthetic_workload": copy.deepcopy(synthetic_workload),
                "resource_estimate": copy.deepcopy(task["resource_estimate"]),
                "execution_provenance": "SIMULATED",
            }
        source = task["source_observation"]
        observations = task.get("input_observations") or [source]
        valid = [
            item for item in observations
            if isinstance(item.get("value"), (int, float))
            and not isinstance(item.get("value"), bool)
            and math.isfinite(item["value"])
        ]
        if not valid:
            raise ValueError("No finite OpenAQ observations are available for this operation.")
        values = [float(item["value"]) for item in valid]
        operation = task["operation"]
        if operation in {"air_quality_classification", "anomaly_analysis", "trend_analysis"}:
            handler_inputs = (
                valid
                if operation == "air_quality_classification"
                else [source]
            )
            for handler_input in handler_inputs:
                execute_allowed_task(
                    operation,
                    {
                        "parameter": handler_input["parameter"],
                        "value": handler_input["value"],
                        "unit": handler_input["unit"],
                        "timestamp_utc": handler_input["timestamp_utc"],
                        "station_id": handler_input["station_id"],
                    },
                )
        common = {
            "handler": operation,
            "source_observation_ids": [item["measurement_id"] for item in valid],
            "source_sensor_ids": sorted({item["sensor_id"] for item in valid}),
            "source_station_ids": sorted({item["station_id"] for item in valid}),
            "source_timestamps": [item["timestamp_utc"] for item in valid],
            "source_provenance": "OPENAQ_PERSISTED_OBSERVATIONS",
            "execution_provenance": "SIMULATED",
        }
        if operation == "air_quality_classification":
            def classify(item: dict[str, Any]) -> dict[str, Any]:
                parameter = item["parameter"].lower().replace(".", "")
                unit = item["unit"].lower().replace(" ", "")
                thresholds = {
                    ("pm25", "µg/m³"): (12, 35.4, 55.4, 150.4),
                    ("pm25", "ug/m3"): (12, 35.4, 55.4, 150.4),
                    ("pm10", "µg/m³"): (54, 154, 254, 354),
                    ("pm10", "ug/m3"): (54, 154, 254, 354),
                }.get((parameter, unit))
                if thresholds is None:
                    classification, band = "unsupported_parameter_or_unit", None
                else:
                    bands = ("low", "moderate", "high", "very_high", "extreme")
                    index = next(
                        (
                            i
                            for i, threshold in enumerate(thresholds)
                            if float(item["value"]) <= threshold
                        ),
                        len(thresholds),
                    )
                    classification = bands[index]
                    band = {
                        "lower_inclusive": 0 if index == 0 else thresholds[index - 1],
                        "upper_inclusive": (
                            thresholds[index] if index < len(thresholds) else None
                        ),
                    }
                return {
                    "measurement_id": item["measurement_id"],
                    "value": item["value"],
                    "parameter": item["parameter"],
                    "unit": item["unit"],
                    "classification": classification,
                    "threshold_band": band,
                }

            classifications = [classify(item) for item in valid]
            primary = next(
                item
                for item in classifications
                if item["measurement_id"] == source["measurement_id"]
            )
            return {
                **common,
                **primary,
                "classification": primary["classification"],
                "value": source["value"],
                "parameter": source["parameter"],
                "unit": source["unit"],
                "threshold_band": primary["threshold_band"],
                "classifications": classifications,
                "classification_scheme": "descriptive-concentration-bands-v1-not-regulatory-AQI",
            }
        if operation == "anomaly_analysis":
            baseline_values = [
                float(item["value"]) for item in valid
                if item["measurement_id"] != source["measurement_id"]
            ]
            if len(baseline_values) < 3:
                return {
                    **common,
                    "status": "insufficient_baseline",
                    "baseline_count": len(baseline_values),
                    "observation_value": values[-1],
                    "anomaly_score_z": None,
                }
            mean_value = statistics.fmean(baseline_values)
            deviation = statistics.pstdev(baseline_values)
            z_score = (
                (float(source["value"]) - mean_value) / deviation
                if deviation > 0 else None
            )
            return {
                **common,
                "status": "evaluated",
                "baseline_count": len(baseline_values),
                "baseline_mean": mean_value,
                "baseline_population_stddev": deviation,
                "observation_value": float(source["value"]),
                "anomaly_score_z": z_score,
                "anomaly": abs(z_score) >= 3 if z_score is not None else False,
            }
        if operation == "trend_analysis":
            parsed = sorted(
                (
                    datetime.fromisoformat(item["timestamp_utc"].replace("Z", "+00:00")),
                    float(item["value"]),
                )
                for item in valid
            )
            if len(parsed) < 2:
                return {**common, "status": "insufficient_history", "slope_per_hour": None}
            origin = parsed[0][0]
            xs = [(timestamp - origin).total_seconds() / 3600 for timestamp, _ in parsed]
            ys = [value for _, value in parsed]
            mean_x = statistics.fmean(xs)
            mean_y = statistics.fmean(ys)
            denominator = sum((x - mean_x) ** 2 for x in xs)
            slope = (
                sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator
                if denominator > 0 else 0.0
            )
            return {
                **common,
                "status": "calculated",
                "observation_count": len(parsed),
                "slope_per_hour": slope,
                "first_value": ys[0],
                "last_value": ys[-1],
                "change": ys[-1] - ys[0],
                "parameter": source["parameter"],
                "unit": source["unit"],
            }
        if operation == "regional_aggregation":
            return {
                **common,
                "status": "calculated",
                "aggregation": "descriptive_statistics",
                "region": source["region"],
                "parameter": source["parameter"],
                "unit": source["unit"],
                "observation_count": len(values),
                "mean": statistics.fmean(values),
                "median": statistics.median(values),
                "minimum": min(values),
                "maximum": max(values),
            }
        if operation == "sensor_data_processing":
            payload = json.dumps(valid, sort_keys=True, separators=(",", ":"))
            return {
                **common,
                "status": "processed",
                "observation_count": len(values),
                "minimum": min(values),
                "maximum": max(values),
                "mean": statistics.fmean(values),
                "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                "coordinates": {
                    "latitude": source["latitude"],
                    "longitude": source["longitude"],
                },
            }
        raise ValueError(f"Unsupported virtual processing operation: {operation}.")

    @staticmethod
    def _task_provenance_fields(task: dict[str, Any]) -> dict[str, Any]:
        synthetic_workload = task.get("synthetic_workload")
        if isinstance(synthetic_workload, dict):
            return {
                "source_observation_id": None,
                "input_observation_ids": [],
                "workload_mode": "SYNTHETIC",
                "synthetic_workload": copy.deepcopy(synthetic_workload),
            }
        return {
            "source_observation_id": task.get("measurement_id"),
            "input_observation_ids": task.get(
                "input_observation_ids",
                [task["measurement_id"]] if task.get("measurement_id") else [],
            ),
            "workload_mode": "OPENAQ",
        }

    @staticmethod
    def _host_resource_observation() -> dict[str, Any]:
        try:
            memory = psutil.virtual_memory()
            return {
                "cpu_percent": psutil.cpu_percent(interval=None),
                "memory_percent": memory.percent,
                "available_memory_bytes": memory.available,
                "provenance": "HOST_OBSERVATION",
            }
        except psutil.Error as exc:
            return {
                "available": False,
                "reason": str(exc),
                "provenance": "HOST_OBSERVATION_UNAVAILABLE",
            }

    @staticmethod
    def _summarize(algorithm: str, runs: list[dict[str, Any]]) -> dict[str, Any]:
        selected = [run for run in runs if run["algorithm"] == algorithm]
        completed = sum(run["successful_task_count"] for run in selected)
        rejected = sum(run["rejected_task_count"] for run in selected)
        task_count = sum(run["task_count"] for run in selected)
        accepted = sum(run["accepted_task_count"] for run in selected)
        failed = sum(run["failed_task_count"] for run in selected)
        pending = sum(run.get("pending_task_count", 0) for run in selected)
        rejection_reason_counts: dict[str, int] = {}
        for run in selected:
            for outcome in run.get("task_outcomes", []):
                if outcome.get("status") != "REJECTED":
                    continue
                for reason in set(outcome.get("rejection_reasons", [])):
                    rejection_reason_counts[reason] = (
                        rejection_reason_counts.get(reason, 0) + 1
                    )
        numeric_fields = (
            "average_scheduling_overhead_ms",
            "average_processing_duration_ms",
            "average_cpu_utilization_percent",
            "average_ram_utilization_percent",
            "average_host_cpu_percent",
            "average_host_memory_percent",
            "throughput_tasks_per_second",
        )
        summary = {
            "algorithm": algorithm,
            "algorithm_label": ALGORITHM_LABELS[algorithm],
            "repetition_count": len(selected),
            "generated_task_count": max((run["task_count"] for run in selected), default=0),
            "task_count": task_count,
            "accepted_task_count": accepted,
            "successful_task_count": completed,
            "completed_task_count": completed,
            "failed_task_count": sum(run["failed_task_count"] for run in selected),
            "rejected_task_count": rejected,
            "pending_task_count": pending,
            "acceptance_rate_percent": (
                accepted / task_count * 100 if task_count else 0.0
            ),
            "rejection_rate_percent": (
                rejected / task_count * 100 if task_count else 0.0
            ),
            "completion_rate_percent": (
                completed / task_count * 100 if task_count else 0.0
            ),
            "failure_rate_percent": (
                failed / task_count * 100 if task_count else 0.0
            ),
            "rejection_reason_counts": rejection_reason_counts,
            "success_rate_percent": completed / task_count * 100 if task_count else 0,
            "node_failure_count": sum(run["node_failure_count"] for run in selected),
            "node_recovery_count": sum(run["node_recovery_count"] for run in selected),
            "node_task_counts": {},
        }
        for field in numeric_fields:
            values = [run[field] for run in selected if run[field] is not None]
            summary[field] = statistics.fmean(values) if values else None
        all_nodes = {
            node_id
            for run in selected
            for node_id in run["node_task_counts"]
        }
        summary["node_task_counts"] = {
            node_id: sum(run["node_task_counts"].get(node_id, 0) for run in selected)
            for node_id in sorted(all_nodes)
        }
        summary["node_cpu_utilization_percent"] = {
            node_id: statistics.fmean(
                value for run in selected
                if (value := run["node_cpu_utilization_percent"].get(node_id)) is not None
            )
            if any(
                run["node_cpu_utilization_percent"].get(node_id) is not None
                for run in selected
            )
            else None
            for node_id in sorted(all_nodes)
        }
        summary["node_ram_utilization_percent"] = {
            node_id: statistics.fmean(
                value for run in selected
                if (value := run["node_ram_utilization_percent"].get(node_id)) is not None
            )
            if any(
                run["node_ram_utilization_percent"].get(node_id) is not None
                for run in selected
            )
            else None
            for node_id in sorted(all_nodes)
        }
        summary["load_distribution"] = summary["node_task_counts"]
        summary["provenance"] = "SIMULATED"
        return summary

    def _next_experiment_id(self) -> str:
        date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        existing = self.database.list_virtual_fog_experiments(limit=500, offset=0)
        sequence = 1 + sum(
            experiment["name"].startswith(f"FFLAB-{date_prefix}-EXP")
            for experiment in existing
        )
        return f"FFLAB-{date_prefix}-EXP{sequence:03d}"

    def list_experiments(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        experiments = self.database.list_virtual_fog_experiments(
            limit=limit, offset=offset
        )
        for experiment in experiments:
            experiment["results"] = {
                **experiment["results"],
                "runs": [],
            }
        return {
            "source_mode": "virtual",
            "provenance": "SIMULATED",
            "experiments": experiments,
            "limit": limit,
            "offset": offset,
        }

    def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        experiment = self.database.get_virtual_fog_experiment(experiment_id)
        if experiment is None:
            raise ProviderError("virtual_fog_lab", "Virtual experiment not found.", 404)
        return experiment

    def export_csv(self, experiment_id: str) -> str:
        experiment = self.get_experiment(experiment_id)
        rows = []
        for summary in experiment["results"]["algorithms"]:
            runs = [
                run
                for run in experiment["results"]["runs"]
                if run["algorithm"] == summary["algorithm"]
            ]
            for run in runs:
                for outcome in run["task_outcomes"]:
                    rows.append(
                        {
                            "experiment_id": experiment_id,
                            "experiment_type": EXPERIMENT_TYPE,
                            "provenance": "SIMULATED",
                            "algorithm": summary["algorithm"],
                            "algorithm_label": summary["algorithm_label"],
                            "repeat_index": run["repeat_index"],
                            "task_id": outcome["task_id"],
                            "submitted_task_count": run.get(
                                "submitted_task_count", 0
                            ),
                            "operation": outcome["operation"],
                            "source_observation_id": outcome["source_observation_id"],
                            "input_observation_ids": json.dumps(
                                outcome.get("input_observation_ids", []),
                                sort_keys=True,
                            ),
                            "status": outcome["status"],
                            "accepted": outcome["accepted"],
                            "rejection_reason": outcome.get("rejection_reason"),
                            "rejection_reasons": json.dumps(
                                outcome.get("rejection_reasons", []),
                                sort_keys=True,
                            ),
                            "assigned_node_id": outcome["assigned_node_id"],
                            "resource_requirements": json.dumps(
                                outcome.get("resource_requirements", {}),
                                sort_keys=True,
                            ),
                            "resource_reservation": json.dumps(
                                outcome.get("resource_reservation"),
                                sort_keys=True,
                            ),
                            "resource_release": json.dumps(
                                outcome.get("resource_release"),
                                sort_keys=True,
                            ),
                            "processing_started_at": outcome.get("processing_started_at"),
                            "processing_completed_at": outcome.get("processing_completed_at"),
                            "processing_duration_ms": outcome.get("processing_duration_ms"),
                            "scheduling_overhead_ms": outcome[
                                "scheduling_overhead_ms"
                            ],
                            "error": outcome.get("error"),
                            "explanation": outcome.get("explanation", ""),
                            "eligibility_decisions": json.dumps(
                                outcome.get("eligibility_decisions", {}),
                                sort_keys=True,
                            ),
                            "result": json.dumps(outcome.get("result"), sort_keys=True),
                            "engine": experiment.get(
                                "engine",
                                experiment["configuration"].get("engine", "python"),
                            ),
                            "admission_model": run.get("admission_model"),
                            "placement_source": run.get("placement_source"),
                            "topology_source": (
                                experiment.get("provenance_details") or {}
                            ).get("topology_source"),
                            "workload_calibration": run.get("workload_calibration"),
                            "admission_phase": outcome.get("admission_phase"),
                            "selected_node_id": outcome.get("selected_node_id"),
                            "simulated_loop_delay_ms": outcome.get(
                                "simulated_loop_delay_ms"
                            ),
                            "simulated_cpu_execution_ms": outcome.get(
                                "simulated_cpu_execution_ms"
                            ),
                            "minimum_task_cpu_execution_ms": run.get(
                                "simulated_metrics", {}
                            ).get("minimum_task_cpu_execution_ms"),
                            "maximum_task_cpu_execution_ms": run.get(
                                "simulated_metrics", {}
                            ).get("maximum_task_cpu_execution_ms"),
                            "simulated_clock_duration_seconds": run.get(
                                "simulated_metrics", {}
                            ).get("simulated_clock_duration_seconds"),
                            "simulated_makespan_ms": run.get(
                                "simulated_metrics", {}
                            ).get("simulated_makespan_ms"),
                            "simulated_energy_joules": run.get(
                                "simulated_metrics", {}
                            ).get("simulated_energy_joules"),
                            "energy_status": run.get(
                                "metric_availability", {}
                            ).get("simulated_energy_joules", {}).get("status"),
                            "energy_measurement_window": json.dumps(
                                run.get("metric_availability", {})
                                .get("simulated_energy_joules", {})
                                .get("measurement_window"),
                                sort_keys=True,
                            ),
                            "network_usage_byte_seconds": run.get(
                                "simulated_metrics", {}
                            ).get("network_usage_byte_seconds"),
                            "simulated_execution_cost": run.get(
                                "simulated_metrics", {}
                            ).get("simulated_execution_cost"),
                            "execution_cost_status": run.get(
                                "metric_availability", {}
                            ).get("simulated_execution_cost", {}).get("status"),
                            "ifogsim2_device_metrics": json.dumps(
                                (run.get("native_result") or {}).get(
                                    "node_metrics", []
                                ),
                                sort_keys=True,
                            ),
                            "host_java_process_duration_ms": run.get(
                                "host_java_process_duration_ms"
                            ),
                            "simulation_status": run.get("simulation_status"),
                            "run_errors": json.dumps(run.get("errors", []), sort_keys=True),
                        }
                    )
        if not rows:
            return ""
        import csv
        import io

        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue()
