import csv
import io
import statistics
import uuid
from datetime import datetime, timezone
from typing import Any

from simulation.engine import SimulationError
from simulation.scheduler import ALGORITHM_LABELS


TERMINAL_EXECUTION_STATES = {"COMPLETED", "FAILED", "TIMED_OUT", "CANCELLED"}
VERIFIED_NETWORK_PROVIDERS = {"windows_ping", "linux_ping"}


def create_real_observation_experiment(
    database: Any,
    *,
    name: str,
    task_ids: list[str],
) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        raise SimulationError("name must contain 1 to 120 characters.")
    if (
        not isinstance(task_ids, list)
        or not 1 <= len(task_ids) <= 500
        or any(
            not isinstance(task_id, str)
            or not task_id.strip()
            or len(task_id) > 160
            for task_id in task_ids
        )
    ):
        raise SimulationError("task_ids must contain between 1 and 500 task IDs.")
    normalized_ids = [task_id.strip() for task_id in task_ids]
    if len(set(normalized_ids)) != len(normalized_ids):
        raise SimulationError("task_ids must not contain duplicates.")

    samples = database.get_real_benchmark_execution_samples(normalized_ids)
    if len(samples) != len(normalized_ids):
        found = {sample["task_id"] for sample in samples}
        missing = [task_id for task_id in normalized_ids if task_id not in found]
        raise SimulationError(
            "Every selected task must have a persisted terminal Real-World "
            f"execution. Missing or non-terminal tasks: {', '.join(missing[:10])}.",
            409,
        )
    if any(sample["status"] not in TERMINAL_EXECUTION_STATES for sample in samples):
        raise SimulationError("Only terminal worker executions can be reported.", 409)

    results = _aggregate_real_samples(samples)
    created_at = datetime.now(timezone.utc).isoformat()
    experiment_id = str(uuid.uuid4())
    snapshot = [
        {
            "task_id": sample["task_id"],
            "task_type": sample["task"].get("task_type"),
            "resource_requirements": sample["requirements"],
            "resource_requirement_calibration": sample["task"]
            .get("resource_estimate", {})
            .get("calibration_status"),
            "decision_id": sample["decision_id"],
            "decision_created_at": sample["decision_created_at"],
            "selected_node_id": sample["selected_node_id"],
            "selected_worker_id": sample["selected_worker_id"],
            "algorithm": sample["algorithm"],
            "node_inputs": sample["input_metrics"],
            "execution": {
                "status": sample["status"],
                "started_at": sample["started_at"],
                "completed_at": sample["completed_at"],
                "duration_ms": sample["duration_ms"],
                "failure_reason": sample["failure_reason"],
                "resource_observations": sample["resource_observations"],
                "provenance": sample["provenance"],
            },
        }
        for sample in samples
    ]
    database.create_real_benchmark_experiment(
        experiment_id,
        name.strip(),
        normalized_ids,
        snapshot,
        results,
        created_at,
    )
    return database.get_real_benchmark_experiment(experiment_id) or {}


def _aggregate_real_samples(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for sample in samples:
        grouped.setdefault(sample["algorithm"], []).append(sample)

    results: list[dict[str, Any]] = []
    for algorithm, group in sorted(grouped.items()):
        durations = [
            float(sample["duration_ms"])
            for sample in group
            if sample["duration_ms"] is not None
        ]
        completed_count = sum(sample["status"] == "COMPLETED" for sample in group)
        failed_count = sum(
            sample["status"] in {"FAILED", "TIMED_OUT"} for sample in group
        )
        cpu_samples: list[float] = []
        memory_samples: list[float] = []
        network_latency: list[float] = []
        packet_loss: list[float] = []
        bandwidth: list[float] = []
        node_counts: dict[str, int] = {}
        for sample in group:
            node_id = sample["selected_node_id"]
            node_counts[node_id] = node_counts.get(node_id, 0) + 1
            for observation in sample["resource_observations"]:
                resources = observation.get("resources")
                if not isinstance(resources, dict):
                    continue
                cpu_percent = resources.get("cpu_percent")
                if isinstance(cpu_percent, (int, float)):
                    cpu_samples.append(float(cpu_percent))
                total = resources.get("memory_total_bytes")
                available = resources.get("memory_available_bytes")
                if (
                    isinstance(total, (int, float))
                    and total > 0
                    and isinstance(available, (int, float))
                    and 0 <= available <= total
                ):
                    memory_samples.append((total - available) / total * 100)

            selected_metrics = next(
                (
                    metrics
                    for metrics in sample["input_metrics"]
                    if metrics.get("node_id") == node_id
                ),
                None,
            )
            network = selected_metrics.get("network") if selected_metrics else None
            if not isinstance(network, dict):
                continue
            if (
                network.get("status") == "LIVE"
                and network.get("provenance") in VERIFIED_NETWORK_PROVIDERS
            ):
                for field, collection in (
                    ("latency_ms", network_latency),
                    ("packet_loss_percent", packet_loss),
                    ("bandwidth_mbps", bandwidth),
                ):
                    value = network.get(field)
                    if isinstance(value, (int, float)):
                        collection.append(float(value))

        results.append(
            {
                "algorithm": algorithm,
                "algorithm_label": ALGORITHM_LABELS.get(algorithm, algorithm),
                "execution_count": len(group),
                "completed_count": completed_count,
                "failed_count": failed_count,
                "timed_out_count": sum(
                    sample["status"] == "TIMED_OUT" for sample in group
                ),
                "cancelled_count": sum(
                    sample["status"] == "CANCELLED" for sample in group
                ),
                "success_rate_percent": completed_count / len(group) * 100,
                "average_execution_time_ms": (
                    statistics.fmean(durations) if durations else None
                ),
                "minimum_execution_time_ms": min(durations) if durations else None,
                "maximum_execution_time_ms": max(durations) if durations else None,
                "average_cpu_utilization_percent": (
                    statistics.fmean(cpu_samples) if cpu_samples else None
                ),
                "average_memory_utilization_percent": (
                    statistics.fmean(memory_samples) if memory_samples else None
                ),
                "scheduling_overhead_ms": None,
                "scheduling_overhead_status": "NOT_RECORDED",
                "average_network_latency_ms": (
                    statistics.fmean(network_latency) if network_latency else None
                ),
                "average_packet_loss_percent": (
                    statistics.fmean(packet_loss) if packet_loss else None
                ),
                "average_bandwidth_mbps": (
                    statistics.fmean(bandwidth) if bandwidth else None
                ),
                "network_sample_count": len(network_latency),
                "node_task_counts": node_counts,
                "provenance": "worker_execution_and_persisted_real_telemetry",
            }
        )
    return results


def real_benchmark_csv(experiment: dict[str, Any]) -> str:
    output = io.StringIO(newline="")
    columns = (
        "experiment_id",
        "experiment_name",
        "source_mode",
        "task_id",
        "task_type",
        "algorithm",
        "decision_id",
        "selected_node_id",
        "selected_worker_id",
        "execution_status",
        "duration_ms",
        "cpu_percent",
        "memory_utilization_percent",
        "network_latency_ms",
        "packet_loss_percent",
        "bandwidth_mbps",
        "resource_requirement_calibration",
        "provenance",
        "created_at",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for sample in experiment["input_snapshot"]:
        execution = sample["execution"]
        cpu_values: list[float] = []
        memory_values: list[float] = []
        for observation in execution["resource_observations"]:
            resources = observation.get("resources")
            if not isinstance(resources, dict):
                continue
            cpu = resources.get("cpu_percent")
            if isinstance(cpu, (int, float)):
                cpu_values.append(float(cpu))
            total = resources.get("memory_total_bytes")
            available = resources.get("memory_available_bytes")
            if (
                isinstance(total, (int, float))
                and total > 0
                and isinstance(available, (int, float))
                and 0 <= available <= total
            ):
                memory_values.append((total - available) / total * 100)
        selected_metrics = next(
            (
                metrics
                for metrics in sample["node_inputs"]
                if metrics.get("node_id") == sample["selected_node_id"]
            ),
            {},
        )
        network = selected_metrics.get("network", {})
        network_is_verified = (
            network.get("status") == "LIVE"
            and network.get("provenance") in VERIFIED_NETWORK_PROVIDERS
        )
        writer.writerow(
            {
                "experiment_id": experiment["experiment_id"],
                "experiment_name": experiment["name"],
                "source_mode": experiment["source_mode"],
                "task_id": sample["task_id"],
                "task_type": sample["task_type"],
                "algorithm": sample["algorithm"],
                "decision_id": sample["decision_id"],
                "selected_node_id": sample["selected_node_id"],
                "selected_worker_id": sample["selected_worker_id"],
                "execution_status": execution["status"],
                "duration_ms": execution["duration_ms"],
                "cpu_percent": (
                    statistics.fmean(cpu_values) if cpu_values else ""
                ),
                "memory_utilization_percent": (
                    statistics.fmean(memory_values) if memory_values else ""
                ),
                "network_latency_ms": (
                    network.get("latency_ms", "") if network_is_verified else ""
                ),
                "packet_loss_percent": (
                    network.get("packet_loss_percent", "")
                    if network_is_verified
                    else ""
                ),
                "bandwidth_mbps": (
                    network.get("bandwidth_mbps", "")
                    if network_is_verified
                    else ""
                ),
                "resource_requirement_calibration": sample[
                    "resource_requirement_calibration"
                ],
                "provenance": execution["provenance"].get(
                    "source", "persisted_real_worker_execution"
                ),
                "created_at": experiment["created_at"],
            }
        )
    return output.getvalue()
