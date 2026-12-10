import copy
import hashlib
import json
import logging
import math
import os
import platform
import random
import secrets
import statistics
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from real_world import ProviderError
from simulation.adaptive_orchestration import (
    ADAPTIVE_OBJECTIVES,
    ADAPTIVE_RUN_ID,
    ADAPTIVE_RUN_LABEL,
)
from simulation.database import SimulationDatabase
from simulation.scheduler import (
    ACO_ANTS_PER_TASK,
    ACO_EVAPORATION_RATE,
    ALGORITHMS,
    ALGORITHM_LABELS,
    PSO_ITERATIONS,
    PSO_PARTICLE_COUNT,
    WEIGHTED_ROUND_ROBIN_SCALE,
    resource_ineligibility_reason,
    validate_weights,
)
from simulation.ifogsim2_engine import PINNED_IFOGSIM2_REVISION
from simulation.virtual_fog_lab import (
    OPERATIONS,
    RESOURCE_PROFILE_VERSION,
    VirtualFogLab,
)


_METRIC_DEFINITIONS = {
    "average_scheduling_overhead_ms": (
        "ms",
        "FOGFLOW_PYTHON_SCHEDULER_HOST_WALL_TIME",
    ),
    "average_processing_duration_ms": ("ms", "PYTHON_HANDLER_HOST_WALL_TIME"),
    "measured_wall_duration_ms": ("ms", "HOST_WALL_TIME"),
    "host_java_process_duration_ms": ("ms", "HOST_WALL_TIME"),
    "simulated_loop_delay_ms": ("ms", "IFOGSIM2_SIMULATION"),
    "simulated_makespan_ms": ("ms", "IFOGSIM2_SIMULATION"),
    "simulated_energy_joules": ("J", "IFOGSIM2_SIMULATION"),
    "network_usage_byte_seconds": ("byte-seconds", "IFOGSIM2_SIMULATION"),
    "simulated_execution_cost": ("configured_cost_units", "IFOGSIM2_SIMULATION"),
    "average_cpu_utilization_percent": (
        "%",
        "SIMULATED_VIRTUAL_NODE_RESOURCE_OBSERVATIONS",
    ),
    "average_ram_utilization_percent": (
        "%",
        "SIMULATED_VIRTUAL_NODE_RESOURCE_OBSERVATIONS",
    ),
}

_IFOG_METRICS = {
    "simulated_loop_delay_ms": "average_loop_delay_ms",
    "simulated_makespan_ms": "simulated_makespan_ms",
    "simulated_energy_joules": "simulated_energy_joules",
    "network_usage_byte_seconds": "network_usage_byte_seconds",
    "simulated_execution_cost": "simulated_execution_cost",
}

_T_95_CRITICAL_VALUES = (
    0.0,
    12.706,
    4.303,
    3.182,
    2.776,
    2.571,
    2.447,
    2.365,
    2.306,
    2.262,
    2.228,
    2.201,
    2.179,
    2.160,
    2.145,
    2.131,
    2.120,
    2.110,
    2.101,
    2.093,
    2.086,
    2.080,
    2.074,
    2.069,
    2.064,
    2.060,
    2.056,
    2.052,
    2.048,
    2.045,
    2.042,
)

_SYNTHETIC_PROFILES = {
    "balanced": {
        "cpu_cores": (0.05, 0.5),
        "memory_mb": (64, 256),
        "storage_mb": (1, 16),
        "network_payload_mb": (0.01, 0.25),
        "network_bandwidth_mbps": (0.5, 5),
        "estimated_processing_ms": (10, 100),
    },
    "traffic_monitoring": {
        "cpu_cores": (0.1, 0.7),
        "memory_mb": (64, 384),
        "storage_mb": (1, 32),
        "network_payload_mb": (0.02, 0.5),
        "network_bandwidth_mbps": (1, 20),
        "estimated_processing_ms": (20, 150),
    },
    "healthcare_monitoring": {
        "cpu_cores": (0.05, 0.5),
        "memory_mb": (128, 512),
        "storage_mb": (2, 32),
        "network_payload_mb": (0.005, 0.2),
        "network_bandwidth_mbps": (0.5, 10),
        "estimated_processing_ms": (15, 120),
    },
    "industrial_iot": {
        "cpu_cores": (0.2, 0.9),
        "memory_mb": (64, 512),
        "storage_mb": (4, 64),
        "network_payload_mb": (0.05, 1.0),
        "network_bandwidth_mbps": (2, 50),
        "estimated_processing_ms": (25, 200),
    },
}

_RESOURCE_CAPACITY_FIELDS = {
    "cpu_cores": "cpu_available_cores",
    "memory_mb": "ram_available_mb",
    "storage_mb": "storage_available_mb",
    "network_bandwidth_mbps": "bandwidth_available_mbps",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint(value: Any) -> str:
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _synthetic_tasks(
    count: int,
    *,
    profile: str,
    seed: int,
    requirements: dict[str, float],
    capacity_nodes: list[dict[str, Any]] | None = None,
    infeasible_task_percentage: float = 0.0,
    max_task_cpu_cores: float | None = None,
) -> list[dict[str, Any]]:
    ranges = _SYNTHETIC_PROFILES[profile]
    rng = random.Random(seed)
    tasks = []
    for index in range(count):
        estimate = {
            "cpu_cores": round(rng.uniform(*ranges["cpu_cores"]), 6),
            "memory_mb": rng.randint(*ranges["memory_mb"]),
            "storage_mb": rng.randint(*ranges["storage_mb"]),
            "network_payload_mb": round(
                rng.uniform(*ranges["network_payload_mb"]), 8
            ),
            "network_bandwidth_mbps": round(
                rng.uniform(*ranges["network_bandwidth_mbps"]), 6
            ),
            "estimated_processing_ms": round(
                rng.uniform(*ranges["estimated_processing_ms"]), 6
            ),
        }
        for field in (
            "cpu_cores",
            "memory_mb",
            "storage_mb",
            "network_payload_mb",
            "network_bandwidth_mbps",
        ):
            if field in requirements:
                estimate[field] = requirements[field]
        task_id = f"synthetic-{seed:010d}-{index + 1:04d}"
        tasks.append(
            {
                "task_id": task_id,
                "operation": "synthetic_workload",
                "source_mode": "synthetic",
                "provenance": "SYNTHETIC",
                "synthetic_workload": {
                    "label": "SYNTHETIC",
                    "profile": profile,
                    "task_index": index + 1,
                    "random_seed": seed,
                    "resource_estimate": copy.deepcopy(estimate),
                    "feasibility_classification": "UNCLASSIFIED",
                    "limiting_resources": [],
                    "target_infeasible": False,
                    "calibration_status": "UNCALIBRATED",
                    "sensor_observation_included": False,
                },
                "resource_estimate": estimate,
            }
        )

    if capacity_nodes is None:
        return tasks

    empty_reservations = {
        "cpu_cores": 0.0,
        "memory_mb": 0.0,
        "storage_mb": 0.0,
        "bandwidth_mbps": 0.0,
    }
    capacity_profiles = [
        {
            "node_id": node["node_id"],
            "resources": VirtualFogLab._available_resources(
                node["config"], empty_reservations
            ),
        }
        for node in capacity_nodes
    ]
    online_profiles = [
        item for item in capacity_profiles if item["resources"]["online"]
    ]
    target_infeasible_count = math.floor(
        count * infeasible_task_percentage / 100 + 0.5
    )
    infeasible_indexes = set(rng.sample(range(count), target_infeasible_count))
    remaining_indexes = [
        index for index in range(count) if index not in infeasible_indexes
    ]

    def task_requirements(estimate: dict[str, Any]) -> dict[str, float]:
        return {
            "cpu_cores": estimate["cpu_cores"],
            "memory_mb": estimate["memory_mb"],
            "storage_mb": estimate["storage_mb"],
            "network_payload_mb": estimate["network_payload_mb"],
            "network_bandwidth_mbps": estimate["network_bandwidth_mbps"],
        }

    pinned = {
        name: value
        for name, value in requirements.items()
        if name in {*_RESOURCE_CAPACITY_FIELDS, "network_payload_mb"}
    }
    pinned_candidates = [
        item
        for item in online_profiles
        if resource_ineligibility_reason(pinned, item["resources"]) is None
    ]

    def best_anchor(candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not candidates:
            return None
        maximums = {
            field: max(
                item["resources"][capacity_field] for item in candidates
            )
            for field, capacity_field in _RESOURCE_CAPACITY_FIELDS.items()
        }
        return max(
            candidates,
            key=lambda item: (
                sum(
                    item["resources"][capacity_field] / maximums[field]
                    for field, capacity_field in _RESOURCE_CAPACITY_FIELDS.items()
                    if maximums[field] > 0
                ),
                item["node_id"],
            ),
        )

    def clamp_to_node(
        estimate: dict[str, Any], node_profile: dict[str, Any]
    ) -> None:
        resources = node_profile["resources"]
        for field, capacity_field in _RESOURCE_CAPACITY_FIELDS.items():
            if field not in requirements:
                estimate[field] = min(
                    estimate[field], resources[capacity_field]
                )
        if (
            "network_payload_mb" not in requirements
            and resources["bandwidth_available_mbps"] <= 0
        ):
            estimate["network_payload_mb"] = 0.0

    def classify(estimate: dict[str, Any]) -> tuple[str, list[str]]:
        if not online_profiles:
            return "INFEASIBLE", ["No eligible connected node"]
        fit_count = 0
        limiting_resources = []
        for item in online_profiles:
            reason = resource_ineligibility_reason(
                task_requirements(estimate), item["resources"]
            )
            if reason is None:
                fit_count += 1
            elif reason not in limiting_resources:
                limiting_resources.append(reason)
        if fit_count == 0:
            return "INFEASIBLE", limiting_resources
        if fit_count < len(online_profiles):
            return "RESOURCE_CONSTRAINED", limiting_resources
        return "FEASIBLE", []

    anchor = best_anchor(pinned_candidates)
    if anchor is not None:
        for task in tasks:
            clamp_to_node(task["resource_estimate"], anchor)

    mutable_fields = [
        field
        for field in _RESOURCE_CAPACITY_FIELDS
        if field not in requirements
        and (
            field != "cpu_cores"
            or max_task_cpu_cores is None
            or max(
                (
                    item["resources"][
                        _RESOURCE_CAPACITY_FIELDS[field]
                    ]
                    for item in online_profiles
                ),
                default=0,
            ) < max_task_cpu_cores
        )
    ]
    if online_profiles and target_infeasible_count and not mutable_fields:
        existing_infeasible = sum(
            classify(task["resource_estimate"])[0] == "INFEASIBLE"
            for task in tasks
        )
        if existing_infeasible < target_infeasible_count:
            raise ProviderError(
                "virtual_fog_benchmark",
                "The requested infeasible-task percentage cannot be generated because all resource requirements are explicitly overridden.",
                400,
            )

    constrained_candidates = [
        (field, item)
        for field in mutable_fields
        for item in pinned_candidates
        if any(
            other["resources"][_RESOURCE_CAPACITY_FIELDS[field]]
            < item["resources"][_RESOURCE_CAPACITY_FIELDS[field]]
            for other in online_profiles
        )
        and (
            max_task_cpu_cores is None
            or field != "cpu_cores"
            or item["resources"][
                _RESOURCE_CAPACITY_FIELDS[field]
            ] <= max_task_cpu_cores
        )
    ]
    constrained_count = min(
        len(remaining_indexes),
        math.floor(len(remaining_indexes) * 0.35 + 0.5),
    )
    constrained_indexes = set(
        rng.sample(remaining_indexes, constrained_count)
        if constrained_candidates
        else []
    )

    for index, task in enumerate(tasks):
        estimate = task["resource_estimate"]
        requested_infeasible = index in infeasible_indexes
        focus_field = None
        if requested_infeasible and online_profiles and mutable_fields:
            focus_field = rng.choice(mutable_fields)
            capacity_field = _RESOURCE_CAPACITY_FIELDS[focus_field]
            maximum_capacity = max(
                item["resources"][capacity_field]
                for item in online_profiles
            )
            if focus_field == "cpu_cores" and max_task_cpu_cores is not None:
                maximum_capacity = max(
                    (
                        item["resources"][capacity_field]
                        for item in online_profiles
                        if item["resources"][capacity_field]
                        < max_task_cpu_cores
                    ),
                    default=-1,
                )
            estimate[focus_field] = max(
                maximum_capacity * 1.1,
                maximum_capacity + 0.001,
            )
            if focus_field == "network_bandwidth_mbps":
                estimate["network_payload_mb"] = max(
                    estimate["network_payload_mb"], 0.001
                )
        elif index in constrained_indexes and constrained_candidates:
            focus_field, node_profile = rng.choice(constrained_candidates)
            clamp_to_node(estimate, node_profile)
            capacity_field = _RESOURCE_CAPACITY_FIELDS[focus_field]
            minimum_capacity = min(
                item["resources"][capacity_field]
                for item in online_profiles
            )
            maximum_capacity = node_profile["resources"][capacity_field]
            estimate[focus_field] = (
                minimum_capacity + maximum_capacity
            ) / 2
            if focus_field == "network_bandwidth_mbps":
                estimate["network_payload_mb"] = max(
                    estimate["network_payload_mb"], 0.001
                )

        task["synthetic_workload"]["resource_estimate"] = copy.deepcopy(
            estimate
        )
        classification, limiting_resources = classify(estimate)
        task["synthetic_workload"].update(
            {
                "feasibility_classification": classification,
                "limiting_resources": limiting_resources,
                "target_infeasible": requested_infeasible,
                "generation_basis": (
                    "selected topology resource availability before task reservations"
                ),
            }
        )
        if focus_field is not None:
            task["synthetic_workload"]["constraint_dimension"] = focus_field
    return tasks


def _expand_device_templates(
    templates: list[dict[str, Any]], count: int, seed: int
) -> list[dict[str, Any]]:
    devices = [copy.deepcopy(node) for node in templates[:count]]
    for index in range(len(devices), count):
        template = templates[index % len(templates)]
        device = copy.deepcopy(template)
        digest = hashlib.sha256(
            f"{seed}:{template['node_id']}:{index}".encode("utf-8")
        ).hexdigest()[:16]
        device["node_id"] = f"benchmark-device-{digest}"
        device["name"] = f"{template['name']}-SCALE-{index + 1:03d}"
        device["benchmark_template_source_node_id"] = template["node_id"]
        device["provenance"] = "SYNTHETIC_DEVICE_CONFIGURATION"
        devices.append(device)
    return devices


def _finite_number(value: Any, path: str, *, minimum: float = 0.0) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < minimum
    ):
        raise ProviderError(
            "virtual_fog_benchmark",
            f"{path} must be a finite number greater than or equal to {minimum:g}.",
            400,
        )
    return float(value)


def _validate_requirements(value: Any) -> dict[str, float]:
    allowed = {
        "cpu_cores",
        "memory_mb",
        "storage_mb",
        "network_payload_mb",
        "network_bandwidth_mbps",
        "deadline_seconds",
    }
    if not isinstance(value, dict) or set(value) - allowed:
        raise ProviderError(
            "virtual_fog_benchmark",
            "requirements contains unsupported fields.",
            400,
        )
    result = {
        key: _finite_number(item, key)
        for key, item in value.items()
    }
    for key in ("cpu_cores", "deadline_seconds"):
        if key in result and result[key] == 0:
            raise ProviderError(
                "virtual_fog_benchmark",
                f"{key} must be greater than zero.",
                400,
            )
    return result


def _metric_value(run: dict[str, Any], engine: str, name: str) -> float | None:
    if engine == "ifogsim2":
        metric_name = _IFOG_METRICS.get(name)
        if metric_name is not None:
            availability = run.get("metric_availability", {}).get(metric_name, {})
            value = run.get("simulated_metrics", {}).get(metric_name)
            if not availability.get("available"):
                return None
        elif name == "host_java_process_duration_ms":
            value = run.get(name)
        elif name == "average_scheduling_overhead_ms":
            value = run.get(name)
        else:
            return None
    else:
        if name not in {
            "average_scheduling_overhead_ms",
            "average_processing_duration_ms",
            "measured_wall_duration_ms",
            "average_cpu_utilization_percent",
            "average_ram_utilization_percent",
        }:
            return None
        value = run.get(name)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        return None
    return float(value)


def _confidence_summary(values: list[float]) -> dict[str, Any]:
    count = len(values)
    if not count:
        return {
            "sample_count": 0,
            "mean": None,
            "median": None,
            "minimum": None,
            "maximum": None,
            "standard_deviation": None,
            "confidence_interval_95": None,
        }
    mean = statistics.fmean(values)
    deviation = statistics.stdev(values) if count > 1 else None
    interval = None
    if deviation is not None:
        degrees_of_freedom = min(count - 1, len(_T_95_CRITICAL_VALUES) - 1)
        margin = (
            _T_95_CRITICAL_VALUES[degrees_of_freedom]
            * deviation
            / math.sqrt(count)
        )
        interval = [mean - margin, mean + margin]
    return {
        "sample_count": count,
        "mean": round(mean, 6),
        "median": round(statistics.median(values), 6),
        "minimum": round(min(values), 6),
        "maximum": round(max(values), 6),
        "standard_deviation": (
            round(deviation, 6) if deviation is not None else None
        ),
        "confidence_interval_95": (
            [round(value, 6) for value in interval]
            if interval is not None
            else None
        ),
    }


class VirtualFogBenchmarkManager:
    def __init__(
        self,
        database: SimulationDatabase,
        lab: VirtualFogLab,
        *,
        logger: logging.Logger | None = None,
    ):
        self.database = database
        self.lab = lab
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.RLock()
        self._active_id: str | None = None
        self.database.mark_interrupted_virtual_fog_benchmarks(_now())

    def start(self, request: dict[str, Any]) -> dict[str, Any]:
        configuration, nodes, tasks, observations = self._prepare(request)
        benchmark_id = f"VFL-BENCH-{uuid.uuid4()}"
        started_at = _now()
        total_runs = (
            len(configuration["scale_profiles"])
            * len(configuration["engines"])
            * (len(configuration["algorithms"]) + int(configuration["include_adaptive"]))
            * configuration["repetitions"]
            * len(configuration["fault_scenarios"])
        )
        initial_summary = self._summarize([], configuration)
        with self._lock:
            if self._active_id is not None:
                active = self.database.get_virtual_fog_benchmark(self._active_id)
                if active is not None and active["status"] == "running":
                    raise ProviderError(
                        "virtual_fog_benchmark",
                        "A Virtual Fog benchmark suite is already running.",
                        409,
                    )
            self.database.create_virtual_fog_benchmark(
                benchmark_id,
                configuration=configuration,
                workload=tasks,
                source_observations=observations,
                total_runs=total_runs,
                started_at=started_at,
            )
            self._active_id = benchmark_id
            worker = threading.Thread(
                target=self._run,
                args=(
                    benchmark_id,
                    configuration,
                    nodes,
                    tasks,
                    initial_summary,
                ),
                name=f"virtual-fog-benchmark-{benchmark_id[-8:]}",
                daemon=True,
            )
            worker.start()
        return self.get(benchmark_id)

    def _prepare(
        self, request: dict[str, Any]
    ) -> tuple[
        dict[str, Any],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        allowed = {
            "engines",
            "algorithms",
            "repetitions",
            "random_seed",
            "selected_node_ids",
            "selected_task_ids",
            "device_count",
            "task_count",
            "workload_profile",
            "workload_mode",
            "synthetic_profile",
            "infeasible_task_percentage",
            "scale_profiles",
            "requirements",
            "adaptive_weights",
            "concurrent_tasks",
            "simulation_timeout_seconds",
            "ifogsim2_parameters",
            "include_adaptive",
            "adaptive_objective",
            "fault_injections",
        }
        if not isinstance(request, dict) or set(request) - allowed:
            raise ProviderError(
                "virtual_fog_benchmark",
                "Unsupported Virtual Fog benchmark configuration field.",
                400,
            )

        engines = request.get("engines", ["python"])
        if (
            not isinstance(engines, list)
            or not engines
            or any(not isinstance(engine, str) for engine in engines)
            or len(set(engines)) != len(engines)
            or any(engine not in {"python", "ifogsim2"} for engine in engines)
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "engines must select python, ifogsim2, or both without duplicates.",
                400,
            )
        algorithms = request.get("algorithms")
        if (
            not isinstance(algorithms, list)
            or not algorithms
            or any(not isinstance(algorithm, str) for algorithm in algorithms)
            or len(set(algorithms)) != len(algorithms)
            or any(algorithm not in ALGORITHMS for algorithm in algorithms)
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "Select one or more unique existing scheduling algorithms.",
                400,
            )
        include_adaptive = request.get("include_adaptive", False)
        if not isinstance(include_adaptive, bool):
            raise ProviderError(
                "virtual_fog_benchmark",
                "include_adaptive must be a boolean.",
                400,
            )
        adaptive_objective = request.get("adaptive_objective", "balanced")
        if adaptive_objective not in ADAPTIVE_OBJECTIVES:
            raise ProviderError(
                "virtual_fog_benchmark",
                "adaptive_objective must be balanced, latency, or resource_utilization.",
                400,
            )
        repetitions = request.get("repetitions", 1)
        if (
            isinstance(repetitions, bool)
            or not isinstance(repetitions, int)
            or not 1 <= repetitions <= 10
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "repetitions must be an integer from 1 to 10.",
                400,
            )
        seed = request.get("random_seed")
        if seed is None:
            seed = secrets.randbits(32)
        if (
            isinstance(seed, bool)
            or not isinstance(seed, int)
            or not 0 <= seed <= 2**32 - 1
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "random_seed must be an integer from 0 to 4294967295.",
                400,
            )
        concurrent_tasks = request.get("concurrent_tasks", 1)
        if (
            isinstance(concurrent_tasks, bool)
            or not isinstance(concurrent_tasks, int)
            or not 1 <= concurrent_tasks <= 20
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "concurrent_tasks must be an integer from 1 to 20.",
                400,
            )
        simulation_timeout = request.get(
            "simulation_timeout_seconds",
            self.lab.ifogsim2_runner.simulation_timeout_seconds
            if self.lab.ifogsim2_runner is not None
            else 2_000,
        )
        if (
            isinstance(simulation_timeout, bool)
            or not isinstance(simulation_timeout, int)
            or not 1 <= simulation_timeout <= 3_600
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "simulation_timeout_seconds must be a whole number from 1 to 3600.",
                400,
            )
        raw_ifogsim2_parameters = request.get("ifogsim2_parameters", {})
        if not isinstance(raw_ifogsim2_parameters, dict) or set(
            raw_ifogsim2_parameters
        ) - {
            "mips_per_core",
            "busy_watts_per_core",
            "idle_watts_per_core",
            "processing_rate",
        }:
            raise ProviderError(
                "virtual_fog_benchmark",
                "ifogsim2_parameters contains unsupported fields.",
                400,
            )
        runner = self.lab.ifogsim2_runner
        ifogsim2_parameters = {
            "mips_per_core": (
                runner.mips_per_core if runner is not None else 1_000
            ),
            "busy_watts_per_core": (
                runner.busy_watts_per_core if runner is not None else 10.0
            ),
            "idle_watts_per_core": (
                runner.idle_watts_per_core if runner is not None else 2.0
            ),
            "processing_rate": (
                runner.processing_rate if runner is not None else 0.0
            ),
        }
        if "mips_per_core" in raw_ifogsim2_parameters:
            mips = raw_ifogsim2_parameters["mips_per_core"]
            if (
                isinstance(mips, bool)
                or not isinstance(mips, int)
                or not 1 <= mips <= 1_000_000
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "mips_per_core must be an integer from 1 to 1000000.",
                    400,
                )
            ifogsim2_parameters["mips_per_core"] = mips
        for field in (
            "busy_watts_per_core",
            "idle_watts_per_core",
            "processing_rate",
        ):
            if field in raw_ifogsim2_parameters:
                ifogsim2_parameters[field] = _finite_number(
                    raw_ifogsim2_parameters[field], field
                )
        if (
            ifogsim2_parameters["idle_watts_per_core"] <= 0
            or ifogsim2_parameters["busy_watts_per_core"]
            < ifogsim2_parameters["idle_watts_per_core"]
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "Power parameters require busy_watts_per_core >= idle_watts_per_core > 0.",
                400,
            )

        selected_node_ids = request.get("selected_node_ids")
        if (
            not isinstance(selected_node_ids, list)
            or not selected_node_ids
            or len(selected_node_ids) > 20
            or any(
                not isinstance(node_id, str) or not node_id
                for node_id in selected_node_ids
            )
            or len(set(selected_node_ids)) != len(selected_node_ids)
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "selected_node_ids must contain 1 to 20 unique virtual device template IDs.",
                400,
            )
        all_nodes = {
            node["node_id"]: node
            for node in self.database.list_virtual_fog_nodes()
        }
        if any(node_id not in all_nodes for node_id in selected_node_ids):
            raise ProviderError(
                "virtual_fog_benchmark",
                "One or more selected virtual devices were not found.",
                404,
            )
        workload_mode = request.get("workload_mode", "openaq")
        if not isinstance(workload_mode, str) or workload_mode not in {
            "openaq",
            "synthetic",
        }:
            raise ProviderError(
                "virtual_fog_benchmark",
                "workload_mode must be 'openaq' or 'synthetic'.",
                400,
            )
        infeasible_task_percentage = _finite_number(
            request.get("infeasible_task_percentage", 15),
            "infeasible_task_percentage",
        )
        if infeasible_task_percentage > 100:
            raise ProviderError(
                "virtual_fog_benchmark",
                "infeasible_task_percentage must be between 0 and 100.",
                400,
            )
        workload_profile = request.get("workload_profile", "selected_mix")
        synthetic_profile = request.get("synthetic_profile", "balanced")
        requirements = _validate_requirements(
            request.get("requirements", {})
        )
        eligible_tasks = []
        if workload_mode == "openaq":
            selected_task_ids = request.get("selected_task_ids")
            if (
                not isinstance(selected_task_ids, list)
                or not selected_task_ids
                or len(selected_task_ids) > 1_000
                or any(
                    not isinstance(task_id, str) or not task_id
                    for task_id in selected_task_ids
                )
                or len(set(selected_task_ids)) != len(selected_task_ids)
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "OpenAQ mode requires 1 to 1000 unique persisted task IDs.",
                    400,
                )
            found_tasks = self.database.get_virtual_fog_tasks(selected_task_ids)
            task_by_id = {task["task_id"]: task for task in found_tasks}
            if len(task_by_id) != len(selected_task_ids):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "One or more selected generated tasks were not found.",
                    404,
                )
            if not isinstance(workload_profile, str) or workload_profile not in {
                "selected_mix",
                *OPERATIONS,
            }:
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "workload_profile must be selected_mix or a supported OpenAQ task operation.",
                    400,
                )
            eligible_tasks = [
                task_by_id[task_id]
                for task_id in selected_task_ids
                if workload_profile == "selected_mix"
                or task_by_id[task_id]["operation"] == workload_profile
            ]
            if not eligible_tasks:
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "The selected OpenAQ workload profile has no matching persisted tasks.",
                    400,
                )
        else:
            if "selected_task_ids" in request:
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "Synthetic mode does not accept persisted task IDs; use OpenAQ mode for observation-derived workloads.",
                    400,
                )
            if (
                not isinstance(synthetic_profile, str)
                or synthetic_profile not in _SYNTHETIC_PROFILES
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "synthetic_profile must be balanced, traffic_monitoring, healthcare_monitoring, or industrial_iot.",
                    400,
                )

        raw_scale_profiles = request.get("scale_profiles")
        if raw_scale_profiles is None:
            default_task_count = request.get(
                "task_count",
                min(10, len(eligible_tasks))
                if workload_mode == "openaq"
                else 10,
            )
            default_device_count = request.get("device_count", len(selected_node_ids))
            raw_scale_profiles = [
                {
                    "name": f"tasks-{default_task_count}-devices-{default_device_count}",
                    "task_count": default_task_count,
                    "device_count": default_device_count,
                }
            ]
        if (
            not isinstance(raw_scale_profiles, list)
            or not raw_scale_profiles
            or len(raw_scale_profiles) > 20
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "scale_profiles must contain between 1 and 20 profiles.",
                400,
            )
        scale_profiles = []
        names = set()
        for index, profile in enumerate(raw_scale_profiles):
            if not isinstance(profile, dict) or set(profile) - {
                "name",
                "task_count",
                "device_count",
            }:
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "Each scale profile must contain only name, task_count, and device_count.",
                    400,
                )
            name = profile.get("name", f"profile-{index + 1}")
            normalized_name = name.strip() if isinstance(name, str) else name
            task_count = profile.get("task_count")
            device_count = profile.get("device_count")
            task_limit = 500
            if (
                not isinstance(name, str)
                or not name.strip()
                or normalized_name in names
                or isinstance(task_count, bool)
                or not isinstance(task_count, int)
                or not 1 <= task_count <= task_limit
                or isinstance(device_count, bool)
                or not isinstance(device_count, int)
                or not 1 <= device_count <= 50
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    f"Scale profiles need unique names, task counts from 1 to {task_limit}, and device counts from 1 to 50.",
                    400,
                )
            if workload_mode == "openaq" and task_count > min(
                500, len(eligible_tasks)
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "OpenAQ scale profiles cannot exceed the matching persisted task count or 500 tasks.",
                    400,
                )
            names.add(normalized_name)
            scale_profiles.append(
                {
                    "profile_id": f"profile-{index + 1}",
                    "name": normalized_name,
                    "task_count": task_count,
                    "device_count": device_count,
                }
            )

        max_task_count = max(profile["task_count"] for profile in scale_profiles)
        max_device_count = max(profile["device_count"] for profile in scale_profiles)
        template_nodes = [
            copy.deepcopy(all_nodes[node_id]) for node_id in selected_node_ids
        ]
        nodes = _expand_device_templates(template_nodes, max_device_count, seed)
        if workload_mode == "synthetic":
            tasks = _synthetic_tasks(
                max_task_count,
                profile=synthetic_profile,
                seed=seed,
                requirements=requirements,
                capacity_nodes=nodes,
                infeasible_task_percentage=infeasible_task_percentage,
                max_task_cpu_cores=(
                    1.0 if "ifogsim2" in engines else None
                ),
            )
            selected_task_ids = [task["task_id"] for task in tasks]
        else:
            canonical_tasks = copy.deepcopy(eligible_tasks)
            if max_task_count < len(canonical_tasks):
                canonical_tasks = random.Random(seed).sample(
                    canonical_tasks, max_task_count
                )
            tasks = canonical_tasks
            selected_task_ids = [task["task_id"] for task in tasks]

        fault_injections = request.get("fault_injections", [])
        if fault_injections is None:
            fault_injections = []
        if not isinstance(fault_injections, list):
            raise ProviderError(
                "virtual_fog_benchmark",
                "fault_injections must be a list of controlled task-boundary transitions.",
                400,
            )
        if fault_injections:
            if (
                len(scale_profiles) != 1
                or engines != ["python"]
            ):
                raise ProviderError(
                    "virtual_fog_benchmark",
                    "Controlled fault comparisons require exactly one scale profile and the Python engine only; iFogSim2 does not model device-failure injection.",
                    400,
                )
            fault_injections = self.lab._validate_fault_injections(
                fault_injections,
                tasks=tasks[: scale_profiles[0]["task_count"]],
                nodes=nodes[: scale_profiles[0]["device_count"]],
                concurrent_tasks=concurrent_tasks,
            )
            fault_injections = [
                {
                    "before_task_id": item["before_task_id"],
                    "node_id": item["node_id"],
                    "available": item["available"],
                }
                for item in fault_injections
            ]

        for profile in scale_profiles:
            profile_tasks = tasks[: profile["task_count"]]
            profile_nodes = nodes[: profile["device_count"]]
            profile["workload_fingerprint"] = _fingerprint(profile_tasks)
            profile["device_configuration_fingerprint"] = _fingerprint(
                profile_nodes
            )

        try:
            adaptive_weights = validate_weights(
                request.get("adaptive_weights")
            )
        except ValueError as exc:
            raise ProviderError(
                "virtual_fog_benchmark", str(exc), 400
            ) from exc

        run_algorithm_count = len(algorithms) + int(include_adaptive)
        fault_scenario_count = 2 if fault_injections else 1
        total_runs = (
            len(scale_profiles)
            * len(engines)
            * run_algorithm_count
            * repetitions
            * fault_scenario_count
        )
        total_task_runs = sum(
            profile["task_count"] for profile in scale_profiles
        ) * len(engines) * run_algorithm_count * repetitions * fault_scenario_count
        if (
            total_runs > 200
            or total_task_runs > 100_000
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "The suite exceeds the 200-run or 100,000-task-run safety limit.",
                400,
            )
        workload_fingerprint = _fingerprint(tasks)
        device_fingerprint = _fingerprint(nodes)
        configuration = {
            "engines": engines,
            "algorithms": algorithms,
            "include_adaptive": include_adaptive,
            "adaptive_objective": adaptive_objective,
            "adaptive_candidate_algorithms": (
                list(ALGORITHMS) if include_adaptive else []
            ),
            "fault_injections": copy.deepcopy(fault_injections),
            "fault_scenarios": (
                ["baseline", "fault_injected"]
                if fault_injections
                else ["baseline"]
            ),
            "algorithm_configuration": {
                "adaptive_weights": adaptive_weights,
                "weighted_round_robin_scale": WEIGHTED_ROUND_ROBIN_SCALE,
                "aco_ants_per_task": ACO_ANTS_PER_TASK,
                "aco_evaporation_rate": ACO_EVAPORATION_RATE,
                "pso_particle_count": PSO_PARTICLE_COUNT,
                "pso_iterations": PSO_ITERATIONS,
                "other_parameters": "Existing scheduler defaults; not modified by benchmarking.",
            },
            "repetitions": repetitions,
            "random_seed": seed,
            "workload_mode": workload_mode.upper(),
            "synthetic_profile": (
                synthetic_profile if workload_mode == "synthetic" else None
            ),
            "infeasible_task_percentage": (
                infeasible_task_percentage
                if workload_mode == "synthetic"
                else None
            ),
            "generated_feasibility_counts": (
                dict(
                    Counter(
                        task["synthetic_workload"][
                            "feasibility_classification"
                        ]
                        for task in tasks
                    )
                )
                if workload_mode == "synthetic"
                else None
            ),
            "scale_profiles": copy.deepcopy(scale_profiles),
            "run_seed_policy": (
                "same base seed per matched algorithm/engine; base seed + repetition index - 1"
            ),
            "scheduler_state_seed_policy": (
                "run seed + 1 modulo 2^32, matching Virtual Fog Lab's existing repetition behavior"
            ),
            "selected_node_ids": [node["node_id"] for node in nodes],
            "device_count": len(nodes),
            "device_template_ids": selected_node_ids,
            "device_configuration_mode": (
                "selected virtual device templates are deterministically cloned in memory when a profile exceeds the selected template count; no virtual node records are created"
            ),
            "device_configuration_snapshot": copy.deepcopy(nodes),
            "selected_task_ids": [task["task_id"] for task in tasks],
            "task_count": len(tasks),
            "workload_profile": workload_profile,
            "workload_profile_mapping": (
                "OpenAQ mode uses only selected persisted observations and tasks. Synthetic mode creates resource/work descriptors only; it creates no observation IDs, sensor readings, or OpenAQ records."
            ),
            "synthetic_workload_provenance": (
                {
                    "label": "SYNTHETIC",
                    "profile": synthetic_profile,
                    "meaning": "Uncalibrated computational-envelope profile only; not a validated traffic, healthcare, or industrial workload model.",
                    "sensor_observations_generated": False,
                }
                if workload_mode == "synthetic"
                else None
            ),
            "engine_versions": {
                "python": {
                    "engine": "FogFlow Virtual Fog Lab",
                    "resource_profile_version": RESOURCE_PROFILE_VERSION,
                },
                "ifogsim2": {
                    "upstream_revision": PINNED_IFOGSIM2_REVISION,
                    "adapter_schema_version": "1.0",
                },
            },
            "host_environment": {
                "operating_system": platform.platform(),
                "machine": platform.machine(),
                "processor": platform.processor() or None,
                "logical_cpu_count": os.cpu_count(),
            },
            "host_measurement_caveat": (
                "Host-side Python and Java durations may vary with machine load and are not simulator-time metrics."
            ),
            "requirements": requirements,
            "concurrent_tasks": concurrent_tasks,
            "ifogsim2_simulation_timeout_seconds": simulation_timeout,
            "ifogsim2_parameters": ifogsim2_parameters,
            "python_execution_model": (
                "Existing Python handlers with per-batch resource reservation and release; host duration is measured."
            ),
            "ifogsim2_execution_model": (
                "FogFlow scheduler placement plan followed by iFogSim2 request-order admission and simulation; "
                "simulated timing/energy are not host measurements."
            ),
            "workload_fingerprint": workload_fingerprint,
            "device_configuration_fingerprint": device_fingerprint,
            "scale_profiles": scale_profiles,
            "workload_mode": workload_mode,
            "synthetic_profile": synthetic_profile
            if workload_mode == "synthetic"
            else None,
            "engine_versions": {
                "ifogsim2_revision": PINNED_IFOGSIM2_REVISION,
                "python_resource_profile": RESOURCE_PROFILE_VERSION,
            },
            "benchmark_configuration_fingerprint": _fingerprint(
                {
                    "workload_fingerprint": workload_fingerprint,
                    "device_configuration_fingerprint": device_fingerprint,
                    "engines": engines,
                    "algorithms": algorithms,
                    "include_adaptive": include_adaptive,
                    "adaptive_objective": adaptive_objective,
                    "adaptive_candidate_algorithms": (
                        list(ALGORITHMS) if include_adaptive else []
                    ),
                    "fault_injections": fault_injections,
                    "repetitions": repetitions,
                    "random_seed": seed,
                    "requirements": requirements,
                    "adaptive_weights": adaptive_weights,
                    "concurrent_tasks": concurrent_tasks,
                    "ifogsim2_simulation_timeout_seconds": simulation_timeout,
                    "ifogsim2_parameters": ifogsim2_parameters,
                }
            ),
            "placement_fingerprint_method": (
                "SHA-256 of ordered task_id/selected_node_id pairs; rejected scheduler decisions use null."
            ),
            "match_policy": (
                "Canonical task and node snapshots reused for every run; scheduler reservations and random state reset per run."
            ),
        }
        observations = []
        seen_observations = set()
        for task in tasks:
            source_observation = task.get("source_observation")
            task_observations = (
                [source_observation, *task.get("input_observations", [])]
                if isinstance(source_observation, dict)
                else []
            )
            for observation in task_observations:
                measurement_id = observation["measurement_id"]
                if measurement_id not in seen_observations:
                    observations.append(copy.deepcopy(observation))
                    seen_observations.add(measurement_id)
        return configuration, nodes, tasks, observations

    def preview_synthetic_workload(
        self,
        *,
        count: Any,
        profile: Any,
        random_seed: Any,
        requirements: Any = None,
        capacity_nodes: list[dict[str, Any]] | None = None,
        infeasible_task_percentage: Any = 0,
        max_task_cpu_cores: float | None = None,
    ) -> dict[str, Any]:
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or not 1 <= count <= 500
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "Synthetic workload count must be an integer from 1 to 500.",
                400,
            )
        if (
            not isinstance(profile, str)
            or profile not in _SYNTHETIC_PROFILES
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "synthetic_profile must be balanced, traffic_monitoring, healthcare_monitoring, or industrial_iot.",
                400,
            )
        if (
            isinstance(random_seed, bool)
            or not isinstance(random_seed, int)
            or not 0 <= random_seed <= 2**32 - 1
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "random_seed must be an integer from 0 to 4294967295.",
                400,
            )
        normalized_requirements = _validate_requirements(requirements or {})
        normalized_infeasible_percentage = _finite_number(
            infeasible_task_percentage, "infeasible_task_percentage"
        )
        if normalized_infeasible_percentage > 100:
            raise ProviderError(
                "virtual_fog_benchmark",
                "infeasible_task_percentage must be between 0 and 100.",
                400,
            )
        if capacity_nodes is not None and (
            not isinstance(capacity_nodes, list)
            or any(
                not isinstance(node, dict)
                or not isinstance(node.get("node_id"), str)
                or not isinstance(node.get("config"), dict)
                for node in capacity_nodes
            )
        ):
            raise ProviderError(
                "virtual_fog_benchmark",
                "capacity_nodes must contain valid simulated node configurations.",
                400,
            )
        if normalized_infeasible_percentage > 0 and capacity_nodes is None:
            raise ProviderError(
                "virtual_fog_benchmark",
                "Select a simulated topology before generating topology-specific infeasible tasks.",
                400,
            )
        tasks = _synthetic_tasks(
            count,
            profile=profile,
            seed=random_seed,
            requirements=normalized_requirements,
            capacity_nodes=capacity_nodes,
            infeasible_task_percentage=normalized_infeasible_percentage,
            max_task_cpu_cores=max_task_cpu_cores,
        )
        feasibility_counts = dict(
            Counter(
                task["synthetic_workload"]["feasibility_classification"]
                for task in tasks
            )
        )
        return {
            "source_mode": "virtual",
            "provenance": "SYNTHETIC",
            "profile": profile,
            "random_seed": random_seed,
            "requirements": normalized_requirements,
            "infeasible_task_percentage": normalized_infeasible_percentage,
            "feasibility_counts": feasibility_counts,
            "workload_fingerprint": _fingerprint(tasks),
            "tasks": tasks,
        }

    def _run(
        self,
        benchmark_id: str,
        configuration: dict[str, Any],
        nodes: list[dict[str, Any]],
        tasks: list[dict[str, Any]],
        initial_summary: dict[str, Any],
    ) -> None:
        runs: list[dict[str, Any]] = []
        completed_runs = 0
        total_runs = (
            len(configuration["scale_profiles"])
            * len(configuration["engines"])
            * (len(configuration["algorithms"]) + int(configuration["include_adaptive"]))
            * configuration["repetitions"]
            * len(configuration["fault_scenarios"])
        )
        current_engine = None
        current_algorithm = None
        current_repeat = None
        status = "running"
        error = None
        ended_at = None
        try:
            algorithm_runs = [
                (algorithm, "manual")
                for algorithm in configuration["algorithms"]
            ]
            if configuration["include_adaptive"]:
                algorithm_runs.append((ADAPTIVE_RUN_ID, "adaptive"))
            fault_scenarios = configuration["fault_scenarios"]
            for scale_profile in configuration["scale_profiles"]:
                profile_nodes = nodes[: scale_profile["device_count"]]
                profile_tasks = tasks[: scale_profile["task_count"]]
                for engine in configuration["engines"]:
                    for repeat_index in range(
                        1, configuration["repetitions"] + 1
                    ):
                        run_seed = (
                            configuration["random_seed"] + repeat_index - 1
                        ) % 2**32
                        for algorithm, scheduling_mode in algorithm_runs:
                            for fault_scenario in fault_scenarios:
                                active_fault_injections = (
                                    configuration["fault_injections"]
                                    if fault_scenario == "fault_injected"
                                    else []
                                )
                                scenario_suffix = (
                                    f":{fault_scenario}"
                                    if configuration["fault_injections"]
                                    else ""
                                )
                                run_id = (
                                    f"{benchmark_id}:{scale_profile['profile_id']}:"
                                    f"{engine}:{algorithm}{scenario_suffix}:r{repeat_index}"
                                )
                                current_engine = engine
                                current_algorithm = algorithm
                                current_repeat = repeat_index
                                self._write(
                                    benchmark_id,
                                    runs,
                                    total_runs,
                                    completed_runs,
                                    current_engine,
                                    current_algorithm,
                                    current_repeat,
                                    initial_summary,
                                    error=None,
                                    ended_at=None,
                                )
                                try:
                                    experiment = self.lab.run_experiment(
                                        task_ids=[
                                            task["task_id"]
                                            for task in profile_tasks
                                        ],
                                        algorithms=(
                                            configuration[
                                                "adaptive_candidate_algorithms"
                                            ]
                                            if scheduling_mode == "adaptive"
                                            else [algorithm]
                                        ),
                                        repetitions=1,
                                        requirements=configuration["requirements"],
                                        adaptive_weights=configuration[
                                            "algorithm_configuration"
                                        ]["adaptive_weights"],
                                        selected_node_ids=[
                                            node["node_id"]
                                            for node in profile_nodes
                                        ],
                                        random_seed=run_seed,
                                        processing_repetitions=1,
                                        concurrent_tasks=configuration[
                                            "concurrent_tasks"
                                        ],
                                        engine=engine,
                                        scheduling_mode=scheduling_mode,
                                        adaptive_objective=configuration[
                                            "adaptive_objective"
                                        ],
                                        fault_injections=active_fault_injections,
                                        _canonical_tasks=profile_tasks,
                                        _canonical_nodes=profile_nodes,
                                        _simulation_timeout_seconds=(
                                            configuration[
                                                "ifogsim2_simulation_timeout_seconds"
                                            ]
                                            if engine == "ifogsim2"
                                            else None
                                        ),
                                        _experiment_id=(
                                            f"{benchmark_id}-{scale_profile['profile_id']}-"
                                            f"{engine}-{algorithm}-{fault_scenario}-r{repeat_index}"
                                        ),
                                        _persist=False,
                                        _benchmark_mode=True,
                                        _ifogsim2_parameters=configuration[
                                            "ifogsim2_parameters"
                                        ],
                                    )
                                    engine_run = experiment["results"]["runs"][0]
                                    engine_status = experiment["status"]
                                    run_status = (
                                        "failed"
                                        if engine_status == "failed"
                                        or engine_run.get("simulation_status")
                                        == "failed"
                                        else "partial"
                                        if engine_status == "partial"
                                        else "completed"
                                    )
                                    decorated = self._decorate_run(
                                        engine_run,
                                        run_id=run_id,
                                        engine=engine,
                                        status=run_status,
                                        repeat_index=repeat_index,
                                        run_seed=run_seed,
                                        scheduler_seed=(run_seed + 1) % 2**32,
                                        workload_fingerprint=scale_profile[
                                            "workload_fingerprint"
                                        ],
                                        engine_error=experiment.get("errors", []),
                                    )
                                    decorated["scale_profile_id"] = (
                                        scale_profile["profile_id"]
                                    )
                                    decorated["scale_profile"] = (
                                        scale_profile["name"]
                                    )
                                    decorated["device_count"] = (
                                        scale_profile["device_count"]
                                    )
                                    decorated["engine_version"] = (
                                        configuration["engine_versions"].get(engine)
                                    )
                                    decorated["topology"] = copy.deepcopy(
                                        experiment.get("topology")
                                    )
                                    decorated["provenance_details"] = copy.deepcopy(
                                        experiment.get("provenance_details")
                                    )
                                    decorated["fault_scenario"] = fault_scenario
                                    decorated["fault_injections"] = copy.deepcopy(
                                        active_fault_injections
                                    )
                                    decorated["scheduling_mode"] = scheduling_mode
                                    decorated["selected_algorithm"] = decorated.get(
                                        "algorithm"
                                    )
                                    if scheduling_mode == "adaptive":
                                        decorated["algorithm"] = ADAPTIVE_RUN_ID
                                        decorated["algorithm_label"] = ADAPTIVE_RUN_LABEL
                                        decorated["adaptive_objective"] = (
                                            configuration["adaptive_objective"]
                                        )
                                except Exception as exc:
                                    self.logger.exception(
                                        "Virtual Fog benchmark run %s failed.",
                                        run_id,
                                    )
                                    decorated = self._failed_run(
                                        run_id=run_id,
                                        engine=engine,
                                        algorithm=algorithm,
                                        repeat_index=repeat_index,
                                        run_seed=run_seed,
                                        task_count=len(profile_tasks),
                                        workload_fingerprint=scale_profile[
                                            "workload_fingerprint"
                                        ],
                                        error=str(exc),
                                    )
                                    decorated["scale_profile_id"] = (
                                        scale_profile["profile_id"]
                                    )
                                    decorated["scale_profile"] = (
                                        scale_profile["name"]
                                    )
                                    decorated["device_count"] = (
                                        scale_profile["device_count"]
                                    )
                                    decorated["engine_version"] = (
                                        configuration["engine_versions"].get(engine)
                                    )
                                    decorated["fault_scenario"] = fault_scenario
                                    decorated["fault_injections"] = copy.deepcopy(
                                        active_fault_injections
                                    )
                                    decorated["scheduling_mode"] = scheduling_mode
                                    decorated["selected_algorithm"] = None
                                    if scheduling_mode == "adaptive":
                                        decorated["adaptive_objective"] = (
                                            configuration["adaptive_objective"]
                                        )
                                runs.append(decorated)
                                completed_runs += 1
                                summary = self._summarize(runs, configuration)
                                self._write(
                                    benchmark_id,
                                    runs,
                                    total_runs,
                                    completed_runs,
                                    None if completed_runs == total_runs else current_engine,
                                    None if completed_runs == total_runs else current_algorithm,
                                    None if completed_runs == total_runs else current_repeat,
                                    summary,
                                    error=None,
                                    ended_at=None,
                                )
            failures = sum(run["status"] == "failed" for run in runs)
            partials = sum(run["status"] == "partial" for run in runs)
            status = (
                "failed"
                if failures == len(runs)
                else "partial"
                if failures or partials
                else "completed"
            )
        except Exception as exc:
            self.logger.exception(
                "Virtual Fog benchmark suite %s failed outside an individual run.",
                benchmark_id,
            )
            error = str(exc)
            status = "partial" if runs else "failed"
        finally:
            ended_at = _now()
            final_summary = self._summarize(runs, configuration)
            try:
                self._write(
                    benchmark_id,
                    runs,
                    total_runs,
                    completed_runs,
                    None,
                    None,
                    None,
                    final_summary,
                    error=error,
                    ended_at=ended_at,
                    status=status,
                    progress_percent=100.0
                    if completed_runs == total_runs
                    else (completed_runs / total_runs * 100.0),
                )
            except Exception as exc:
                self.logger.exception(
                    "Unable to persist final Virtual Fog benchmark state for %s.",
                    benchmark_id,
                )
                try:
                    self._write(
                        benchmark_id,
                        runs,
                        total_runs,
                        completed_runs,
                        None,
                        None,
                        None,
                        final_summary,
                        error=f"Final benchmark persistence failed: {exc}",
                        ended_at=ended_at,
                        status="failed",
                        progress_percent=(
                            completed_runs / total_runs * 100.0
                            if total_runs
                            else 0.0
                        ),
                    )
                except Exception:
                    self.logger.exception(
                        "Retrying final Virtual Fog benchmark persistence failed for %s.",
                        benchmark_id,
                    )
            finally:
                with self._lock:
                    if self._active_id == benchmark_id:
                        self._active_id = None

    def _write(
        self,
        benchmark_id: str,
        runs: list[dict[str, Any]],
        total_runs: int,
        completed_runs: int,
        current_engine: str | None,
        current_algorithm: str | None,
        current_repeat: int | None,
        summary: dict[str, Any],
        *,
        error: str | None,
        ended_at: str | None,
        status: str = "running",
        progress_percent: float | None = None,
    ) -> None:
        percent = (
            completed_runs / total_runs * 100.0
            if progress_percent is None and total_runs
            else float(progress_percent or 0.0)
        )
        self.database.update_virtual_fog_benchmark(
            benchmark_id,
            status=status,
            completed_runs=completed_runs,
            progress_percent=percent,
            current_engine=current_engine,
            current_algorithm=current_algorithm,
            current_repeat_index=current_repeat,
            runs=runs,
            summary=summary,
            error=error,
            ended_at=ended_at,
            updated_at=_now(),
        )

    @staticmethod
    def _plan_for_run(
        engine: str, run: dict[str, Any]
    ) -> list[dict[str, Any]]:
        plan = run.get("placement_plan")
        if isinstance(plan, list):
            return [
                {
                    "task_id": item["task_id"],
                    "selected_node_id": item.get("selected_node_id"),
                }
                for item in plan
            ]
        return [
            {
                "task_id": outcome["task_id"],
                "selected_node_id": outcome.get(
                    "selected_node_id", outcome.get("assigned_node_id")
                ),
            }
            for outcome in run.get("task_outcomes", [])
        ]

    @classmethod
    def _decorate_run(
        cls,
        engine_run: dict[str, Any],
        *,
        run_id: str,
        engine: str,
        status: str,
        repeat_index: int,
        run_seed: int,
        scheduler_seed: int,
        workload_fingerprint: str,
        engine_error: list[dict[str, Any]],
    ) -> dict[str, Any]:
        run = copy.deepcopy(engine_run)
        run["run_id"] = run_id
        run["engine"] = engine
        run["status"] = status
        run["repeat_index"] = repeat_index
        run["random_seed"] = run_seed
        run["scheduler_seed"] = scheduler_seed
        run["workload_fingerprint"] = workload_fingerprint
        run["engine_errors"] = engine_error
        plan = cls._plan_for_run(engine, run)
        run["placement_plan"] = plan
        run["placement_plan_fingerprint"] = _fingerprint(plan) if plan else None
        distribution = Counter(
            item["selected_node_id"]
            for item in plan
            if item.get("selected_node_id") is not None
        )
        run["placement_distribution"] = dict(sorted(distribution.items()))
        run["devices_used_count"] = len(distribution)
        run["scheduling_decision_count"] = len(plan)
        return run

    @staticmethod
    def _failed_run(
        *,
        run_id: str,
        engine: str,
        algorithm: str,
        repeat_index: int,
        run_seed: int,
        task_count: int,
        workload_fingerprint: str,
        error: str,
    ) -> dict[str, Any]:
        return {
            "run_id": run_id,
            "engine": engine,
            "algorithm": algorithm,
            "algorithm_label": ALGORITHM_LABELS.get(
                algorithm, ADAPTIVE_RUN_LABEL
            ),
            "scheduling_mode": "adaptive"
            if algorithm == ADAPTIVE_RUN_ID
            else "manual",
            "selected_algorithm": None,
            "repeat_index": repeat_index,
            "random_seed": run_seed,
            "workload_fingerprint": workload_fingerprint,
            "status": "failed",
            "task_count": task_count,
            "accepted_task_count": None,
            "rejected_task_count": None,
            "completed_task_count": None,
            "failed_task_count": None,
            "placement_plan": [],
            "placement_plan_fingerprint": None,
            "placement_distribution": {},
            "devices_used_count": 0,
            "scheduling_decision_count": 0,
            "simulated_metrics": {},
            "metric_availability": {},
            "error": error,
            "task_outcomes": [],
        }

    @staticmethod
    def _summarize(
        runs: list[dict[str, Any]], configuration: dict[str, Any]
    ) -> dict[str, Any]:
        scale_profiles = configuration.get("scale_profiles") or [
            {
                "profile_id": "profile-1",
                "name": "default",
                "task_count": configuration.get("task_count", 0),
                "device_count": configuration.get("device_count", 0),
            }
        ]
        fault_scenarios = configuration.get("fault_scenarios") or ["baseline"]
        algorithms = list(configuration["algorithms"])
        if configuration.get("include_adaptive"):
            algorithms.append(ADAPTIVE_RUN_ID)
        group_keys = [
            (scale_profile, engine, algorithm, fault_scenario)
            for scale_profile in scale_profiles
            for engine in configuration["engines"]
            for algorithm in algorithms
            for fault_scenario in fault_scenarios
        ]
        groups = []
        for scale_profile, engine, algorithm, fault_scenario in group_keys:
            selected = [
                run
                for run in runs
                if run["engine"] == engine
                and run["algorithm"] == algorithm
                and run.get("fault_scenario", "baseline") == fault_scenario
                and run.get("scale_profile_id", "profile-1")
                == scale_profile["profile_id"]
            ]
            valid = [
                run for run in selected if run["status"] in {"completed", "partial"}
            ]
            task_total = sum(run["task_count"] for run in valid)
            accepted = sum(run["accepted_task_count"] or 0 for run in valid)
            rejected = sum(run["rejected_task_count"] or 0 for run in valid)
            completed = sum(run["completed_task_count"] or 0 for run in valid)
            failed_tasks = sum(run["failed_task_count"] or 0 for run in valid)
            pending_tasks = sum(
                run.get("pending_task_count", 0) for run in valid
            )
            rejection_reason_counts: Counter[str] = Counter()
            for run in valid:
                rejection_reason_counts.update(
                    run.get("rejection_reason_counts", {})
                )
            metric_names = tuple(_METRIC_DEFINITIONS)
            metric_statistics = {}
            metric_availability = {}
            for name in metric_names:
                values = [
                    value
                    for run in valid
                    if (value := _metric_value(run, engine, name)) is not None
                ]
                stats = _confidence_summary(values)
                unit, source = _METRIC_DEFINITIONS[name]
                metric_statistics[name] = {**stats, "unit": unit}
                if engine == "ifogsim2" and name in _IFOG_METRICS:
                    native_name = _IFOG_METRICS[name]
                    statuses = [
                        run.get("metric_availability", {})
                        .get(native_name, {})
                        .get("status", "UNAVAILABLE")
                        for run in valid
                    ]
                    reasons = sorted({
                        run.get("metric_availability", {})
                        .get(native_name, {})
                        .get("reason")
                        for run in valid
                        if run.get("metric_availability", {})
                        .get(native_name, {})
                        .get("reason")
                    })
                    if not values:
                        metric_status = (
                            "INCOMPLETE"
                            if "INCOMPLETE" in statuses
                            else "UNAVAILABLE"
                        )
                    elif "INCOMPLETE" in statuses:
                        metric_status = "INCOMPLETE"
                    elif "UNAVAILABLE" in statuses:
                        metric_status = "PARTIAL"
                    else:
                        metric_status = "COMPLETE"
                    metric_availability[name] = {
                        "available": bool(values),
                        "status": metric_status,
                        "unit": unit,
                        "source": source,
                        "reason": "; ".join(reasons) if reasons else None,
                        "sample_count": len(values),
                    }
                else:
                    metric_availability[name] = {
                        "available": bool(values),
                        "status": "AVAILABLE" if values else "UNAVAILABLE",
                        "unit": unit,
                        "source": source,
                        "reason": None if values else "No valid run metric samples.",
                        "sample_count": len(values),
                    }
            placement_counts: Counter[str] = Counter()
            for run in selected:
                placement_counts.update(run.get("placement_distribution", {}))
            groups.append(
                {
                    "scale_profile_id": scale_profile["profile_id"],
                    "scale_profile": scale_profile["name"],
                    "device_count": scale_profile["device_count"],
                    "configured_task_count": scale_profile["task_count"],
                    "engine": engine,
                    "algorithm": algorithm,
                    "algorithm_label": ALGORITHM_LABELS.get(
                        algorithm, ADAPTIVE_RUN_LABEL
                    ),
                    "scheduling_mode": "adaptive"
                    if algorithm == ADAPTIVE_RUN_ID
                    else "manual",
                    "adaptive_objective": (
                        configuration.get("adaptive_objective")
                        if algorithm == ADAPTIVE_RUN_ID
                        else None
                    ),
                    "fault_scenario": fault_scenario,
                    "configured_run_count": configuration["repetitions"],
                    "successful_run_count": sum(
                        run["status"] == "completed" for run in selected
                    ),
                    "partial_run_count": sum(
                        run["status"] == "partial" for run in selected
                    ),
                    "failed_run_count": sum(
                        run["status"] == "failed" for run in selected
                    ),
                    "valid_run_count": len(valid),
                    "task_count": task_total if valid else None,
                    "accepted_task_count": accepted if valid else None,
                    "rejected_task_count": rejected if valid else None,
                    "completed_task_count": completed if valid else None,
                    "failed_task_count": failed_tasks if valid else None,
                    "pending_task_count": pending_tasks if valid else None,
                    "acceptance_rate_percent": (
                        round(accepted / task_total * 100, 6)
                        if task_total
                        else None
                    ),
                    "rejection_rate_percent": (
                        round(rejected / task_total * 100, 6)
                        if task_total
                        else None
                    ),
                    "completion_rate_percent": (
                        round(completed / task_total * 100, 6)
                        if task_total
                        else None
                    ),
                    "failure_rate_percent": (
                        round(failed_tasks / task_total * 100, 6)
                        if task_total
                        else None
                    ),
                    "rejection_reason_counts": dict(
                        sorted(rejection_reason_counts.items())
                    ),
                    "placement_distribution": dict(sorted(placement_counts.items())),
                    "devices_used_count_mean": _confidence_summary(
                        [
                            float(run["devices_used_count"])
                            for run in valid
                        ]
                    ),
                    "scheduling_decision_count": sum(
                        run.get("scheduling_decision_count", 0)
                        for run in valid
                    ),
                    "load_distribution_provenance": (
                        "PLACEMENT_PLAN_COUNTS_NOT_RESOURCE_UTILIZATION"
                    ),
                    "admission_model": ", ".join(sorted({
                        run.get("admission_model")
                        for run in selected
                        if run.get("admission_model")
                    })) or None,
                    "placement_sources": sorted({
                        run.get("placement_source")
                        for run in selected
                        if run.get("placement_source")
                    }),
                    "topology_sources": sorted({
                        (run.get("provenance_details") or {}).get(
                            "topology_source"
                        )
                        for run in selected
                        if (run.get("provenance_details") or {}).get(
                            "topology_source"
                        )
                    }),
                    "workload_calibrations": sorted({
                        run.get("workload_calibration")
                        for run in selected
                        if run.get("workload_calibration")
                    }),
                    "statistics": metric_statistics,
                    "metric_availability": metric_availability,
                }
            )

        same_plan_groups = defaultdict(set)
        for run in runs:
            fingerprint = run.get("placement_plan_fingerprint")
            if fingerprint:
                same_plan_groups[
                    (
                        run.get("scale_profile_id"),
                        run["engine"],
                        run["repeat_index"],
                        run.get("fault_scenario", "baseline"),
                        fingerprint,
                    )
                ].add(run["algorithm"])
        identical_plans = [
            {
                "scale_profile_id": profile_id,
                "scale_profile": next(
                    (
                        item["name"]
                        for item in scale_profiles
                        if item["profile_id"] == profile_id
                    ),
                    None,
                ),
                "engine": engine,
                "repeat_index": repeat_index,
                "fault_scenario": fault_scenario,
                "placement_plan_fingerprint": fingerprint,
                "algorithms": sorted(algorithms),
            }
            for (
                profile_id,
                engine,
                repeat_index,
                fault_scenario,
                fingerprint,
            ), algorithms in sorted(
                same_plan_groups.items()
            )
            if len(algorithms) > 1
        ]
        run_lookup = {
            (
                run["engine"],
                run["algorithm"],
                run["repeat_index"],
                run.get("scale_profile_id", "profile-1"),
                run.get("fault_scenario", "baseline"),
            ): run
            for run in runs
        }
        engine_comparisons = []
        if len(configuration["engines"]) > 1:
            for scale_profile in scale_profiles:
                for algorithm in algorithms:
                    for repeat_index in range(
                        1, configuration["repetitions"] + 1
                    ):
                        profile_id = scale_profile["profile_id"]
                        python_run = run_lookup.get(
                            (
                                "python",
                                algorithm,
                                repeat_index,
                                profile_id,
                                "baseline",
                            )
                        )
                        ifog_run = run_lookup.get(
                            (
                                "ifogsim2",
                                algorithm,
                                repeat_index,
                                profile_id,
                                "baseline",
                            )
                        )
                        if python_run is None or ifog_run is None:
                            continue
                        python_fingerprint = python_run.get(
                            "placement_plan_fingerprint"
                        )
                        ifog_fingerprint = ifog_run.get(
                            "placement_plan_fingerprint"
                        )
                        engine_comparisons.append(
                            {
                                "scale_profile_id": profile_id,
                                "scale_profile": scale_profile["name"],
                                "algorithm": algorithm,
                                "repeat_index": repeat_index,
                                "python_placement_plan_fingerprint": python_fingerprint,
                                "ifogsim2_placement_plan_fingerprint": ifog_fingerprint,
                                "same_placement_plan": (
                                    python_fingerprint == ifog_fingerprint
                                    if python_fingerprint and ifog_fingerprint
                                    else None
                                ),
                                "python_accepted_task_count": python_run.get(
                                    "accepted_task_count"
                                ),
                                "ifogsim2_accepted_task_count": ifog_run.get(
                                    "accepted_task_count"
                                ),
                                "timing_comparison": (
                                    "Not directly comparable: Python handler wall time and iFogSim2 simulated timing use different models."
                                ),
                            }
                        )
        return {
            "algorithm_engine_summaries": groups,
            "identical_placement_plans": identical_plans,
            "matched_engine_comparisons": engine_comparisons,
            "run_counts": {
                "configured": len(configuration["engines"])
                * len(scale_profiles)
                * len(algorithms)
                * configuration["repetitions"]
                * len(fault_scenarios),
                "recorded": len(runs),
                "successful": sum(run["status"] == "completed" for run in runs),
                "partial": sum(run["status"] == "partial" for run in runs),
                "failed": sum(run["status"] == "failed" for run in runs),
            },
            "limitations": [
                "The Python engine measures host-side handler and scheduler duration; iFogSim2 timing and energy are simulator outputs.",
                "Python and iFogSim2 admission models differ; acceptance rates are reported as observed, not normalized.",
                "Network usage is latency-weighted byte-seconds, not transferred bytes or bandwidth utilization.",
                "Execution cost may be INCOMPLETE because the adapter does not flush its final cost interval.",
                "Virtual resource utilization is not reported as iFogSim2-measured when the adapter does not expose it; placement counts are not utilization measurements.",
                "Adaptive orchestration is a deterministic meta-policy over existing scheduler plans; it is not a learned predictor.",
                "Prediction availability is UNAVAILABLE when historical resource time series are absent.",
                "Controlled fault comparisons are Python-only, apply availability transitions before unstarted task batches, and do not retry already-started work.",
            ],
        }

    def get(self, benchmark_id: str) -> dict[str, Any]:
        record = self.database.get_virtual_fog_benchmark(benchmark_id)
        if record is None:
            raise ProviderError(
                "virtual_fog_benchmark", "Benchmark suite not found.", 404
            )
        return record

    def get_results(self, benchmark_id: str) -> dict[str, Any]:
        record = self.database.get_virtual_fog_benchmark(
            benchmark_id,
            include_results=True,
            include_workload=True,
        )
        if record is None:
            raise ProviderError(
                "virtual_fog_benchmark", "Benchmark suite not found.", 404
            )
        return record

    def get_run(self, benchmark_id: str, run_id: str) -> dict[str, Any]:
        record = self.get_results(benchmark_id)
        run = next(
            (item for item in record["runs"] if item["run_id"] == run_id),
            None,
        )
        if run is None:
            raise ProviderError(
                "virtual_fog_benchmark", "Benchmark run not found.", 404
            )
        return run

    def list(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        return self.database.list_virtual_fog_benchmarks(
            limit=limit, offset=offset
        )
