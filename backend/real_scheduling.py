import hashlib
import math
import sys
from datetime import datetime, timezone
from typing import Any

from real_world import ProviderError
from simulation.adaptive_orchestration import (
    ADAPTIVE_OBJECTIVES,
    prediction_unavailable,
    select_algorithm_from_metrics,
)
from simulation.models import AllocationCandidate, Node, Task
from simulation.scheduler import (
    ALGORITHMS,
    SchedulerState,
    SchedulingError,
    choose_candidate,
    eligible_candidates,
    validate_weights,
)


class RealWorldScheduler:
    def __init__(
        self,
        database: Any,
        infrastructure: Any,
        network_monitor: Any,
        *,
        platform_name: str | None = None,
        cpu_sample_interval: float = 0.1,
        worker_heartbeat_timeout_seconds: int = 45,
    ):
        self.database = database
        self.infrastructure = infrastructure
        self.network_monitor = network_monitor
        self.platform_name = platform_name or sys.platform
        self.cpu_sample_interval = cpu_sample_interval
        self.worker_heartbeat_timeout_seconds = worker_heartbeat_timeout_seconds
        self.round_robin_offset = 0
        self.algorithm_state = SchedulerState(0)

    def schedule(
        self,
        task_id: str,
        algorithm: str,
        *,
        required_disk_mb: float = 0,
        data_size_mb: float = 0,
        deadline_seconds: float | None = None,
        weights: dict[str, float] | None = None,
        adaptive_objective: str = "balanced",
    ) -> dict[str, Any]:
        adaptive_requested = algorithm == "adaptive"
        if algorithm not in ALGORITHMS and not adaptive_requested:
            raise ProviderError(
                "real_scheduler",
                "algorithm must be one of the existing supported scheduler IDs or 'adaptive'.",
                400,
            )
        if adaptive_objective not in ADAPTIVE_OBJECTIVES:
            raise ProviderError(
                "real_scheduler",
                "adaptive_objective must be balanced, latency, or resource_utilization.",
                400,
            )
        self._validate_requirement("required_disk_mb", required_disk_mb)
        self._validate_requirement("data_size_mb", data_size_mb)
        if deadline_seconds is not None:
            self._validate_requirement("deadline_seconds", deadline_seconds)
            if deadline_seconds == 0:
                raise ProviderError(
                    "real_scheduler", "deadline_seconds must be greater than zero.", 400
                )
        try:
            configured_weights = validate_weights(weights)
        except SchedulingError as exc:
            raise ProviderError("real_scheduler", str(exc), 400) from exc

        task_record = self.database.get_real_task(task_id)
        if task_record is None:
            raise ProviderError("real_scheduler", "Real-World task not found.", 404)
        if task_record.get("source_mode") != "real":
            raise ProviderError(
                "real_scheduler", "Task is not tagged as Real-World data.", 409
            )
        task_requirements = task_record.get("resource_estimate")
        if not isinstance(task_requirements, dict):
            raise ProviderError(
                "real_scheduler", "Task has no resource requirement profile.", 409
            )
        cpu_demand = task_requirements.get("cpu_cores")
        memory_demand_mb = task_requirements.get("memory_mb")
        self._validate_requirement("cpu_cores", cpu_demand, allow_zero=False)
        self._validate_requirement("memory_mb", memory_demand_mb)

        created_at = datetime.now(timezone.utc).isoformat()
        normalized_nodes = self._normalized_nodes(
            data_size_mb=data_size_mb,
            required_disk_mb=required_disk_mb,
        )
        network_links = self.network_monitor.list_links()["links"]
        nodes: list[Node] = []
        scheduler_tasks: dict[str, Task] = {}
        excluded: dict[str, str] = {}
        input_records: list[dict[str, Any]] = []
        input_by_node = {item["node_id"]: item for item in normalized_nodes}
        task = Task(
            task_id=task_id,
            source_sensor_id=task_record["source_sensor_id"],
            task_type=task_record["task_type"],
            cpu_demand=float(cpu_demand),
            data_size_mb=data_size_mb,
            priority=1,
            deadline_seconds=deadline_seconds,
            arrival_time=created_at,
            arrival_clock=0,
        )
        probe_source_id = self.network_monitor.source_node_id
        links_by_destination = {
            link["destination_node_id"]: link
            for link in network_links
            if link["source_node_id"] == probe_source_id
            and link["destination_node_id"] != probe_source_id
        }

        for metrics in normalized_nodes:
            node_id = metrics["node_id"]
            execution_type = "local" if node_id == probe_source_id else "remote"
            network_required = execution_type == "remote" or data_size_mb > 0
            link = links_by_destination.get(node_id)
            metrics["network"] = self._normalized_network(link)
            metrics["execution_type"] = execution_type
            metrics["network_eligibility_required"] = network_required
            if not network_required:
                metrics["network"]["status"] = "NOT_REQUIRED"
                metrics["network"]["eligibility_status"] = "NOT_REQUIRED"
                metrics["network"]["eligibility_required"] = False
            else:
                metrics["network"]["eligibility_required"] = True
                metrics["network"]["eligibility_status"] = metrics["network"][
                    "status"
                ]
                if (
                    data_size_mb > 0
                    and metrics["network"]["eligibility_status"] == "LIVE"
                    and metrics["network"]["bandwidth_status"] != "LIVE"
                ):
                    metrics["network"]["eligibility_status"] = metrics["network"][
                        "bandwidth_status"
                    ]
            rejection = self._eligibility_error(
                metrics, link, memory_demand_mb, network_required=network_required
            )
            if rejection is not None:
                excluded[node_id] = rejection
                input_records.append(metrics)
                continue

            if network_required:
                measured_latency = link["latency_ms"]
                packet_loss = link.get("packet_loss_percent")
                bandwidth = link.get("bandwidth_mbps")
                effective_latency = self._effective_latency_ms(
                    measured_latency,
                    packet_loss,
                    bandwidth,
                    data_size_mb,
                )
                metrics["network"]["effective_latency_ms"] = effective_latency
                metrics["network"]["effective_latency_method"] = (
                    "ping_rtt"
                    + (
                        " + expected_retransmission_factor"
                        if packet_loss is not None
                        else ""
                    )
                    + (
                        " + measured_payload_transfer_time"
                        if bandwidth is not None
                        else ""
                    )
                )
            else:
                effective_latency = 0.0
                metrics["network"]["effective_latency_ms"] = None
                metrics["network"]["effective_latency_method"] = "not_required"
            core_count = metrics["cpu_cores"]
            cpu_load_cores = core_count * metrics["cpu_utilization_percent"] / 100
            load_task_id = f"observed-load-{node_id}"
            scheduler_tasks[load_task_id] = Task(
                task_id=load_task_id,
                source_sensor_id="infrastructure-telemetry",
                task_type="observed_cpu_load",
                cpu_demand=cpu_load_cores,
                data_size_mb=0,
                priority=1,
                deadline_seconds=None,
                arrival_time=metrics["sampled_at"],
                arrival_clock=0,
            )
            node = Node(
                node_id=node_id,
                name=metrics["name"],
                node_type=metrics["node_type"],
                processing_capacity=core_count,
                processing_rate=core_count,
                network_latency_ms=effective_latency,
                online=True,
                active_task_id=load_task_id,
            )
            nodes.append(node)
            input_records.append(metrics)

        candidates, algorithm_excluded = eligible_candidates(
            nodes,
            scheduler_tasks,
            task,
            now=0,
        )
        excluded.update(algorithm_excluded)
        candidate_records = [
            self._candidate_record(candidate, input_by_node[candidate.node.node_id])
            for candidate in candidates
        ]
        selection: AllocationCandidate | None = None
        adaptive_decision = None
        if candidates:
            try:
                if adaptive_requested:
                    alternatives = []
                    candidate_by_algorithm = {}
                    stable_seed = int.from_bytes(
                        hashlib.sha256(task_id.encode("utf-8")).digest()[:4],
                        "big",
                    )
                    for candidate_algorithm in sorted(ALGORITHMS):
                        candidate_selection, _ = choose_candidate(
                            candidate_algorithm,
                            candidates,
                            self.round_robin_offset,
                            configured_weights,
                            SchedulerState(stable_seed),
                        )
                        candidate_by_algorithm[candidate_algorithm] = (
                            candidate_selection
                        )
                        alternatives.append(
                            {
                                "algorithm": candidate_algorithm,
                                "accepted_task_count": 1,
                                "rejected_task_count": 0,
                                "mean_estimated_delay_ms": (
                                    candidate_selection.completion_time_seconds
                                    * 1000
                                ),
                                "mean_projected_resource_utilization_percent": (
                                    candidate_selection.projected_utilization
                                ),
                                "maximum_projected_resource_utilization_percent": (
                                    candidate_selection.projected_utilization
                                ),
                                "selected_node_id": (
                                    candidate_selection.node.node_id
                                ),
                            }
                        )
                    adaptive_features = {
                        "task_count": 1,
                        "estimated_cpu_cores": float(cpu_demand),
                        "estimated_memory_mb": float(memory_demand_mb),
                        "required_disk_mb": required_disk_mb,
                        "network_payload_mb": data_size_mb,
                        "deadline_seconds": deadline_seconds,
                        "device_count": len(normalized_nodes),
                        "eligible_device_count": len(candidates),
                        "available_device_count": sum(
                            item["node_available"] is True
                            for item in normalized_nodes
                        ),
                        "cpu_utilization_provenance": "LIVE_REAL_TELEMETRY",
                        "memory_provenance": "LIVE_REAL_TELEMETRY",
                        "network_provenance": "LIVE_MEASURED_LINKS",
                        "priority_input_supported": False,
                        "prediction": prediction_unavailable(),
                    }
                    adaptive_decision = select_algorithm_from_metrics(
                        alternatives,
                        objective=adaptive_objective,
                        features=adaptive_features,
                    )
                    algorithm = adaptive_decision["selected_algorithm"]
                    selection = candidate_by_algorithm[algorithm]
                    explanation = (
                        f"{adaptive_decision['selection_rationale']} "
                        f"The selected existing policy then chose "
                        f"{selection.node.name}."
                    )
                else:
                    selection, explanation = choose_candidate(
                        algorithm,
                        candidates,
                        self.round_robin_offset,
                        configured_weights,
                        self.algorithm_state,
                    )
            except SchedulingError as exc:
                raise ProviderError("real_scheduler", str(exc), 400) from exc
            if algorithm in {"round_robin", "weighted_round_robin"}:
                self.round_robin_offset += 1
            selected_node_id = selection.node.node_id
            chosen = input_by_node[selected_node_id]
            if chosen["network_eligibility_required"]:
                network_explanation = (
                    f"a fresh verified {chosen['network']['provenance']} link"
                )
                network_measurement_explanation = (
                    f"Measured link RTT was {chosen['network']['latency_ms']:g} ms; "
                    f"packet loss is "
                    f"{self._value_text(chosen['network']['packet_loss_percent'])}; "
                    f"bandwidth is "
                    f"{self._value_text(chosen['network']['bandwidth_mbps'])} Mbps."
                )
            else:
                network_explanation = (
                    "network eligibility NOT_REQUIRED for local execution "
                    "(no inter-node transfer required)"
                )
                network_measurement_explanation = (
                    "No inter-node network measurements were used."
                )
            explanation = (
                f"{explanation} Real telemetry eligibility passed: node availability, "
                f"fresh CPU/RAM, task memory requirement, and {network_explanation}. "
                f"CPU was {chosen['cpu_utilization_percent']:.1f}% of "
                f"{chosen['cpu_cores']:g} cores; memory available was "
                f"{chosen['memory_available_bytes']} bytes. "
                f"{network_measurement_explanation} "
                f"Disk available is {self._value_text(chosen['disk_available_bytes'])} bytes."
            )
        else:
            selected_node_id = None
            explanation = (
                "Task not scheduled: no node met the explicit Real-World eligibility "
                "requirements. "
                + "; ".join(f"{key}: {value}" for key, value in excluded.items())
            )

        decision = {
            "task_id": task_id,
            "algorithm": algorithm,
            "selected_node_id": selected_node_id,
            "status": "scheduled" if selected_node_id is not None else "rejected",
            "explanation": explanation,
            "created_at": created_at,
            "source_mode": "real",
            "requirements": {
                "requested_algorithm": "adaptive" if adaptive_requested else algorithm,
                "scheduling_mode": "adaptive" if adaptive_requested else "manual",
                "adaptive_objective": (
                    adaptive_objective if adaptive_requested else None
                ),
                "adaptive_selection": adaptive_decision,
                "cpu_cores": float(cpu_demand),
                "memory_mb": float(memory_demand_mb),
                "disk_mb": required_disk_mb,
                "network_payload_mb": data_size_mb,
                "deadline_seconds": deadline_seconds,
                "resource_profile_provenance": task_requirements.get("method"),
                "calibration_status": task_requirements.get("calibration_status"),
                "execution": (
                    {
                        "type": chosen["execution_type"],
                        "network_eligibility_required": chosen[
                            "network_eligibility_required"
                        ],
                        "network_eligibility_status": chosen["network"][
                            "eligibility_status"
                        ],
                    }
                    if selected_node_id is not None
                    else None
                ),
            },
            "input_metrics": input_records,
            "excluded_nodes": excluded,
            "candidates": candidate_records,
        }
        persisted = self.database.save_real_scheduling_decision(decision)
        return persisted

    def _normalized_nodes(
        self, *, data_size_mb: float, required_disk_mb: float
    ) -> list[dict[str, Any]]:
        nodes = self.infrastructure.list_nodes()["nodes"]
        workers = self.database.list_real_workers()
        now = datetime.now(timezone.utc)
        workers_by_node = {}
        for worker in workers:
            heartbeat = datetime.fromisoformat(worker["heartbeat_at"])
            age = (now - heartbeat).total_seconds()
            resources_at = datetime.fromisoformat(
                worker["resources"]["sampled_at"].replace("Z", "+00:00")
            )
            resource_age = (now - resources_at).total_seconds()
            if (
                0 <= age <= self.worker_heartbeat_timeout_seconds
                and 0 <= resource_age <= self.worker_heartbeat_timeout_seconds
            ):
                workers_by_node[worker["node_id"]] = worker

        normalized = []
        for node in nodes:
            normalized.append(
                {
                    "node_id": node["node_id"],
                    "worker_id": (
                        workers_by_node[node["node_id"]]["worker_id"]
                        if node["node_id"] in workers_by_node
                        else None
                    ),
                    "worker_status": (
                        "ONLINE"
                        if node["node_id"] in workers_by_node
                        else (
                            "OFFLINE"
                            if any(
                                worker["node_id"] == node["node_id"]
                                for worker in workers
                            )
                            else "NOT_REGISTERED"
                        )
                    ),
                    "name": node["name"],
                    "node_type": node["node_type"],
                    "exporter_type": node["exporter_type"],
                    "telemetry_status": node["telemetry_status"],
                    "last_successful_collection_at": node[
                        "last_successful_collection_at"
                    ],
                    "freshness_threshold_seconds": node[
                        "freshness_threshold_seconds"
                    ],
                    "node_available": node["node_available"],
                    "cpu_cores": node["cpu_cores"],
                    "cpu_utilization_percent": node["cpu_utilization_percent"],
                    "memory_total_bytes": node["memory_total_bytes"],
                    "memory_available_bytes": node["memory_available_bytes"],
                    "disk_total_bytes": node["disk_total_bytes"],
                    "disk_available_bytes": node["disk_available_bytes"],
                    "sampled_at": node["sampled_at"],
                    "metrics_provenance": node.get(
                        "metrics_provenance", node["exporter_type"]
                    ),
                    "required_disk_mb": required_disk_mb,
                    "network_payload_mb": data_size_mb,
                }
            )
        return normalized

    @staticmethod
    def _normalized_network(link: dict[str, Any] | None) -> dict[str, Any]:
        if link is None:
            return {
                "status": "UNKNOWN",
                "latency_ms": None,
                "packet_loss_percent": None,
                "bandwidth_mbps": None,
                "bandwidth_status": "UNKNOWN",
                "timestamp_utc": None,
                "provenance": None,
            }
        verified = (
            link.get("telemetry_status") == "LIVE"
            and link.get("provenance") in {"windows_ping", "linux_ping"}
            and link.get("latency_ms") is not None
            and link.get("packet_loss_percent") is not None
        )
        return {
            "status": (
                "LIVE"
                if verified
                else (
                    link.get("telemetry_status")
                    if link.get("telemetry_status") in {"STALE", "OFFLINE"}
                    else "UNKNOWN"
                )
            ),
            "latency_ms": link.get("latency_ms"),
            "packet_loss_percent": link.get("packet_loss_percent"),
            "bandwidth_mbps": link.get("bandwidth_mbps"),
            "bandwidth_status": (
                "LIVE"
                if link.get("bandwidth_status") == "LIVE"
                and RealWorldScheduler._is_finite_number(
                    link.get("bandwidth_mbps")
                )
                and link.get("bandwidth_mbps") > 0
                else (
                    "STALE"
                    if link.get("bandwidth_status") == "STALE"
                    else "UNKNOWN"
                )
            ),
            "timestamp_utc": link.get("timestamp_utc"),
            "provenance": link.get("provenance"),
        }

    @staticmethod
    def _eligibility_error(
        metrics: dict[str, Any],
        link: dict[str, Any] | None,
        memory_demand_mb: float,
        *,
        network_required: bool,
    ) -> str | None:
        if metrics["telemetry_status"] != "LIVE":
            return (
                f"node telemetry is {metrics['telemetry_status']}; fresh node metrics are required"
            )
        if metrics.get("worker_status") != "ONLINE":
            return (
                "no authenticated worker with a fresh heartbeat is registered "
                f"on this node (worker status: {metrics.get('worker_status')})"
            )
        if metrics["node_available"] is not True:
            return "node availability is not verified as online"
        required_metrics = (
            "cpu_cores",
            "cpu_utilization_percent",
            "memory_total_bytes",
            "memory_available_bytes",
        )
        missing = [field for field in required_metrics if metrics[field] is None]
        if missing:
            return "required CPU/RAM metrics unavailable: " + ", ".join(missing)
        if any(
            not RealWorldScheduler._is_finite_number(metrics[field])
            for field in required_metrics
        ):
            return "required CPU/RAM metrics contain invalid values"
        if metrics["cpu_cores"] <= 0 or metrics["memory_total_bytes"] <= 0:
            return "CPU core count and total memory must be positive"
        if (
            not math.isfinite(metrics["cpu_cores"])
            or not math.isfinite(metrics["cpu_utilization_percent"])
            or not 0 <= metrics["cpu_utilization_percent"] <= 100
        ):
            return "CPU core count or utilization is invalid"
        if (
            metrics["memory_available_bytes"] < 0
            or metrics["memory_available_bytes"] > metrics["memory_total_bytes"]
        ):
            return "available RAM is outside the measured total-memory range"
        if metrics["memory_available_bytes"] < memory_demand_mb * 1024 * 1024:
            return (
                f"insufficient available RAM for task "
                f"({metrics['memory_available_bytes']} bytes available)"
            )
        required_disk_bytes = metrics["required_disk_mb"] * 1024 * 1024
        if required_disk_bytes > 0:
            if (
                not RealWorldScheduler._is_finite_number(
                    metrics["disk_total_bytes"]
                )
                or not RealWorldScheduler._is_finite_number(
                    metrics["disk_available_bytes"]
                )
            ):
                return "task requires disk space but fresh disk metrics are unavailable"
            if (
                metrics["disk_total_bytes"] <= 0
                or metrics["disk_available_bytes"] < 0
                or metrics["disk_available_bytes"] > metrics["disk_total_bytes"]
            ):
                return "task requires disk space but disk metrics are invalid"
            if metrics["disk_available_bytes"] < required_disk_bytes:
                return (
                    f"insufficient available disk for task "
                    f"({metrics['disk_available_bytes']} bytes available)"
                )
        if not network_required:
            return None

        network = metrics["network"]
        if (
            link is None
            or network["status"] != "LIVE"
            or network["provenance"] not in {"windows_ping", "linux_ping"}
            or network["latency_ms"] is None
            or network["packet_loss_percent"] is None
        ):
            if (
                metrics["execution_type"] == "local"
                and metrics["network_payload_mb"] > 0
            ):
                return (
                    "network transfer is required, but no verified inter-node "
                    "link is available for local execution; self-links are not used"
                )
            return (
                f"network status is {network['status']}; a fresh verified ping with "
                "measured latency and packet loss is required"
            )
        if (
            not RealWorldScheduler._is_finite_number(network["latency_ms"])
            or network["latency_ms"] < 0
            or not RealWorldScheduler._is_finite_number(
                network["packet_loss_percent"]
            )
            or not 0 <= network["packet_loss_percent"] <= 100
        ):
            return "measured latency or packet loss is invalid"
        if (
            metrics["network_payload_mb"] > 0
            and (
                network["bandwidth_status"] != "LIVE"
                or network["bandwidth_mbps"] is None
                or not RealWorldScheduler._is_finite_number(
                    network["bandwidth_mbps"]
                )
                or network["bandwidth_mbps"] <= 0
            )
        ):
            return (
                f"network status is {network['bandwidth_status']} for this payload; "
                "fresh measured bandwidth is required"
            )
        if (
            network["packet_loss_percent"] is not None
            and network["packet_loss_percent"] >= 100
        ):
            return "measured packet loss is 100%; link is not eligible"
        return None

    @staticmethod
    def _effective_latency_ms(
        latency_ms: float,
        packet_loss_percent: float | None,
        bandwidth_mbps: float | None,
        data_size_mb: float,
    ) -> float:
        retransmission_factor = (
            1 / (1 - packet_loss_percent / 100)
            if packet_loss_percent is not None and packet_loss_percent < 100
            else 1
        )
        transfer_time_ms = (
            data_size_mb * 8_000 / bandwidth_mbps
            if bandwidth_mbps is not None and bandwidth_mbps > 0
            else 0
        )
        result = latency_ms * retransmission_factor + transfer_time_ms
        if not math.isfinite(result):
            raise ProviderError(
                "real_scheduler", "Measured network values produce an invalid cost.", 400
            )
        return result

    @staticmethod
    def _candidate_record(
        candidate: AllocationCandidate, metrics: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "node_id": candidate.node.node_id,
            "execution_type": metrics["execution_type"],
            "network_eligibility_required": metrics[
                "network_eligibility_required"
            ],
            "network_eligibility_status": metrics["network"][
                "eligibility_status"
            ],
            "projected_utilization_percent": candidate.projected_utilization,
            "measured_network_latency_ms": metrics["network"]["latency_ms"],
            "effective_network_latency_ms": metrics["network"][
                "effective_latency_ms"
            ],
            "packet_loss_percent": metrics["network"]["packet_loss_percent"],
            "bandwidth_mbps": metrics["network"]["bandwidth_mbps"],
            "estimated_response_time_ms": candidate.response_time_ms,
            "estimated_processing_time_ms": candidate.processing_time_ms,
            "network_provenance": metrics["network"]["provenance"],
            "metrics_provenance": metrics["metrics_provenance"],
        }

    @staticmethod
    def _validate_requirement(
        name: str, value: Any, *, allow_zero: bool = True
    ) -> None:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
            or (not allow_zero and value <= 0)
        ):
            comparator = "greater than zero" if not allow_zero else "non-negative"
            raise ProviderError(
                "real_scheduler", f"{name} must be a finite {comparator} number.", 400
            )

    @staticmethod
    def _is_finite_number(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )

    @staticmethod
    def _value_text(value: Any) -> str:
        return "UNKNOWN" if value is None else f"{value:g}"
