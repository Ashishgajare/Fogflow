import math
from typing import Any


ADAPTIVE_OBJECTIVES = {"balanced", "latency", "resource_utilization"}
ADAPTIVE_POLICY_VERSION = "deterministic-plan-evaluation-v1"
ADAPTIVE_RUN_ID = "adaptive"
ADAPTIVE_RUN_LABEL = "Adaptive orchestration"


def workload_features(
    tasks: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    requirements: dict[str, float] | None = None,
) -> dict[str, Any]:
    requirements = requirements or {}
    task_estimates = [
        task.get("resource_estimate", {})
        for task in tasks
        if isinstance(task.get("resource_estimate"), dict)
    ]
    configs = [
        node.get("config", {})
        for node in nodes
        if isinstance(node.get("config"), dict)
    ]
    return {
        "task_count": len(tasks),
        "estimated_total_cpu_cores": _sum(task_estimates, "cpu_cores", requirements),
        "estimated_total_memory_mb": _sum(task_estimates, "memory_mb", requirements),
        "estimated_total_storage_mb": _sum(task_estimates, "storage_mb", requirements),
        "estimated_total_network_payload_mb": _sum(
            task_estimates, "network_payload_mb", requirements
        ),
        "deadline_constrained_task_count": (
            len(tasks) if "deadline_seconds" in requirements else 0
        ),
        "device_count": len(nodes),
        "available_device_count": sum(bool(config.get("online")) for config in configs),
        "edge_device_count": sum(
            config.get("node_type") == "edge" for config in configs
        ),
        "fog_device_count": sum(
            config.get("node_type") == "fog" for config in configs
        ),
        "cloud_device_count": sum(
            config.get("node_type") == "cloud" for config in configs
        ),
        "mean_cpu_capacity_cores": _mean(configs, "cpu_cores"),
        "mean_ram_capacity_mb": _mean(configs, "ram_mb"),
        "mean_initial_cpu_utilization_percent": _mean(
            configs, "cpu_utilization_percent"
        ),
        "mean_initial_ram_utilization_percent": _mean(
            configs, "ram_utilization_percent"
        ),
        "mean_network_latency_ms": _mean(configs, "network_latency_ms"),
        "mean_network_bandwidth_mbps": _mean(configs, "bandwidth_mbps"),
        "resource_estimates_calibrated": False,
        "priority_input_supported": False,
    }


def score_plan_results(
    plan_results: dict[str, dict[str, Any]],
    *,
    objective: str,
    features: dict[str, Any],
) -> dict[str, Any]:
    if objective not in ADAPTIVE_OBJECTIVES:
        raise ValueError(
            "adaptive_objective must be balanced, latency, or resource_utilization."
        )
    if not plan_results:
        raise ValueError("At least one existing scheduling policy is required.")

    alternatives = []
    for algorithm, plan in sorted(plan_results.items()):
        outcomes = plan.get("task_outcomes", [])
        accepted = [
            outcome
            for outcome in outcomes
            if outcome.get("accepted") is True
            and isinstance(outcome.get("assigned_node_id"), str)
        ]
        delays = [
            delay
            for outcome in accepted
            if (delay := _estimated_delay_ms(outcome, plan.get("_nodes", {})))
            is not None
        ]
        utilization = [
            pressure
            for outcome in accepted
            if (pressure := _resource_pressure(outcome)) is not None
        ]
        alternatives.append(
            {
                "algorithm": algorithm,
                "accepted_task_count": len(accepted),
                "rejected_task_count": len(outcomes) - len(accepted),
                "mean_estimated_delay_ms": _mean_values(delays),
                "mean_projected_resource_utilization_percent": _mean_values(
                    utilization
                ),
                "maximum_projected_resource_utilization_percent": (
                    max(utilization) if utilization else None
                ),
            }
        )

    return select_algorithm_from_metrics(
        alternatives,
        objective=objective,
        features=features,
    )


def select_algorithm_from_metrics(
    alternatives: list[dict[str, Any]],
    *,
    objective: str,
    features: dict[str, Any],
) -> dict[str, Any]:
    if objective not in ADAPTIVE_OBJECTIVES:
        raise ValueError(
            "adaptive_objective must be balanced, latency, or resource_utilization."
        )
    if not alternatives:
        raise ValueError("At least one existing scheduling policy is required.")
    alternatives = [dict(item) for item in alternatives]
    _add_objective_scores(alternatives, objective)
    selected = min(
        alternatives,
        key=lambda item: (
            -item["accepted_task_count"],
            item["objective_score"],
            item["algorithm"],
        ),
    )
    return {
        "policy_version": ADAPTIVE_POLICY_VERSION,
        "objective": objective,
        "selection_method": (
            "Run each selected existing policy on an independent plan-only copy; "
            "maximize accepted tasks, then minimize the configured objective score; "
            "break exact ties by algorithm ID."
        ),
        "selected_algorithm": selected["algorithm"],
        "selected_algorithm_score": selected["objective_score"],
        "selection_rationale": _rationale(selected, objective),
        "input_features": features,
        "alternatives": alternatives,
        "prediction": prediction_unavailable(),
        "execution_semantics": (
            "Policy selection compares modeled placement plans; it is not a "
            "prediction or guarantee of future performance."
        ),
    }


def prediction_unavailable() -> dict[str, str]:
    return {
        "status": "UNAVAILABLE",
        "reason": (
            "Historical CPU, memory, and device-load samples are not retained as "
            "time series; only the latest per-node resource snapshot is available."
        ),
        "provenance": "NO_HISTORICAL_RESOURCE_SERIES",
    }


def _sum(
    estimates: list[dict[str, Any]],
    field: str,
    overrides: dict[str, float],
) -> float:
    if field in overrides:
        return float(overrides[field]) * len(estimates)
    values = [_finite_number(item.get(field)) for item in estimates]
    return sum(value for value in values if value is not None)


def _mean(records: list[dict[str, Any]], field: str) -> float | None:
    return _mean_values(
        [value for record in records if (value := _finite_number(record.get(field))) is not None]
    )


def _mean_values(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _finite_number(value: Any) -> float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def _estimated_delay_ms(
    outcome: dict[str, Any], nodes_by_id: dict[str, dict[str, Any]]
) -> float | None:
    node = nodes_by_id.get(outcome["assigned_node_id"])
    if node is None:
        return None
    config = node.get("config", {})
    requirements = outcome.get("resource_requirements", {})
    latency = _finite_number(config.get("network_latency_ms"))
    bandwidth = _finite_number(config.get("bandwidth_mbps"))
    cpu_capacity = _finite_number(config.get("cpu_cores"))
    cpu_demand = _finite_number(requirements.get("cpu_cores"))
    payload = _finite_number(requirements.get("network_payload_mb"))
    if latency is None or bandwidth is None or bandwidth <= 0:
        return None
    transfer_ms = (payload or 0.0) * 8_000 / bandwidth
    processing_ms = (
        cpu_demand / cpu_capacity * 1_000
        if cpu_demand is not None and cpu_capacity is not None and cpu_capacity > 0
        else 0.0
    )
    return latency + transfer_ms + processing_ms


def _resource_pressure(outcome: dict[str, Any]) -> float | None:
    available = (
        outcome.get("resource_reservation", {})
        .get("available_after_reservation", {})
    )
    cpu_total = _finite_number(available.get("cpu_total_cores"))
    cpu_available = _finite_number(available.get("cpu_available_cores"))
    ram_total = _finite_number(available.get("ram_total_mb"))
    ram_available = _finite_number(available.get("ram_available_mb"))
    ratios = []
    if cpu_total and cpu_available is not None:
        ratios.append(100 * (cpu_total - cpu_available) / cpu_total)
    if ram_total and ram_available is not None:
        ratios.append(100 * (ram_total - ram_available) / ram_total)
    return max(ratios) if ratios else None


def _add_objective_scores(
    alternatives: list[dict[str, Any]], objective: str
) -> None:
    delay_values = [
        item["mean_estimated_delay_ms"]
        for item in alternatives
        if item["mean_estimated_delay_ms"] is not None
    ]
    utilization_values = [
        item["mean_projected_resource_utilization_percent"]
        for item in alternatives
        if item["mean_projected_resource_utilization_percent"] is not None
    ]
    max_delay = max(delay_values, default=0.0)
    max_utilization = max(utilization_values, default=0.0)

    for item in alternatives:
        delay = item["mean_estimated_delay_ms"]
        utilization = item["mean_projected_resource_utilization_percent"]
        normalized_delay = (
            delay / max_delay if delay is not None and max_delay > 0 else 0.0
        )
        normalized_utilization = (
            utilization / max_utilization
            if utilization is not None and max_utilization > 0
            else 0.0
        )
        if objective == "latency":
            score = normalized_delay
        elif objective == "resource_utilization":
            score = normalized_utilization
        else:
            score = (normalized_delay + normalized_utilization) / 2
        item["normalized_estimated_delay"] = normalized_delay
        item["normalized_resource_utilization"] = normalized_utilization
        item["objective_score"] = score


def _rationale(selected: dict[str, Any], objective: str) -> str:
    return (
        f"Selected {selected['algorithm']} because its plan accepted "
        f"{selected['accepted_task_count']} task(s) and had the lowest "
        f"{objective} objective score ({selected['objective_score']:.6f}) among "
        "the evaluated existing policies. Estimated delay and virtual resource "
        "utilization are model-derived planning values, not measurements."
    )
