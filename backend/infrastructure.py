import json
import logging
import math
import os
import re
import socket
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

import psutil

from real_world import ProviderError
from simulation.database import SimulationDatabase


class PrometheusClient:
    def __init__(
        self,
        base_url: str | None,
        *,
        bearer_token: str | None = None,
        timeout_seconds: float = 10.0,
        opener: Any = urllib.request.urlopen,
    ):
        self.base_url = base_url.rstrip("/") if base_url else None
        if self.base_url:
            parsed_url = urllib.parse.urlsplit(self.base_url)
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                raise ValueError("PROMETHEUS_URL must be an HTTP or HTTPS URL.")
            if parsed_url.username is not None or parsed_url.password is not None:
                raise ValueError(
                    "PROMETHEUS_URL must not contain embedded credentials; use PROMETHEUS_BEARER_TOKEN."
                )
        self.bearer_token = bearer_token.strip() if bearer_token else None
        self.timeout_seconds = timeout_seconds
        self.opener = opener

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def query(self, expression: str) -> list[dict[str, Any]]:
        if not self.base_url:
            raise ProviderError(
                "prometheus",
                "Prometheus is not configured. Set PROMETHEUS_URL.",
                503,
            )
        body = urllib.parse.urlencode({"query": expression}).encode("ascii")
        headers = {"Accept": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = "Bearer " + self.bearer_token
        request = urllib.request.Request(
            f"{self.base_url}/api/v1/query",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout_seconds) as response:
                status = getattr(response, "status", 200)
                payload_bytes = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            message = (
                "Prometheus authentication failed."
                if status in {401, 403}
                else f"Prometheus returned HTTP {status}."
            )
            raise ProviderError("prometheus", message, 502) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderError("prometheus", "Prometheus request timed out.", 504) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ProviderError(
                    "prometheus", "Prometheus request timed out.", 504
                ) from exc
            raise ProviderError(
                "prometheus", f"Could not connect to Prometheus: {exc.reason}.", 502
            ) from exc

        if status >= 400:
            raise ProviderError("prometheus", f"Prometheus returned HTTP {status}.", 502)
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError("prometheus", "Prometheus returned invalid JSON.") from exc
        if (
            not isinstance(payload, dict)
            or payload.get("status") != "success"
            or not isinstance(payload.get("data"), dict)
            or not isinstance(payload["data"].get("result"), list)
        ):
            error = payload.get("error") if isinstance(payload, dict) else None
            detail = f" {error}" if isinstance(error, str) else ""
            raise ProviderError(
                "prometheus", f"Prometheus query failed.{detail}"
            )
        return payload["data"]["result"]


class WindowsPsutilMetricsProvider:
    PROVENANCE = "windows_psutil"

    def __init__(
        self,
        database: SimulationDatabase,
        *,
        freshness_threshold_seconds: int = 120,
        disk_path: str | None = None,
        cpu_sample_interval: float = 0.1,
    ):
        self.database = database
        self.freshness_threshold_seconds = freshness_threshold_seconds
        self.disk_path = disk_path or os.environ.get("SystemDrive", "C:\\")
        self.cpu_sample_interval = cpu_sample_interval

    def collect(self, node: dict[str, Any]) -> dict[str, Any]:
        sampled_at = datetime.now(timezone.utc).isoformat()
        try:
            cpu_percent = psutil.cpu_percent(interval=self.cpu_sample_interval)
            cpu_cores = psutil.cpu_count(logical=True)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage(self.disk_path)
            counters = psutil.net_io_counters(pernic=True) or {}
        except (OSError, psutil.Error) as exc:
            return self._unavailable_sample(node, sampled_at, str(exc))

        if cpu_cores is None or cpu_cores < 1:
            return self._unavailable_sample(
                node, sampled_at, "psutil did not report logical CPU cores."
            )

        previous = {
            entry["interface"]: entry
            for entry in self.database.list_real_network_interfaces(node["node_id"])
        }
        interface_samples: list[dict[str, Any]] = []
        receive_rates: list[float] = []
        transmit_rates: list[float] = []
        for interface, counter in counters.items():
            prior = previous.get(interface)
            receive_rate, transmit_rate = self._counter_rates(
                sampled_at, counter, prior
            )
            if receive_rate is not None:
                receive_rates.append(receive_rate)
            if transmit_rate is not None:
                transmit_rates.append(transmit_rate)
            interface_samples.append(
                {
                    "node_id": node["node_id"],
                    "node_name": node["name"],
                    "interface": interface,
                    "bytes_received": counter.bytes_recv,
                    "bytes_sent": counter.bytes_sent,
                    "packets_received": counter.packets_recv,
                    "packets_sent": counter.packets_sent,
                    "bytes_received_per_second": receive_rate,
                    "bytes_sent_per_second": transmit_rate,
                    "sampled_at": sampled_at,
                    "provenance": self.PROVENANCE,
                    "source_mode": "real",
                }
            )
        if interface_samples:
            self.database.save_real_network_interfaces(interface_samples)

        network_rates_ready = bool(counters) and (
            len(receive_rates) == len(counters)
            and len(transmit_rates) == len(counters)
        )
        warnings = []
        if not counters:
            warnings.append("psutil returned no network interface counters.")
        elif not network_rates_ready:
            warnings.append(
                "Network rates are unavailable until two counter samples are "
                "collected for every interface."
            )

        return {
            "node_id": node["node_id"],
            "node_available": True,
            "cadvisor_available": None,
            "cpu_utilization_percent": float(cpu_percent),
            "cpu_cores": float(cpu_cores),
            "memory_total_bytes": float(memory.total),
            "memory_available_bytes": float(memory.available),
            "memory_used_bytes": float(memory.total - memory.available),
            "memory_utilization_percent": float(memory.percent),
            "disk_total_bytes": float(disk.total),
            "disk_available_bytes": float(disk.free),
            "disk_used_bytes": float(disk.total - disk.free),
            "disk_utilization_percent": float(disk.percent),
            "network_receive_bytes_per_second": (
                sum(receive_rates) if network_rates_ready else None
            ),
            "network_transmit_bytes_per_second": (
                sum(transmit_rates) if network_rates_ready else None
            ),
            "container_cpu_cores": None,
            "container_memory_bytes": None,
            "container_count": None,
            "sampled_at": sampled_at,
            "refreshed_at": sampled_at,
            "source_mode": "real",
            "collection_warnings": warnings,
        }

    def _unavailable_sample(
        self, node: dict[str, Any], sampled_at: str, reason: str
    ) -> dict[str, Any]:
        return {
            "node_id": node["node_id"],
            "node_available": False,
            "cadvisor_available": None,
            "cpu_utilization_percent": None,
            "cpu_cores": None,
            "memory_total_bytes": None,
            "memory_available_bytes": None,
            "memory_used_bytes": None,
            "memory_utilization_percent": None,
            "disk_total_bytes": None,
            "disk_available_bytes": None,
            "disk_used_bytes": None,
            "disk_utilization_percent": None,
            "network_receive_bytes_per_second": None,
            "network_transmit_bytes_per_second": None,
            "container_cpu_cores": None,
            "container_memory_bytes": None,
            "container_count": None,
            "sampled_at": sampled_at,
            "refreshed_at": sampled_at,
            "source_mode": "real",
            "collection_warnings": [
                f"Local Windows psutil collection failed: {reason}"
            ],
        }

    @staticmethod
    def _counter_rates(
        sampled_at: str,
        counter: Any,
        previous: dict[str, Any] | None,
    ) -> tuple[float | None, float | None]:
        if previous is None:
            return None, None
        try:
            elapsed = (
                datetime.fromisoformat(sampled_at)
                - datetime.fromisoformat(previous["sampled_at"])
            ).total_seconds()
        except (KeyError, TypeError, ValueError):
            return None, None
        if elapsed <= 0:
            return None, None
        received = (
            (counter.bytes_recv - previous["bytes_received"]) / elapsed
            if counter.bytes_recv >= previous["bytes_received"]
            else None
        )
        sent = (
            (counter.bytes_sent - previous["bytes_sent"]) / elapsed
            if counter.bytes_sent >= previous["bytes_sent"]
            else None
        )
        return received, sent


class RealInfrastructureProvider:
    NODE_EXPORTER_JOB = "node_exporter"
    WINDOWS_EXPORTER_JOB = "windows_exporter"
    CADVISOR_JOB = "cadvisor"
    HOST_METRIC_NAMES = (
        "cpu_utilization_percent",
        "cpu_cores",
        "memory_total_bytes",
        "memory_available_bytes",
        "disk_total_bytes",
        "disk_available_bytes",
        "network_receive_bytes_per_second",
        "network_transmit_bytes_per_second",
        "node_available",
    )
    def __init__(
        self,
        database: SimulationDatabase,
        prometheus: PrometheusClient,
        *,
        node_exporter_job: str = NODE_EXPORTER_JOB,
        windows_exporter_job: str = WINDOWS_EXPORTER_JOB,
        cadvisor_job: str = CADVISOR_JOB,
        freshness_threshold_seconds: int = 120,
        local_psutil_provider: WindowsPsutilMetricsProvider | None = None,
        logger: logging.Logger | None = None,
    ):
        self.database = database
        self.prometheus = prometheus
        self.node_exporter_job = node_exporter_job
        self.windows_exporter_job = windows_exporter_job
        self.cadvisor_job = cadvisor_job
        if freshness_threshold_seconds < 1:
            raise ValueError("Freshness threshold must be at least one second.")
        self.freshness_threshold_seconds = freshness_threshold_seconds
        self.local_psutil_provider = local_psutil_provider
        self.logger = logger or logging.getLogger(__name__)
        self.last_error: str | None = None
        self.last_metrics_refresh_at = (
            database.latest_real_compute_metrics_refresh()
        )
        self.last_prometheus_refresh_at = (
            database.latest_real_compute_metrics_refresh_for_provider("prometheus")
        )
        self.prometheus_status = (
            "not_configured"
            if not prometheus.configured
            else (
                "connected"
                if self.last_prometheus_refresh_at is not None
                else "configured"
            )
        )

    def register_node(self, node: dict[str, Any]) -> dict[str, Any]:
        normalized = self._validate_node(node)
        now = datetime.now(timezone.utc).isoformat()
        normalized["created_at"] = now
        normalized["updated_at"] = now
        try:
            registered = self.database.register_real_compute_node(normalized)
            return self._apply_telemetry_status(registered)
        except sqlite3.IntegrityError as exc:
            raise ProviderError(
                "node_registry",
                "Node ID and exporter instance labels must be unique.",
                409,
            ) from exc

    def register_local_windows_node(
        self, *, hostname: str | None = None
    ) -> dict[str, Any]:
        if self.local_psutil_provider is None:
            raise ProviderError(
                "windows_psutil",
                "Local Windows psutil monitoring is available only on a Windows backend.",
                503,
            )
        local_hostname = (hostname or socket.gethostname()).strip()
        if not local_hostname:
            raise ProviderError(
                "windows_psutil", "The local hostname could not be determined.", 503
            )
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", local_hostname).strip(".-_")
        slug = slug[:49] or "host"
        return self.register_node(
            {
                "node_id": f"windows-local-{slug}",
                "name": local_hostname[:120],
                "node_type": "physical",
                "node_exporter_instance": f"local-psutil.{slug}",
                "exporter_type": "windows_exporter",
                "metrics_provider": WindowsPsutilMetricsProvider.PROVENANCE,
            }
        )

    def refresh_local_windows_node(self) -> dict[str, Any]:
        if self.local_psutil_provider is None:
            raise ProviderError(
                "windows_psutil",
                "Local Windows psutil monitoring is available only on a Windows backend.",
                503,
            )
        hostname = socket.gethostname()
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", hostname).strip(".-_")
        node_id = f"windows-local-{(slug[:49] or 'host')}"
        node = next(
            (
                registered
                for registered in self.database.list_real_compute_nodes()
                if registered["node_id"] == node_id
                and registered["metrics_provider"]
                == WindowsPsutilMetricsProvider.PROVENANCE
            ),
            None,
        )
        if node is None:
            node = self.register_local_windows_node(hostname=hostname)

        sample = self.local_psutil_provider.collect(node)
        warnings = sample.pop("collection_warnings")
        self.database.save_real_compute_node_metrics([sample])
        self.last_metrics_refresh_at = sample["refreshed_at"]
        refreshed_node = next(
            node
            for node in self.list_nodes()["nodes"]
            if node["node_id"] == node_id
        )
        return {
            "node": refreshed_node,
            "refreshed_at": sample["refreshed_at"],
            "warnings": warnings,
        }

    def remove_node(self, node_id: str) -> bool:
        return self.database.remove_real_compute_node(node_id)

    def list_nodes(self) -> dict[str, Any]:
        nodes = [
            self._apply_telemetry_status(
                {
                    **node,
                    "metrics_provenance": (
                        node["metrics_provider"]
                        if node["metrics_provider"] == "windows_psutil"
                        else node["exporter_type"]
                    ),
                }
            )
            for node in self.database.list_real_compute_nodes()
        ]
        return {
            "source_mode": "real",
            "freshness_threshold_seconds": self.freshness_threshold_seconds,
            "nodes": nodes,
        }

    def refresh_metrics(self) -> dict[str, Any]:
        nodes = self.database.list_real_compute_nodes()
        if not nodes:
            if not self.prometheus.configured:
                self.prometheus_status = "not_configured"
                raise ProviderError(
                    "prometheus",
                    "Prometheus is not configured. Set PROMETHEUS_URL.",
                    503,
                )
            raise ProviderError(
                "node_registry",
                "Register at least one physical or cloud node before refreshing metrics.",
                400,
            )

        local_nodes = [
            node
            for node in nodes
            if node["metrics_provider"]
            == WindowsPsutilMetricsProvider.PROVENANCE
        ]
        prometheus_nodes = [
            node for node in nodes if node["metrics_provider"] == "prometheus"
        ]
        if len(local_nodes) + len(prometheus_nodes) != len(nodes):
            raise ProviderError(
                "node_registry", "A node uses an unsupported metrics provider.", 500
            )

        warnings: list[str] = []
        latest_refresh = self.last_metrics_refresh_at
        if local_nodes:
            if self.local_psutil_provider is None:
                raise ProviderError(
                    "windows_psutil",
                    "A local Windows psutil node is registered, but this backend is not running on Windows.",
                    503,
                )
            local_samples = [
                self.local_psutil_provider.collect(node) for node in local_nodes
            ]
            for sample in local_samples:
                node_id = sample["node_id"]
                warnings.extend(
                    f"{node_id}: {warning}"
                    for warning in sample.pop("collection_warnings")
                )
            self.database.save_real_compute_node_metrics(local_samples)
            latest_refresh = max(
                sample["refreshed_at"] for sample in local_samples
            )
            self.last_metrics_refresh_at = latest_refresh

        if prometheus_nodes and not self.prometheus.configured:
            self.prometheus_status = "not_configured"
            if not local_nodes:
                raise ProviderError(
                    "prometheus",
                    "Prometheus is not configured. Set PROMETHEUS_URL.",
                    503,
                )
            warnings.append(
                f"Prometheus is not configured; skipped {len(prometheus_nodes)} "
                "Prometheus-backed node(s)."
            )

        if prometheus_nodes and self.prometheus.configured:
            self._refresh_prometheus_nodes(prometheus_nodes)
            latest_refresh = self.last_metrics_refresh_at

        refreshed_nodes = self.list_nodes()["nodes"]
        warnings.extend(
            f"{node['node_id']}: {warning}"
            for node in refreshed_nodes
            for warning in node["telemetry_warnings"]
            if not any(
                warning in existing
                for existing in warnings
                if existing.startswith(f"{node['node_id']}:")
            )
        )
        return {
            "source_mode": "real",
            "refreshed_at": latest_refresh,
            "warnings": warnings,
            "nodes": refreshed_nodes,
        }

    def _refresh_prometheus_nodes(
        self, nodes: list[dict[str, Any]]
    ) -> None:
        node_exporter_instances = sorted(
            {
                node["node_exporter_instance"]
                for node in nodes
                if node["exporter_type"] == "node_exporter"
            }
        )
        windows_exporter_instances = sorted(
            {
                node["node_exporter_instance"]
                for node in nodes
                if node["exporter_type"] == "windows_exporter"
            }
        )
        cadvisor_instances = sorted(
            {node["cadvisor_instance"] for node in nodes if node["cadvisor_instance"]}
        )
        cadvisor_selector = self._instance_selector(cadvisor_instances)
        queries: list[tuple[str, str]] = []
        if node_exporter_instances:
            queries.extend(
                self._node_exporter_queries(
                    self._instance_selector(node_exporter_instances),
                    self.node_exporter_job,
                ).items()
            )
        if windows_exporter_instances:
            queries.extend(
                self._windows_exporter_queries(
                    self._instance_selector(windows_exporter_instances),
                    self.windows_exporter_job,
                ).items()
            )
        if cadvisor_instances:
            queries.extend(
                self._cadvisor_queries(cadvisor_selector, self.cadvisor_job).items()
            )

        try:
            results: dict[str, dict[str, tuple[float, str | None]]] = {}
            for name, expression in queries:
                results.setdefault(name, {}).update(
                    self._result_map(self.prometheus.query(expression))
                )
            refreshed_at = datetime.now(timezone.utc).isoformat()
            samples = [
                self._node_metrics(node, results, refreshed_at)
                for node in nodes
            ]
            self.database.save_real_compute_node_metrics(samples)
        except ProviderError as exc:
            self.prometheus_status = "error"
            self.last_error = str(exc)
            self.logger.warning("Prometheus metrics refresh failed: %s", exc)
            raise

        self.prometheus_status = "connected"
        self.last_error = None
        self.last_metrics_refresh_at = refreshed_at
        self.last_prometheus_refresh_at = refreshed_at

    @classmethod
    def _node_exporter_queries(
        cls, selector: str, job: str
    ) -> dict[str, str]:
        return {
            "cpu_utilization_percent": (
                "100 * (1 - avg by (instance) "
                f"(rate(node_cpu_seconds_total{{mode=\"idle\",instance=~{selector}}}[5m])))"
            ),
            "cpu_cores": (
                "count by (instance) "
                f"(node_cpu_seconds_total{{mode=\"idle\",instance=~{selector}}})"
            ),
            "memory_total_bytes": (
                "node_memory_MemTotal_bytes"
                f"{{instance=~{selector}}}"
            ),
            "memory_available_bytes": (
                "node_memory_MemAvailable_bytes"
                f"{{instance=~{selector}}}"
            ),
            "disk_total_bytes": (
                "sum by (instance) (node_filesystem_size_bytes"
                f"{{mountpoint=\"/\",fstype!~\"tmpfs|overlay|squashfs\",instance=~{selector}}})"
            ),
            "disk_available_bytes": (
                "sum by (instance) (node_filesystem_avail_bytes"
                f"{{mountpoint=\"/\",fstype!~\"tmpfs|overlay|squashfs\",instance=~{selector}}})"
            ),
            "network_receive_bytes_per_second": (
                "sum by (instance) (rate(node_network_receive_bytes_total"
                f"{{device!=\"lo\",instance=~{selector}}}[5m]))"
            ),
            "network_transmit_bytes_per_second": (
                "sum by (instance) (rate(node_network_transmit_bytes_total"
                f"{{device!=\"lo\",instance=~{selector}}}[5m]))"
            ),
            "node_available": (
                "max by (instance) (up"
                f"{{job={json.dumps(job)},instance=~{selector}}})"
            ),
        }

    @staticmethod
    def _windows_exporter_queries(selector: str, job: str) -> dict[str, str]:
        return {
            "cpu_utilization_percent": (
                "100 * (1 - avg by (instance) "
                f"(rate(windows_cpu_time_seconds_total{{mode=\"idle\",instance=~{selector}}}[5m])))"
            ),
            "cpu_cores": (
                "max by (instance) "
                f"(windows_cpu_logical_processor{{instance=~{selector}}})"
            ),
            "memory_total_bytes": (
                "windows_memory_physical_total_bytes"
                f"{{instance=~{selector}}}"
            ),
            "memory_available_bytes": (
                "windows_memory_available_bytes"
                f"{{instance=~{selector}}}"
            ),
            "disk_total_bytes": (
                "sum by (instance) (windows_logical_disk_size_bytes"
                f"{{instance=~{selector}}})"
            ),
            "disk_available_bytes": (
                "sum by (instance) (windows_logical_disk_free_bytes"
                f"{{instance=~{selector}}})"
            ),
            "network_receive_bytes_per_second": (
                "sum by (instance) (rate(windows_net_bytes_received_total"
                f"{{instance=~{selector}}}[5m]))"
            ),
            "network_transmit_bytes_per_second": (
                "sum by (instance) (rate(windows_net_bytes_sent_total"
                f"{{instance=~{selector}}}[5m]))"
            ),
            "node_available": (
                "max by (instance) (up"
                f"{{job={json.dumps(job)},instance=~{selector}}})"
            ),
        }

    @staticmethod
    def _cadvisor_queries(selector: str, job: str) -> dict[str, str]:
        return {
            "cadvisor_available": (
                "max by (instance) (up"
                f"{{job={json.dumps(job)},instance=~{selector}}})"
            ),
            "container_count": (
                "count by (instance) (count by (instance,id) "
                f"(container_last_seen{{job={json.dumps(job)},instance=~{selector},id!=\"\",image!=\"\"}}))"
            ),
            "container_cpu_cores": (
                "sum by (instance) (rate(container_cpu_usage_seconds_total"
                f"{{job={json.dumps(job)},instance=~{selector},id!=\"\",image!=\"\"}}[5m]))"
            ),
            "container_memory_bytes": (
                "sum by (instance) (container_memory_working_set_bytes"
                f"{{job={json.dumps(job)},instance=~{selector},id!=\"\",image!=\"\"}})"
            ),
        }

    def _apply_telemetry_status(self, node: dict[str, Any]) -> dict[str, Any]:
        refreshed_at = node["refreshed_at"]
        sampled_at = node["sampled_at"]
        node_available = node["node_available"]
        metrics_provider = node["metrics_provider"]
        warnings: list[str] = []
        latest_collection_at = refreshed_at
        status = "UNKNOWN"

        if refreshed_at is None:
            warnings.append(
                f"No successful {metrics_provider} collection has been recorded."
            )
        else:
            try:
                refreshed_time = datetime.fromisoformat(
                    refreshed_at.replace("Z", "+00:00")
                )
                age_seconds = (
                    datetime.now(timezone.utc) - refreshed_time
                ).total_seconds()
            except (TypeError, ValueError):
                age_seconds = math.inf
            if age_seconds > self.freshness_threshold_seconds:
                status = "STALE"
                warnings.append(
                    f"Last successful collection is older than "
                    f"{self.freshness_threshold_seconds} seconds."
                )
            elif node_available is False:
                status = "OFFLINE"
                warnings.append(
                    "The metrics provider reported this node as unavailable."
                )
            elif node_available is True and sampled_at is not None:
                status = "LIVE"
            else:
                warnings.append(
                    "The metrics provider did not return a current availability sample."
                )

        missing_metrics = [
            name
            for name in self.HOST_METRIC_NAMES
            if node.get(name) is None
        ]
        if node_available is None and refreshed_at is not None:
            if metrics_provider == "prometheus":
                warnings.append(
                    "No up-series matched the registered instance and exporter job; "
                    "check target discovery, job label, and exact instance label."
                )
        if missing_metrics:
            warnings.append(
                "No samples for: " + ", ".join(missing_metrics) + "."
            )
        if status == "LIVE" and sampled_at:
            try:
                sample_time = datetime.fromisoformat(
                    sampled_at.replace("Z", "+00:00")
                )
                sample_age = (
                    datetime.now(timezone.utc) - sample_time
                ).total_seconds()
                if sample_age > self.freshness_threshold_seconds:
                    status = "STALE"
                    warnings.append(
                        "Prometheus source sample timestamp is older than the freshness threshold."
                    )
                elif sample_age < -self.freshness_threshold_seconds:
                    status = "UNKNOWN"
                    warnings.append(
                        "Prometheus source sample timestamp is unexpectedly in the future."
                    )
            except (TypeError, ValueError):
                status = "UNKNOWN"
                warnings.append(
                    f"{metrics_provider} returned an invalid source timestamp."
                )

        return {
            **node,
            "metrics_provenance": (
                metrics_provider
                if metrics_provider == WindowsPsutilMetricsProvider.PROVENANCE
                else node["exporter_type"]
            ),
            "telemetry_status": status,
            "last_successful_collection_at": latest_collection_at,
            "freshness_threshold_seconds": self.freshness_threshold_seconds,
            "telemetry_warnings": warnings,
        }

    def status(self) -> dict[str, Any]:
        nodes = self.database.list_real_compute_nodes()
        prometheus_nodes = [
            node for node in nodes if node["metrics_provider"] == "prometheus"
        ]
        if not self.prometheus.configured:
            prometheus_status = "not_configured"
        elif self.last_prometheus_refresh_at is None:
            prometheus_status = "configured"
        else:
            prometheus_status = "connected"
            try:
                latest_refresh = datetime.fromisoformat(
                    self.last_prometheus_refresh_at.replace("Z", "+00:00")
                )
                refresh_age = (
                    datetime.now(timezone.utc) - latest_refresh
                ).total_seconds()
            except (TypeError, ValueError):
                refresh_age = math.inf
            if refresh_age > self.freshness_threshold_seconds:
                prometheus_status = "stale"
        if self.last_error and prometheus_nodes:
            prometheus_status = "error"

        node_exporter_status = self._integration_status(
            prometheus_nodes, "node_exporter"
        )
        windows_exporter_status = self._integration_status(
            prometheus_nodes, "windows_exporter"
        )
        windows_psutil_nodes = [
            node
            for node in nodes
            if node["metrics_provider"]
            == WindowsPsutilMetricsProvider.PROVENANCE
        ]
        windows_psutil_status = (
            self._integration_status(
                windows_psutil_nodes,
                metrics_provider=WindowsPsutilMetricsProvider.PROVENANCE,
            )
            if self.local_psutil_provider is not None
            else "not_supported"
        )
        cadvisor_nodes = [
            node for node in prometheus_nodes if node["cadvisor_instance"]
        ]
        cadvisor_status = self._integration_status(cadvisor_nodes, "cadvisor")
        return {
            "integrations": {
                "prometheus": prometheus_status,
                "node_exporter": node_exporter_status,
                "windows_exporter": windows_exporter_status,
                "windows_psutil": windows_psutil_status,
                "cadvisor": cadvisor_status,
            },
            "errors": (
                {"prometheus": self.last_error}
                if self.last_error and self.prometheus.configured and prometheus_nodes
                else {}
            ),
            "last_metrics_refresh_at": self.last_metrics_refresh_at,
            "freshness_threshold_seconds": self.freshness_threshold_seconds,
        }

    def _integration_status(
        self,
        nodes: list[dict[str, Any]],
        exporter_type: str | None = None,
        *,
        metrics_provider: str = "prometheus",
    ) -> str:
        if metrics_provider == "prometheus" and not self.prometheus.configured:
            return "not_configured"
        if metrics_provider == "prometheus" and self.last_error:
            return "error"
        matching = []
        availability_field = (
            "cadvisor_available" if exporter_type == "cadvisor" else "node_available"
        )
        for node in nodes:
            if node["metrics_provider"] != metrics_provider:
                continue
            if (
                exporter_type is not None
                and exporter_type != "cadvisor"
                and node["exporter_type"] != exporter_type
            ):
                continue
            refreshed_at = node["refreshed_at"]
            if refreshed_at is None:
                matching.append("UNKNOWN")
                continue
            try:
                age = (
                    datetime.now(timezone.utc)
                    - datetime.fromisoformat(refreshed_at.replace("Z", "+00:00"))
                ).total_seconds()
            except (TypeError, ValueError):
                matching.append("UNKNOWN")
                continue
            if age > self.freshness_threshold_seconds:
                matching.append("STALE")
            elif node[availability_field] is True:
                matching.append("LIVE")
            elif node[availability_field] is False:
                matching.append("OFFLINE")
            else:
                matching.append("UNKNOWN")
        if not matching:
            return "not_configured"
        statuses = set(matching)
        if "LIVE" in statuses:
            return "connected"
        if "STALE" in statuses:
            return "stale"
        if "OFFLINE" in statuses:
            return "disconnected"
        return "configured"

    @classmethod
    def _instance_selector(cls, instances: list[str]) -> str:
        pattern = "^(?:" + "|".join(
            re.escape(instance) for instance in instances
        ) + ")$"
        return json.dumps(pattern)

    @staticmethod
    def _result_map(results: list[dict[str, Any]]) -> dict[str, tuple[float, str | None]]:
        values: dict[str, tuple[float, str | None]] = {}
        for result in results:
            if not isinstance(result, dict):
                continue
            metric = result.get("metric")
            sample = result.get("value")
            if not isinstance(metric, dict) or not isinstance(metric.get("instance"), str):
                continue
            if not isinstance(sample, list) or len(sample) != 2:
                continue
            try:
                timestamp = float(sample[0])
                value = float(sample[1])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(timestamp) or not math.isfinite(value):
                continue
            try:
                sampled_at = datetime.fromtimestamp(
                    timestamp, timezone.utc
                ).isoformat()
            except (OverflowError, OSError, ValueError):
                continue
            values[metric["instance"]] = (value, sampled_at)
        return values

    @classmethod
    def _node_metrics(
        cls,
        node: dict[str, Any],
        results: dict[str, dict[str, tuple[float, str | None]]],
        refreshed_at: str,
    ) -> dict[str, Any]:
        instance = node["node_exporter_instance"]

        def metric(name: str, metric_instance: str) -> float | None:
            value = results.get(name, {}).get(metric_instance)
            return value[0] if value else None

        cpu = metric("cpu_utilization_percent", instance)
        cpu_cores = metric("cpu_cores", instance)
        memory_total = metric("memory_total_bytes", instance)
        memory_available = metric("memory_available_bytes", instance)
        disk_total = metric("disk_total_bytes", instance)
        disk_available = metric("disk_available_bytes", instance)
        network_receive = metric("network_receive_bytes_per_second", instance)
        network_transmit = metric("network_transmit_bytes_per_second", instance)
        sampled_values = [
            result.get(instance)
            for result in results.values()
        ]
        if node["cadvisor_instance"]:
            sampled_values.extend(
                result.get(node["cadvisor_instance"]) for result in results.values()
            )
        sampled_at_values = [
            sample[1]
            for sample in sampled_values
            if sample is not None and sample[1] is not None
        ]
        sampled_at = max(sampled_at_values) if sampled_at_values else None
        return {
            "node_id": node["node_id"],
            "source_mode": "real",
            "node_available": cls._availability(metric("node_available", instance)),
            "cadvisor_available": (
                cls._availability(
                    metric("cadvisor_available", node["cadvisor_instance"])
                )
                if node["cadvisor_instance"]
                else None
            ),
            "cpu_utilization_percent": cpu,
            "cpu_cores": cpu_cores,
            "memory_total_bytes": memory_total,
            "memory_available_bytes": memory_available,
            "memory_used_bytes": (
                max(memory_total - memory_available, 0)
                if memory_total is not None and memory_available is not None
                else None
            ),
            "memory_utilization_percent": (
                100 * (1 - memory_available / memory_total)
                if memory_total is not None
                and memory_total > 0
                and memory_available is not None
                else None
            ),
            "disk_total_bytes": disk_total,
            "disk_available_bytes": disk_available,
            "disk_used_bytes": (
                max(disk_total - disk_available, 0)
                if disk_total is not None and disk_available is not None
                else None
            ),
            "disk_utilization_percent": (
                100 * (1 - disk_available / disk_total)
                if disk_total is not None
                and disk_total > 0
                and disk_available is not None
                else None
            ),
            "network_receive_bytes_per_second": network_receive,
            "network_transmit_bytes_per_second": network_transmit,
            "container_cpu_cores": (
                metric("container_cpu_cores", node["cadvisor_instance"])
                if node["cadvisor_instance"]
                else None
            ),
            "container_memory_bytes": (
                metric("container_memory_bytes", node["cadvisor_instance"])
                if node["cadvisor_instance"]
                else None
            ),
            "container_count": (
                int(metric("container_count", node["cadvisor_instance"]))
                if metric("container_count", node["cadvisor_instance"]) is not None
                and node["cadvisor_instance"]
                else None
            ),
            "sampled_at": sampled_at,
            "refreshed_at": refreshed_at,
        }

    @staticmethod
    def _availability(value: float | None) -> bool | None:
        if value is None:
            return None
        return value >= 1

    @staticmethod
    def _validate_node(node: dict[str, Any]) -> dict[str, Any]:
        node_id = node.get("node_id")
        name = node.get("name")
        node_type = node.get("node_type")
        instance = node.get("node_exporter_instance")
        cadvisor_instance = node.get("cadvisor_instance")
        exporter_type = node.get("exporter_type", "node_exporter")
        metrics_provider = node.get("metrics_provider", "prometheus")
        if not isinstance(node_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", node_id
        ):
            raise ProviderError(
                "node_registry",
                "node_id must be 1–64 letters, numbers, dots, underscores, or hyphens.",
                400,
            )
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ProviderError(
                "node_registry", "name must contain 1–120 characters.", 400
            )
        if not isinstance(node_type, str) or node_type not in {"physical", "cloud"}:
            raise ProviderError(
                "node_registry", "node_type must be physical or cloud.", 400
            )
        if not isinstance(instance, str) or not instance.strip():
            raise ProviderError(
                "node_registry",
                "node_exporter_instance must be a non-empty Prometheus instance label.",
                400,
            )
        if not isinstance(exporter_type, str) or exporter_type not in {
            "node_exporter",
            "windows_exporter",
        }:
            raise ProviderError(
                "node_registry",
                "exporter_type must be node_exporter or windows_exporter.",
                400,
            )
        if not isinstance(metrics_provider, str) or metrics_provider not in {
            "prometheus",
            "windows_psutil",
        }:
            raise ProviderError(
                "node_registry",
                "metrics_provider must be prometheus or windows_psutil.",
                400,
            )
        if len(instance.strip()) > 255 or any(char.isspace() for char in instance.strip()):
            raise ProviderError(
                "node_registry",
                "node_exporter_instance must be at most 255 characters without whitespace.",
                400,
            )
        if cadvisor_instance is not None:
            if not isinstance(cadvisor_instance, str):
                raise ProviderError(
                    "node_registry",
                    "cadvisor_instance must be a string or null.",
                    400,
                )
            cadvisor_instance = cadvisor_instance.strip() or None
            if cadvisor_instance and (
                len(cadvisor_instance) > 255
                or any(char.isspace() for char in cadvisor_instance)
            ):
                raise ProviderError(
                    "node_registry",
                    "cadvisor_instance must be at most 255 characters without whitespace.",
                    400,
                )
        return {
            "node_id": node_id,
            "name": name.strip(),
            "node_type": node_type,
            "node_exporter_instance": instance.strip(),
            "cadvisor_instance": cadvisor_instance,
            "exporter_type": exporter_type,
            "metrics_provider": metrics_provider,
            "source_mode": "real",
        }
