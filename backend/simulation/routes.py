import csv
import io
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from flask import Blueprint, current_app, jsonify, make_response, request
from werkzeug.exceptions import BadRequest, UnsupportedMediaType

from mode_manager import ModeAccessError, ModeManager, OperatingMode
from real_world import ProviderError, RealWorldDataProvider
from simulation.benchmark import BenchmarkManager
from simulation.benchmark_reporting import (
    create_real_observation_experiment,
    real_benchmark_csv,
)
from simulation.engine import SimulationEngine, SimulationError, _number
from simulation.models import WORKLOAD_NAMES
from simulation.scheduler import ALGORITHMS, ALGORITHM_LABELS, SchedulingError
from simulation.virtual_fog_benchmark import VirtualFogBenchmarkManager
from simulation.virtual_fog_lab import VirtualFogLab


api = Blueprint("simulation_api", __name__)
VALID_TASK_STATUSES = {
    "pending",
    "queued",
    "running",
    "completed",
    "failed",
    "rejected",
}
TASK_FIELDS = {
    "source_sensor_id",
    "task_type",
    "cpu_demand",
    "data_size_mb",
    "priority",
    "deadline_seconds",
}
def _engine() -> SimulationEngine:
    try:
        return _mode_manager().require_demo_provider().engine
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc


def _benchmarks() -> BenchmarkManager:
    try:
        return _mode_manager().require_demo_provider().benchmarks
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc


def _mode_manager() -> ModeManager:
    return current_app.extensions["fogflow_mode_manager"]


def _real_provider() -> RealWorldDataProvider:
    try:
        return _mode_manager().require_real_provider()
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc


def _real_infrastructure():
    try:
        _mode_manager().require_real_provider()
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc
    return current_app.extensions["fogflow_infrastructure"]


def _real_network_monitor():
    try:
        _mode_manager().require_real_provider()
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc
    return current_app.extensions["fogflow_network_monitor"]


def _worker_service():
    try:
        _mode_manager().require_real_provider()
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc
    return current_app.extensions["fogflow_worker_service"]


def _virtual_fog_lab() -> VirtualFogLab:
    return current_app.extensions["fogflow_virtual_fog_lab"]


def _virtual_fog_benchmarks() -> VirtualFogBenchmarkManager:
    return current_app.extensions["fogflow_virtual_fog_benchmarks"]


def _json_object() -> dict[str, Any]:
    if not request.data:
        return {}
    try:
        body = request.get_json()
    except (BadRequest, UnsupportedMediaType) as exc:
        raise SimulationError("Request body must be valid JSON.") from exc
    if not isinstance(body, dict):
        raise SimulationError("Request body must be a JSON object.")
    return body


def _pagination_args() -> tuple[int, int]:
    try:
        limit = int(request.args.get("limit", "100"))
        offset = int(request.args.get("offset", "0"))
    except ValueError as exc:
        raise SimulationError("limit and offset must be integers.") from exc
    if not 1 <= limit <= 500:
        raise SimulationError("limit must be between 1 and 500.")
    if offset < 0:
        raise SimulationError("offset must be zero or greater.")
    return limit, offset


@api.get("/virtual-fog/nodes")
def get_virtual_fog_nodes():
    return jsonify(_virtual_fog_lab().list_nodes())


@api.delete("/virtual-fog/nodes")
def clear_virtual_fog_nodes():
    return jsonify(_virtual_fog_lab().clear_nodes())


@api.post("/virtual-fog/nodes/generate")
def generate_virtual_fog_nodes():
    body = _json_object()
    allowed = {
        "count",
        "hardware_profile",
        "utilization",
        "overrides",
        "availability_percent",
        "failure_probability",
        "recovery_probability",
        "randomize",
        "random_seed",
    }
    if "count" not in body or set(body) - allowed:
        raise SimulationError("Provide count and optional virtual hardware and failure settings.")
    return jsonify(
        _virtual_fog_lab().generate_nodes(
            body["count"],
            body.get("hardware_profile", "heterogeneous"),
            body.get("utilization", "variable"),
            overrides=body.get("overrides"),
            availability_percent=body.get("availability_percent", 100),
            failure_probability=body.get("failure_probability", 0),
            recovery_probability=body.get("recovery_probability", 0),
            randomize=body.get("randomize", False),
            random_seed=body.get("random_seed"),
        )
    ), 201


@api.post("/virtual-fog/nodes/regenerate")
def regenerate_virtual_fog_nodes():
    body = _json_object()
    if set(body) != {"node_ids", "random_seed"}:
        raise SimulationError("Provide node_ids and random_seed to regenerate virtual device configurations.")
    return jsonify(
        _virtual_fog_lab().regenerate_nodes(
            body["node_ids"], body["random_seed"]
        )
    )


@api.get("/virtual-fog/observations")
def get_virtual_fog_observations():
    limit, offset = _pagination_args()
    return jsonify(_virtual_fog_lab().list_observations(limit, offset))


@api.get("/virtual-fog/tasks")
def get_virtual_fog_tasks():
    limit, offset = _pagination_args()
    return jsonify(_virtual_fog_lab().list_tasks(limit, offset))


@api.delete("/virtual-fog/tasks")
def clear_virtual_fog_tasks():
    return jsonify(_virtual_fog_lab().clear_tasks())


@api.post("/virtual-fog/tasks/generate")
def generate_virtual_fog_tasks():
    body = _json_object()
    allowed = {
        "count",
        "operations",
        "measurement_ids",
        "random_seed",
        "observations_per_task",
    }
    if "count" not in body or "operations" not in body or set(body) - allowed:
        raise SimulationError("Provide count and operations, with optional measurement_ids.")
    return jsonify(
        _virtual_fog_lab().generate_tasks(
            count=body["count"],
            operations=body["operations"],
            measurement_ids=body.get("measurement_ids"),
            random_seed=body.get("random_seed"),
            observations_per_task=body.get("observations_per_task", 1),
        )
    ), 201


@api.get("/virtual-fog/algorithms")
def get_virtual_fog_algorithms():
    return jsonify(
        source_mode="virtual",
        provenance="SIMULATED",
        algorithms=[
            {"id": algorithm, "label": label}
            for algorithm, label in sorted(ALGORITHM_LABELS.items())
            if algorithm in ALGORITHMS
        ],
    )


@api.post("/virtual-fog/experiments")
def run_virtual_fog_experiment():
    body = _json_object()
    allowed = {
        "task_ids",
        "algorithms",
        "repetitions",
        "requirements",
        "failure_probability",
        "recovery_probability",
        "adaptive_weights",
        "selected_node_ids",
        "random_seed",
        "processing_repetitions",
        "concurrent_tasks",
        "engine",
        "scheduling_mode",
        "adaptive_objective",
        "fault_injections",
    }
    if "algorithms" not in body or set(body) - allowed:
        raise SimulationError("Provide algorithms and optional repetition, task, resource, and failure settings.")
    experiment = _virtual_fog_lab().run_experiment(
        task_ids=body.get("task_ids"),
        algorithms=body["algorithms"],
        repetitions=body.get("repetitions", 1),
        requirements=body.get("requirements"),
        failure_probability=body.get("failure_probability", 0),
        recovery_probability=body.get("recovery_probability", 0),
        adaptive_weights=body.get("adaptive_weights"),
        selected_node_ids=body.get("selected_node_ids"),
        random_seed=body.get("random_seed"),
        processing_repetitions=body.get("processing_repetitions", 1),
        concurrent_tasks=body.get("concurrent_tasks", 1),
        engine=body.get("engine", "python"),
        scheduling_mode=body.get("scheduling_mode", "manual"),
        adaptive_objective=body.get("adaptive_objective", "balanced"),
        fault_injections=body.get("fault_injections"),
    )
    return jsonify(source_mode="virtual", experiment=experiment), 201


@api.get("/virtual-fog/experiments")
def list_virtual_fog_experiments():
    limit, offset = _pagination_args()
    return jsonify(_virtual_fog_lab().list_experiments(limit, offset))


@api.get("/virtual-fog/experiments/<experiment_id>")
def get_virtual_fog_experiment(experiment_id: str):
    return jsonify(
        source_mode="virtual",
        experiment=_virtual_fog_lab().get_experiment(experiment_id),
    )


@api.get("/virtual-fog/experiments/<experiment_id>/results.csv")
def export_virtual_fog_experiment(experiment_id: str):
    output = _virtual_fog_lab().export_csv(experiment_id)
    response = make_response(output)
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{experiment_id}.csv"'
    )
    return response


@api.post("/virtual-fog/benchmarks")
def start_virtual_fog_benchmark():
    benchmark = _virtual_fog_benchmarks().start(_json_object())
    return jsonify(benchmark=benchmark), 202


@api.get("/virtual-fog/benchmarks")
def list_virtual_fog_benchmarks():
    limit, offset = _pagination_args()
    return jsonify(
        source_mode="virtual",
        provenance="SIMULATED",
        benchmarks=_virtual_fog_benchmarks().list(limit, offset),
        limit=limit,
        offset=offset,
    )


@api.get("/virtual-fog/benchmarks/<benchmark_id>")
def get_virtual_fog_benchmark(benchmark_id: str):
    return jsonify(
        source_mode="virtual",
        benchmark=_virtual_fog_benchmarks().get(benchmark_id),
    )


@api.get("/virtual-fog/benchmarks/<benchmark_id>/results")
def get_virtual_fog_benchmark_results(benchmark_id: str):
    return jsonify(
        source_mode="virtual",
        benchmark=_virtual_fog_benchmarks().get_results(benchmark_id),
    )


@api.get("/virtual-fog/benchmarks/<benchmark_id>/runs/<run_id>")
def get_virtual_fog_benchmark_run(benchmark_id: str, run_id: str):
    return jsonify(
        source_mode="virtual",
        run=_virtual_fog_benchmarks().get_run(benchmark_id, run_id),
    )


@api.get("/virtual-fog/benchmarks/<benchmark_id>/summary.csv")
def export_virtual_fog_benchmark_summary(benchmark_id: str):
    benchmark = _virtual_fog_benchmarks().get(benchmark_id)
    output = io.StringIO(newline="")
    columns = (
        "benchmark_id",
        "workload_mode",
        "scale_profile_id",
        "scale_profile",
        "configured_task_count",
        "device_count",
        "workload_fingerprint",
        "device_configuration_fingerprint",
        "engine",
        "algorithm",
        "scheduling_mode",
        "adaptive_objective",
        "fault_scenario",
        "configured_run_count",
        "successful_run_count",
        "failed_run_count",
        "valid_run_count",
        "task_count",
        "accepted_task_count",
        "rejected_task_count",
        "completed_task_count",
        "failed_task_count",
        "acceptance_rate_percent",
        "rejection_rate_percent",
        "completion_rate_percent",
        "placement_distribution",
        "admission_model",
        "placement_sources",
        "topology_sources",
        "workload_calibrations",
        "metric",
        "unit",
        "source",
        "sample_count",
        "mean",
        "median",
        "minimum",
        "maximum",
        "standard_deviation",
        "ci95_low",
        "ci95_high",
        "availability_status",
        "availability_reason",
        "provenance",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for group in benchmark["summary"].get("algorithm_engine_summaries", []):
        for metric, stats in group.get("statistics", {}).items():
            availability = group.get("metric_availability", {}).get(metric, {})
            interval = stats.get("confidence_interval_95")
            writer.writerow(
                {
                    "benchmark_id": benchmark_id,
                    "workload_mode": benchmark["configuration"].get(
                        "workload_mode", "OPENAQ"
                    ),
                    "scale_profile_id": group.get("scale_profile_id"),
                    "scale_profile": group.get("scale_profile"),
                    "configured_task_count": group.get(
                        "configured_task_count"
                    ),
                    "device_count": group.get("device_count"),
                    "workload_fingerprint": benchmark["configuration"].get(
                        "workload_fingerprint"
                    ),
                    "device_configuration_fingerprint": benchmark[
                        "configuration"
                    ].get("device_configuration_fingerprint"),
                    "engine": group["engine"],
                    "algorithm": group["algorithm"],
                    "scheduling_mode": group.get("scheduling_mode", "manual"),
                    "adaptive_objective": group.get("adaptive_objective"),
                    "fault_scenario": group.get("fault_scenario", "baseline"),
                    "configured_run_count": group["configured_run_count"],
                    "successful_run_count": group["successful_run_count"],
                    "failed_run_count": group["failed_run_count"],
                    "valid_run_count": group["valid_run_count"],
                    "task_count": group.get("task_count"),
                    "accepted_task_count": group.get("accepted_task_count"),
                    "rejected_task_count": group.get("rejected_task_count"),
                    "completed_task_count": group.get("completed_task_count"),
                    "failed_task_count": group.get("failed_task_count"),
                    "acceptance_rate_percent": group.get(
                        "acceptance_rate_percent"
                    ),
                    "rejection_rate_percent": group.get(
                        "rejection_rate_percent"
                    ),
                    "completion_rate_percent": group.get(
                        "completion_rate_percent"
                    ),
                    "placement_distribution": json.dumps(
                        group.get("placement_distribution", {}),
                        sort_keys=True,
                    ),
                    "admission_model": group.get("admission_model"),
                    "placement_sources": json.dumps(
                        group.get("placement_sources", []),
                        sort_keys=True,
                    ),
                    "topology_sources": json.dumps(
                        group.get("topology_sources", []),
                        sort_keys=True,
                    ),
                    "workload_calibrations": json.dumps(
                        group.get("workload_calibrations", []),
                        sort_keys=True,
                    ),
                    "metric": metric,
                    "unit": stats.get("unit"),
                    "source": availability.get("source"),
                    "sample_count": stats.get("sample_count"),
                    "mean": stats.get("mean"),
                    "median": stats.get("median"),
                    "minimum": stats.get("minimum"),
                    "maximum": stats.get("maximum"),
                    "standard_deviation": stats.get("standard_deviation"),
                    "ci95_low": interval[0] if interval else None,
                    "ci95_high": interval[1] if interval else None,
                    "availability_status": availability.get("status"),
                    "availability_reason": availability.get("reason"),
                    "provenance": "SIMULATED",
                }
            )
    response = make_response(output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{benchmark_id}-summary.csv"'
    )
    return response


@api.get("/virtual-fog/benchmarks/<benchmark_id>/runs.csv")
def export_virtual_fog_benchmark_runs(benchmark_id: str):
    benchmark = _virtual_fog_benchmarks().get_results(benchmark_id)
    output = io.StringIO(newline="")
    columns = (
        "benchmark_id",
        "run_id",
        "engine",
        "workload_mode",
        "scale_profile_id",
        "scale_profile",
        "device_count",
        "engine_version",
        "algorithm",
        "selected_algorithm",
        "scheduling_mode",
        "adaptive_objective",
        "fault_scenario",
        "fault_injections",
        "fault_history",
        "adaptive_selection",
        "repeat_index",
        "random_seed",
        "scheduler_seed",
        "status",
        "workload_fingerprint",
        "placement_plan_fingerprint",
        "placement_distribution",
        "devices_used_count",
        "scheduling_decision_count",
        "task_count",
        "accepted_task_count",
        "rejected_task_count",
        "completed_task_count",
        "failed_task_count",
        "average_scheduling_overhead_ms",
        "average_processing_duration_ms",
        "measured_wall_duration_ms",
        "host_java_process_duration_ms",
        "simulated_loop_delay_ms",
        "simulated_makespan_ms",
        "simulated_energy_joules",
        "energy_status",
        "network_usage_byte_seconds",
        "network_status",
        "simulated_execution_cost",
        "execution_cost_status",
        "metric_provenance",
        "execution_type",
        "placement_source",
        "topology_source",
        "workload_calibration",
        "admission_model",
        "topology",
        "placement_plan",
        "task_outcomes",
        "metric_availability",
        "error",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for run in benchmark["runs"]:
        metric_values = run.get("simulated_metrics", {})
        availability = run.get("metric_availability", {})
        writer.writerow(
            {
                "benchmark_id": benchmark_id,
                "run_id": run["run_id"],
                "engine": run["engine"],
                "workload_mode": benchmark["configuration"].get(
                    "workload_mode", "OPENAQ"
                ),
                "scale_profile_id": run.get("scale_profile_id"),
                "scale_profile": run.get("scale_profile"),
                "device_count": run.get("device_count"),
                "engine_version": json.dumps(
                    run.get("engine_version"),
                    sort_keys=True,
                ),
                "algorithm": run["algorithm"],
                "selected_algorithm": run.get("selected_algorithm"),
                "scheduling_mode": run.get("scheduling_mode", "manual"),
                "adaptive_objective": run.get("adaptive_objective"),
                "fault_scenario": run.get("fault_scenario", "baseline"),
                "fault_injections": json.dumps(
                    run.get("fault_injections", []),
                    sort_keys=True,
                ),
                "fault_history": json.dumps(
                    run.get("fault_history", []),
                    sort_keys=True,
                    allow_nan=False,
                ),
                "adaptive_selection": json.dumps(
                    run.get("adaptive_selection"),
                    sort_keys=True,
                    allow_nan=False,
                ),
                "repeat_index": run["repeat_index"],
                "random_seed": run.get("random_seed"),
                "scheduler_seed": run.get("scheduler_seed"),
                "status": run["status"],
                "workload_fingerprint": run.get("workload_fingerprint"),
                "placement_plan_fingerprint": run.get(
                    "placement_plan_fingerprint"
                ),
                "placement_distribution": json.dumps(
                    run.get("placement_distribution", {}),
                    sort_keys=True,
                ),
                "devices_used_count": run.get("devices_used_count"),
                "scheduling_decision_count": run.get(
                    "scheduling_decision_count"
                ),
                "task_count": run.get("task_count"),
                "accepted_task_count": run.get("accepted_task_count"),
                "rejected_task_count": run.get("rejected_task_count"),
                "completed_task_count": run.get("completed_task_count"),
                "failed_task_count": run.get("failed_task_count"),
                "average_scheduling_overhead_ms": run.get(
                    "average_scheduling_overhead_ms"
                ),
                "average_processing_duration_ms": run.get(
                    "average_processing_duration_ms"
                ),
                "measured_wall_duration_ms": run.get(
                    "measured_wall_duration_ms"
                ),
                "host_java_process_duration_ms": run.get(
                    "host_java_process_duration_ms"
                ),
                "simulated_loop_delay_ms": metric_values.get(
                    "average_loop_delay_ms"
                ),
                "simulated_makespan_ms": metric_values.get(
                    "simulated_makespan_ms"
                ),
                "simulated_energy_joules": metric_values.get(
                    "simulated_energy_joules"
                ),
                "energy_status": availability.get(
                    "simulated_energy_joules", {}
                ).get("status"),
                "network_usage_byte_seconds": metric_values.get(
                    "network_usage_byte_seconds"
                ),
                "network_status": availability.get(
                    "network_usage_byte_seconds", {}
                ).get("status"),
                "simulated_execution_cost": metric_values.get(
                    "simulated_execution_cost"
                ),
                "execution_cost_status": availability.get(
                    "simulated_execution_cost", {}
                ).get("status"),
                "metric_provenance": (
                    "PYTHON_HANDLER_HOST_WALL_TIME"
                    if run["engine"] == "python"
                    else "IFOGSIM2_SIMULATION_AND_HOST_JAVA_PROCESS"
                ),
                "execution_type": (
                    run.get("provenance_details") or {}
                ).get("execution_type", "SIMULATED"),
                "placement_source": run.get("placement_source"),
                "topology_source": (
                    run.get("provenance_details") or {}
                ).get("topology_source"),
                "workload_calibration": run.get("workload_calibration"),
                "admission_model": run.get("admission_model"),
                "topology": json.dumps(
                    run.get("topology"),
                    sort_keys=True,
                ),
                "placement_plan": json.dumps(
                    run.get("placement_plan", []),
                    sort_keys=True,
                ),
                "task_outcomes": json.dumps(
                    run.get("task_outcomes", []),
                    sort_keys=True,
                    allow_nan=False,
                ),
                "metric_availability": json.dumps(
                    run.get("metric_availability", {}),
                    sort_keys=True,
                    allow_nan=False,
                ),
                "error": run.get("error")
                or "; ".join(
                    item.get("message", "")
                    for item in run.get("engine_errors", [])
                ),
            }
        )
    response = make_response(output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{benchmark_id}-runs.csv"'
    )
    return response


def _validate_task_specification(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SimulationError("Every task must be a JSON object.")
    unknown = set(value) - TASK_FIELDS
    if unknown:
        raise SimulationError(f"Unknown task fields: {', '.join(sorted(unknown))}.")
    for field in ("source_sensor_id", "task_type"):
        content = value.get(field)
        if not isinstance(content, str) or not content.strip():
            raise SimulationError(f"{field} must be a non-empty string.")

    cpu_demand = _number(
        value.get("cpu_demand"), "cpu_demand", minimum=0, strict=True
    )
    data_size_mb = _number(value.get("data_size_mb"), "data_size_mb", minimum=0)
    priority = value.get("priority", 1)
    if isinstance(priority, bool) or not isinstance(priority, int) or not 1 <= priority <= 10:
        raise SimulationError("priority must be an integer between 1 and 10.")

    deadline = value.get("deadline_seconds")
    if deadline is not None:
        deadline = _number(deadline, "deadline_seconds", minimum=0, strict=True)

    return {
        "source_sensor_id": value["source_sensor_id"].strip(),
        "task_type": value["task_type"].strip(),
        "cpu_demand": cpu_demand,
        "data_size_mb": data_size_mb,
        "priority": priority,
        "deadline_seconds": deadline,
    }


def _error_response(error: SimulationError):
    return jsonify(error={"message": str(error)}), error.status_code


@api.errorhandler(SimulationError)
def handle_simulation_error(error: SimulationError):
    return _error_response(error)


@api.get("/mode")
def get_mode():
    mode = _mode_manager().get_mode()
    return jsonify(mode=mode.value, status="active")


@api.put("/mode")
def set_mode():
    body = _json_object()
    if set(body) != {"mode"}:
        raise SimulationError("Only mode is accepted.")
    if not isinstance(body["mode"], str):
        raise SimulationError("mode must be either demo or real.")
    try:
        mode = OperatingMode(body["mode"])
    except ValueError as exc:
        raise SimulationError("mode must be either demo or real.") from exc
    _mode_manager().set_mode(mode)
    return jsonify(mode=mode.value, status="active")


@api.get("/mode/status")
def get_mode_status():
    return jsonify(**_mode_manager().status())


@api.errorhandler(ProviderError)
def handle_provider_error(error: ProviderError):
    current_app.logger.warning("%s provider request failed: %s", error.source, error)
    return jsonify(error={"source": error.source, "message": str(error)}), error.status_code


@api.get("/real/sensors/measurements")
def get_real_sensor_measurements():
    _require_real_mode()
    limit_value = request.args.get("limit", "100")
    offset_value = request.args.get("offset", "0")
    source = request.args.get("source")
    parameter = request.args.get("parameter")
    try:
        limit = int(limit_value)
        offset = int(offset_value)
    except ValueError as exc:
        raise SimulationError("limit and offset must be integers.") from exc
    if not 1 <= limit <= 500:
        raise SimulationError("limit must be between 1 and 500.")
    if offset < 0:
        raise SimulationError("offset must be zero or greater.")
    if source is not None and source not in {"openaq", "mqtt"}:
        raise SimulationError("source must be openaq or mqtt.")
    if parameter is not None and not parameter.strip():
        raise SimulationError("parameter must not be empty.")
    return jsonify(
        _real_provider().list_measurements(
            limit=limit,
            offset=offset,
            source=source,
            parameter=parameter.strip() if parameter else None,
        )
    )


@api.post("/real/sensors/refresh")
def refresh_real_sensor_measurements():
    provider = _real_provider()
    if _json_object():
        raise SimulationError("Sensor refresh does not accept request fields.")
    result = provider.refresh_openaq()
    measurements = provider.list_measurements(limit=100, offset=0, source="openaq")
    return jsonify(
        refresh=result,
        stations=result["stations"],
        station_count=result["station_count"],
        **measurements,
    )


@api.post("/real/tasks/generate")
def generate_real_task():
    _require_real_mode()
    body = _json_object()
    if set(body) != {"measurement_id", "operation"}:
        raise SimulationError("Only measurement_id and operation are accepted.")
    measurement_id = body["measurement_id"]
    operation = body["operation"]
    if (
        isinstance(measurement_id, bool)
        or not isinstance(measurement_id, int)
        or measurement_id < 1
    ):
        raise SimulationError("measurement_id must be a positive integer.")
    if not isinstance(operation, str):
        raise SimulationError("operation must be a supported task type.")
    task = _real_provider().create_task(measurement_id, operation)
    return jsonify(task=task), 201


@api.post("/real/tasks/<task_id>/schedule")
def schedule_real_task(task_id: str):
    _require_real_mode()
    body = _json_object()
    allowed = {
        "algorithm",
        "required_disk_mb",
        "data_size_mb",
        "deadline_seconds",
        "weights",
        "adaptive_objective",
    }
    if "algorithm" not in body or set(body) - allowed:
        raise SimulationError(
            "Provide algorithm and optional required_disk_mb, data_size_mb, "
            "deadline_seconds, weights, and adaptive_objective."
        )
    if not isinstance(body["algorithm"], str):
        raise SimulationError("algorithm must be a supported scheduler ID.")
    if "weights" in body and not isinstance(body["weights"], dict):
        raise SimulationError("weights must be a JSON object.")
    provider = _real_provider()
    database = current_app.extensions["fogflow_database"]
    if database.get_real_execution(task_id) is not None:
        raise SimulationError(
            "This task already has an execution record and cannot be scheduled again.",
            409,
        )
    decision = provider.scheduler.schedule(
        task_id,
        body["algorithm"],
        required_disk_mb=body.get("required_disk_mb", 0),
        data_size_mb=body.get("data_size_mb", 0),
        deadline_seconds=body.get("deadline_seconds"),
        weights=body.get("weights"),
        adaptive_objective=body.get("adaptive_objective", "balanced"),
    )
    execution = None
    if decision["status"] == "scheduled":
        selected = next(
            item
            for item in decision["input_metrics"]
            if item["node_id"] == decision["selected_node_id"]
        )
        try:
            execution = database.create_real_execution(
                {
                    "task_id": task_id,
                    "decision_id": decision["decision_id"],
                    "selected_node_id": decision["selected_node_id"],
                    "selected_worker_id": selected["worker_id"],
                    "retry_limit": current_app.config[
                        "FOGFLOW_WORKER_RETRY_LIMIT"
                    ],
                    "timeout_seconds": current_app.config[
                        "FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS"
                    ],
                    "created_at": decision["created_at"],
                    "provenance": {
                        "source_mode": "real",
                        "metrics_provenance": selected["metrics_provenance"],
                        "decision_id": decision["decision_id"],
                        "algorithm": decision["algorithm"],
                        "requirements": decision["requirements"],
                    },
                }
            )
        except (sqlite3.IntegrityError, ValueError) as exc:
            if database.get_real_execution(task_id) is not None:
                raise SimulationError(
                    "This task already has an execution record and cannot be scheduled again.",
                    409,
                ) from exc
            raise
    return jsonify(decision=decision, execution=execution)


@api.get("/real/tasks")
def get_real_tasks():
    _require_real_mode()
    limit, offset = _pagination_args()
    database = current_app.extensions["fogflow_database"]
    return jsonify(
        source_mode="real",
        tasks=database.list_real_tasks(limit=limit, offset=offset),
        limit=limit,
        offset=offset,
    )


@api.post("/real/workers/register")
def register_real_worker():
    body = _json_object()
    result = _worker_service().register(
        request.headers.get("X-FogFlow-Registration-Token", ""),
        body,
    )
    return jsonify(**result, source_mode="real"), 201


@api.get("/real/workers")
def get_real_workers():
    _require_real_mode()
    return jsonify(_worker_service().list_workers())


@api.post("/real/workers/<worker_id>/heartbeat")
def heartbeat_real_worker(worker_id: str):
    body = _json_object()
    if set(body) != {"resources"}:
        raise SimulationError("Heartbeat accepts only a resources object.")
    worker = _worker_service().heartbeat(
        worker_id,
        _bearer_token(),
        body["resources"],
    )
    return jsonify(worker=worker, source_mode="real")


@api.get("/real/workers/<worker_id>/tasks/next")
def poll_real_worker_task(worker_id: str):
    claimed = _worker_service().claim_task(worker_id, _bearer_token())
    return jsonify(
        task=claimed["task"] if claimed else None,
        execution=claimed["execution"] if claimed else None,
        worker_id=worker_id if claimed else None,
        source_mode="real",
    )


@api.post("/real/workers/<worker_id>/tasks/<task_id>/start")
def start_real_worker_task(worker_id: str, task_id: str):
    body = _json_object()
    if set(body) != {"resources"}:
        raise SimulationError("Task start accepts only a resources object.")
    execution = _worker_service().mark_running(
        worker_id,
        _bearer_token(),
        task_id,
        body["resources"],
    )
    return jsonify(execution=execution, source_mode="real")


@api.post("/real/workers/<worker_id>/tasks/<task_id>/result")
def report_real_worker_result(worker_id: str, task_id: str):
    execution = _worker_service().report_result(
        worker_id,
        _bearer_token(),
        task_id,
        _json_object(),
    )
    return jsonify(execution=execution, source_mode="real")


@api.get("/real/executions")
def get_real_executions():
    _require_real_mode()
    limit, offset = _pagination_args()
    worker_service = _worker_service()
    worker_service.reap_expired_executions()
    database = current_app.extensions["fogflow_database"]
    return jsonify(
        source_mode="real",
        executions=database.list_real_executions(limit=limit, offset=offset),
        workers=worker_service.list_workers()["workers"],
        limit=limit,
        offset=offset,
    )


@api.post("/real/executions/<task_id>/cancel")
def cancel_real_execution(task_id: str):
    _require_real_mode()
    if not current_app.extensions["fogflow_database"].cancel_real_execution(
        task_id, datetime.now(timezone.utc).isoformat()
    ):
        raise ProviderError(
            "worker_execution",
            "Execution was not found or is no longer cancellable.",
            409,
        )
    return jsonify(
        execution=current_app.extensions["fogflow_database"].get_real_execution(
            task_id
        ),
        source_mode="real",
    )


def _bearer_token() -> str | None:
    authorization = request.headers.get("Authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _require_real_mode() -> None:
    try:
        _mode_manager().require_real_provider()
    except ModeAccessError as exc:
        raise SimulationError(str(exc), 409) from exc


@api.get("/real/scheduling/decisions")
def get_real_scheduling_decisions():
    _require_real_mode()
    limit, offset = _pagination_args()
    task_id = request.args.get("task_id")
    if task_id is not None and not task_id.strip():
        raise SimulationError("task_id must not be empty.")
    database = current_app.extensions["fogflow_database"]
    return jsonify(
        source_mode="real",
        decisions=database.list_real_scheduling_decisions(
            limit=limit, offset=offset,
            task_id=task_id.strip() if task_id else None,
        ),
        limit=limit,
        offset=offset,
    )


@api.get("/real/nodes")
def get_real_nodes():
    _require_real_mode()
    return jsonify(_real_infrastructure().list_nodes())


@api.post("/real/nodes/local")
def register_local_real_node():
    _require_real_mode()
    if _json_object():
        raise SimulationError("Local node registration does not accept request fields.")
    node = _real_infrastructure().register_local_windows_node()
    network_monitor = _real_network_monitor()
    if network_monitor.source_node_id is None:
        network_monitor.source_node_id = node["node_id"]
    return jsonify(node=node, probe_source_node_id=network_monitor.source_node_id), 201


@api.post("/real/nodes/local/monitor")
def refresh_local_real_node():
    if _json_object():
        raise SimulationError("Local monitoring does not accept request fields.")
    infrastructure = _real_infrastructure()
    result = infrastructure.refresh_local_windows_node()
    network_monitor = _real_network_monitor()
    if network_monitor.source_node_id is None:
        network_monitor.source_node_id = result["node"]["node_id"]
    return jsonify(
        node=result["node"],
        refreshed_at=result["refreshed_at"],
        warnings=result["warnings"],
        probe_source_node_id=network_monitor.source_node_id,
    )


@api.post("/real/nodes")
def register_real_node():
    _require_real_mode()
    body = _json_object()
    required = {
        "node_id",
        "name",
        "node_type",
        "node_exporter_instance",
    }
    allowed = required | {"cadvisor_instance", "exporter_type"}
    if not required.issubset(body) or set(body) - allowed:
        raise SimulationError(
            "Provide node_id, name, node_type, node_exporter_instance, "
            "and optional exporter_type (defaults to node_exporter) and "
            "cadvisor_instance."
        )
    return jsonify(node=_real_infrastructure().register_node(body)), 201


@api.delete("/real/nodes/<node_id>")
def remove_real_node(node_id: str):
    _require_real_mode()
    database = current_app.extensions["fogflow_database"]
    if any(worker["node_id"] == node_id for worker in database.list_real_workers()):
        raise ProviderError(
            "node_registry",
            "Cannot remove a node while a worker record exists; preserving execution history is required and worker decommissioning is not yet supported.",
            409,
        )
    if not _real_infrastructure().remove_node(node_id):
        raise ProviderError("node_registry", "Registered node not found.", 404)
    return jsonify(node_id=node_id, removed=True, source_mode="real")


@api.post("/real/nodes/refresh")
def refresh_real_node_metrics():
    _require_real_mode()
    if _json_object():
        raise SimulationError("Node metrics refresh does not accept request fields.")
    return jsonify(_real_infrastructure().refresh_metrics())


@api.get("/real/network/links")
def get_real_network_links():
    _require_real_mode()
    return jsonify(_real_network_monitor().list_links())


@api.post("/real/network/links/test")
def test_real_network_link():
    _require_real_mode()
    body = _json_object()
    allowed = {"source_node_id", "destination_node_id", "count", "timeout_ms"}
    required = {"source_node_id", "destination_node_id"}
    if not required.issubset(body) or set(body) - allowed:
        raise SimulationError(
            "Provide source_node_id and destination_node_id, with optional count and timeout_ms."
        )
    for field in ("source_node_id", "destination_node_id"):
        if not isinstance(body[field], str) or not body[field].strip():
            raise SimulationError(f"{field} must be a non-empty string.")
    count = body.get("count", 4)
    timeout_ms = body.get("timeout_ms", 1000)
    if isinstance(count, bool) or not isinstance(count, int):
        raise SimulationError("count must be an integer.")
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int):
        raise SimulationError("timeout_ms must be an integer.")
    result = _real_network_monitor().test_connectivity(
        body["source_node_id"],
        body["destination_node_id"],
        count=count,
        timeout_ms=timeout_ms,
    )
    return jsonify(**result)


@api.post("/real/network/bandwidth-test")
def test_real_network_bandwidth():
    _require_real_mode()
    body = _json_object()
    allowed = {"source_node_id", "destination_node_id", "duration_seconds"}
    required = {"source_node_id", "destination_node_id"}
    if not required.issubset(body) or set(body) - allowed:
        raise SimulationError(
            "Provide source_node_id and destination_node_id, with optional duration_seconds."
        )
    for field in ("source_node_id", "destination_node_id"):
        if not isinstance(body[field], str) or not body[field].strip():
            raise SimulationError(f"{field} must be a non-empty string.")
    duration_seconds = body.get("duration_seconds", 5)
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
        raise SimulationError("duration_seconds must be an integer.")
    result = _real_network_monitor().run_bandwidth_test(
        body["source_node_id"],
        body["destination_node_id"],
        duration_seconds=duration_seconds,
    )
    return jsonify(**result)


@api.get("/real/network/interfaces")
def get_real_network_interfaces():
    return jsonify(_real_network_monitor().list_interface_traffic())


@api.post("/real/network/interfaces/refresh")
def refresh_real_network_interfaces():
    if _json_object():
        raise SimulationError("Network interface refresh does not accept request fields.")
    return jsonify(_real_network_monitor().refresh_interface_traffic())


@api.get("/nodes")
def get_nodes():
    return jsonify(nodes=_engine().nodes_snapshot())


@api.post("/nodes/configure")
def configure_nodes():
    body = _json_object()
    if set(body) != {"fog_node_count"}:
        raise SimulationError("Only fog_node_count is accepted.")
    fog_node_count = body["fog_node_count"]
    if isinstance(fog_node_count, bool) or not isinstance(fog_node_count, int):
        raise SimulationError("fog_node_count must be an integer.")
    nodes = _engine().configure_fog_node_count(fog_node_count)
    _benchmarks().set_node_configs(_engine().node_configs_snapshot())
    return jsonify(nodes=nodes)


@api.get("/tasks")
def get_tasks():
    limit_value = request.args.get("limit", "50")
    offset_value = request.args.get("offset", "0")
    status = request.args.get("status")
    try:
        limit = int(limit_value)
        offset = int(offset_value)
    except ValueError as exc:
        raise SimulationError("limit and offset must be integers.") from exc
    if not 1 <= limit <= 500:
        raise SimulationError("limit must be between 1 and 500.")
    if offset < 0:
        raise SimulationError("offset must be zero or greater.")
    if status is not None and status not in VALID_TASK_STATUSES:
        raise SimulationError(
            f"status must be one of: {', '.join(sorted(VALID_TASK_STATUSES))}."
        )
    return jsonify(_engine().tasks_snapshot(limit, offset, status))


@api.get("/metrics")
def get_metrics():
    return jsonify(_engine().metrics_snapshot())


@api.post("/benchmarks")
def start_benchmark():
    body = _json_object()
    if set(body) - {
        "duration_seconds",
        "workload",
        "manual_tasks_per_minute",
        "algorithms",
        "repeats",
        "task_requirements",
    }:
        raise SimulationError(
            "Unsupported benchmark configuration field."
        )
    duration = body.get("duration_seconds", 60)
    workload = body.get("workload", "normal")
    manual_tasks_per_minute = body.get("manual_tasks_per_minute")
    if isinstance(duration, bool) or not isinstance(duration, int):
        raise SimulationError("duration_seconds must be an integer.")
    if not isinstance(workload, str) or workload not in WORKLOAD_NAMES:
        raise SimulationError("workload must be light, normal, heavy, extreme, or manual.")
    benchmark = _benchmarks().start(
        duration,
        workload,
        manual_tasks_per_minute,
        algorithms=body.get("algorithms"),
        repeats=body.get("repeats", 1),
        task_requirements=body.get("task_requirements"),
    )
    return jsonify(benchmark=benchmark), 202


@api.get("/benchmarks")
def list_benchmarks():
    return jsonify(benchmarks=_benchmarks().list())


@api.get("/benchmarks/<benchmark_id>")
def get_benchmark(benchmark_id: str):
    return jsonify(benchmark=_benchmarks().get(benchmark_id))


@api.get("/benchmarks/<benchmark_id>/results")
def get_benchmark_results(benchmark_id: str):
    return jsonify(_benchmarks().results(benchmark_id))


@api.get("/benchmarks/<benchmark_id>/results.csv")
def export_benchmark_results(benchmark_id: str):
    results = _benchmarks().results(benchmark_id)
    output = io.StringIO(newline="")
    columns = (
        "source_mode",
        "benchmark_id",
        "algorithm",
        "run_index",
        "duration_seconds",
        "task_count",
        "completed_count",
        "failed_count",
        "success_rate_percent",
        "average_response_time_ms",
        "minimum_response_time_ms",
        "maximum_response_time_ms",
        "throughput_tasks_per_second",
        "average_node_utilization_percent",
        "scheduling_overhead_ms",
        "average_network_latency_ms",
        "packet_loss_percent",
        "bandwidth_mbps",
        "node_task_counts",
        "provenance",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for result in results["results"]:
        counts: dict[str, int] = {}
        for task in result.get("task_outcomes", []):
            node_id = task.get("assigned_node_id")
            if node_id:
                counts[node_id] = counts.get(node_id, 0) + 1
        writer.writerow(
            {
                "source_mode": "demo",
                "benchmark_id": benchmark_id,
                "algorithm": result["algorithm"],
                "run_index": result.get("run_index", 1),
                "duration_seconds": result["duration_seconds"],
                "task_count": result["task_count"],
                "completed_count": result["completed_count"],
                "failed_count": result["failed_count"],
                "success_rate_percent": result.get("success_rate_percent"),
                "average_response_time_ms": result["average_response_time_ms"],
                "minimum_response_time_ms": result.get("minimum_response_time_ms"),
                "maximum_response_time_ms": result.get("maximum_response_time_ms"),
                "throughput_tasks_per_second": result[
                    "throughput_tasks_per_second"
                ],
                "average_node_utilization_percent": result[
                    "average_node_utilization_percent"
                ],
                "scheduling_overhead_ms": result.get("scheduling_overhead_ms"),
                "average_network_latency_ms": result.get(
                    "average_network_latency_ms"
                ),
                "packet_loss_percent": "",
                "bandwidth_mbps": "",
                "node_task_counts": counts,
                "provenance": "SIMULATED",
            }
        )
    response = make_response(output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="fogflow-demo-benchmark-{benchmark_id}.csv"'
    )
    return response


@api.get("/real/benchmarks")
def list_real_benchmark_experiments():
    _require_real_mode()
    database = current_app.extensions["fogflow_database"]
    return jsonify(
        source_mode="real",
        experiments=database.list_real_benchmark_experiments(),
        benchmark_kind="observed_worker_execution_report",
    )


@api.post("/real/benchmarks")
def create_real_benchmark():
    _require_real_mode()
    body = _json_object()
    if set(body) != {"name", "task_ids"}:
        raise SimulationError("Only name and task_ids are accepted.")
    experiment = create_real_observation_experiment(
        current_app.extensions["fogflow_database"],
        name=body["name"],
        task_ids=body["task_ids"],
    )
    return jsonify(source_mode="real", experiment=experiment), 201


@api.get("/real/benchmarks/<experiment_id>")
def get_real_benchmark(experiment_id: str):
    _require_real_mode()
    experiment = current_app.extensions["fogflow_database"].get_real_benchmark_experiment(
        experiment_id
    )
    if experiment is None:
        raise SimulationError("Real-World benchmark experiment not found.", 404)
    return jsonify(source_mode="real", experiment=experiment)


@api.get("/real/benchmarks/<experiment_id>/results.csv")
def export_real_benchmark_results(experiment_id: str):
    _require_real_mode()
    experiment = current_app.extensions["fogflow_database"].get_real_benchmark_experiment(
        experiment_id
    )
    if experiment is None:
        raise SimulationError("Real-World benchmark experiment not found.", 404)
    response = make_response(real_benchmark_csv(experiment))
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="fogflow-real-benchmark-{experiment_id}.csv"'
    )
    return response


@api.post("/benchmarks/<benchmark_id>/cancel")
def cancel_benchmark(benchmark_id: str):
    if _json_object():
        raise SimulationError("Cancel does not accept request fields.")
    return jsonify(benchmark=_benchmarks().cancel(benchmark_id))


@api.post("/tasks/generate")
def generate_tasks():
    body = _json_object()
    if set(body) - {"count", "tasks"}:
        raise SimulationError("Only count and tasks are accepted.")
    if "tasks" in body:
        if "count" in body:
            raise SimulationError("Provide either count or tasks, not both.")
        task_values = body["tasks"]
        if not isinstance(task_values, list) or not 1 <= len(task_values) <= 1000:
            raise SimulationError("tasks must be a list containing 1 to 1000 tasks.")
        specifications = [_validate_task_specification(task) for task in task_values]
    else:
        count = body.get("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
            raise SimulationError("count must be an integer between 1 and 1000.")
        specifications = [
            _validate_task_specification(template)
            for template in _engine().template_specs(count)
        ]

    created = _engine().generate_tasks(specifications)
    return jsonify(run_id=_engine().run_id, generated=len(created), tasks=created), 201


@api.post("/simulation/start")
def start_simulation():
    body = _json_object()
    if set(body) - {
        "workload",
        "algorithm",
        "weights",
        "manual_tasks_per_minute",
    }:
        raise SimulationError(
            "Only workload, algorithm, weights, and manual_tasks_per_minute are accepted."
        )
    workload = body.get("workload", "normal")
    algorithm = body.get("algorithm", "adaptive_fog_cloud")
    weights = body.get("weights")
    manual_tasks_per_minute = body.get("manual_tasks_per_minute")
    if not isinstance(workload, str) or workload not in WORKLOAD_NAMES:
        raise SimulationError("workload must be light, normal, heavy, extreme, or manual.")
    if not isinstance(algorithm, str) or algorithm not in ALGORITHMS:
        raise SimulationError(
            "algorithm must be one of the supported Group 1 or Group 2 scheduler IDs."
        )
    if weights is not None and not isinstance(weights, dict):
        raise SimulationError("weights must be a JSON object.")
    try:
        result = _engine().start(
            workload, algorithm, weights, manual_tasks_per_minute
        )
    except SchedulingError as exc:
        raise SimulationError(str(exc)) from exc
    return jsonify(simulation=result)


@api.post("/simulation/pause")
def pause_simulation():
    if _json_object():
        raise SimulationError("Pause does not accept request fields.")
    return jsonify(simulation=_engine().pause())


@api.post("/simulation/resume")
def resume_simulation():
    if _json_object():
        raise SimulationError("Resume does not accept request fields.")
    return jsonify(simulation=_engine().resume())


@api.post("/simulation/reset")
def reset_simulation():
    if _json_object():
        raise SimulationError("Reset does not accept request fields.")
    return jsonify(simulation=_engine().reset())
