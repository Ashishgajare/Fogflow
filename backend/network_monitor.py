import json
import ipaddress
import logging
import math
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import psutil

from real_world import ProviderError
from simulation.database import SimulationDatabase


class RealNetworkMonitor:
    def __init__(
        self,
        database: SimulationDatabase,
        infrastructure: Any,
        *,
        source_node_id: str | None,
        freshness_threshold_seconds: int = 120,
        iperf3_path: str = "iperf3",
        platform_name: str | None = None,
        command_runner: Any = subprocess.run,
        logger: logging.Logger | None = None,
    ):
        if freshness_threshold_seconds < 1:
            raise ValueError("Network freshness threshold must be at least one second.")
        self.database = database
        self.infrastructure = infrastructure
        self.source_node_id = source_node_id.strip() if source_node_id else None
        self.freshness_threshold_seconds = freshness_threshold_seconds
        self.iperf3_path = iperf3_path.strip() or "iperf3"
        self.platform_name = platform_name or sys.platform
        self.command_runner = command_runner
        self.logger = logger or logging.getLogger(__name__)

    @property
    def configured(self) -> bool:
        return bool(self.source_node_id)

    def list_links(self) -> dict[str, Any]:
        nodes = {
            node["node_id"]: node
            for node in self.database.list_real_compute_nodes()
        }
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        if self.source_node_id in nodes:
            for destination_id in nodes:
                if destination_id == self.source_node_id:
                    continue
                latest[(self.source_node_id, destination_id)] = {
                    "source_node_id": self.source_node_id,
                    "destination_node_id": destination_id,
                    "latency_ms": None,
                    "packet_loss_percent": None,
                    "bandwidth_mbps": None,
                    "bandwidth_timestamp_utc": None,
                    "bandwidth_status": "UNKNOWN",
                    "timestamp_utc": None,
                    "provenance": None,
                    "telemetry_status": "UNKNOWN",
                }
        for measurement in self.database.list_real_network_measurements():
            pair = (measurement["source_node_id"], measurement["destination_node_id"])
            link = latest.setdefault(
                pair,
                {
                    "source_node_id": pair[0],
                    "destination_node_id": pair[1],
                    "latency_ms": None,
                    "packet_loss_percent": None,
                    "bandwidth_mbps": None,
                    "bandwidth_timestamp_utc": None,
                    "bandwidth_status": "UNKNOWN",
                    "timestamp_utc": None,
                    "provenance": None,
                    "telemetry_status": "UNKNOWN",
                },
            )
            if measurement["latency_ms"] is not None or (
                measurement["packet_loss_percent"] is not None
            ):
                if link["timestamp_utc"] is None or measurement["timestamp_utc"] > link[
                    "timestamp_utc"
                ]:
                    link["latency_ms"] = measurement["latency_ms"]
                    link["packet_loss_percent"] = measurement["packet_loss_percent"]
                    link["timestamp_utc"] = measurement["timestamp_utc"]
                    link["provenance"] = measurement["provenance"]
                    link["telemetry_status"] = measurement["status"]
            if measurement["bandwidth_mbps"] is not None and (
                link.get("bandwidth_timestamp_utc") is None
                or measurement["timestamp_utc"] > link["bandwidth_timestamp_utc"]
            ):
                link["bandwidth_mbps"] = measurement["bandwidth_mbps"]
                link["bandwidth_timestamp_utc"] = measurement["timestamp_utc"]
                link["bandwidth_provenance"] = measurement["provenance"]

        now = datetime.now(timezone.utc)
        links = []
        for pair, link in latest.items():
            if pair[0] not in nodes or pair[1] not in nodes:
                continue
            link["source_name"] = nodes[pair[0]]["name"]
            link["destination_name"] = nodes[pair[1]]["name"]
            link["freshness_threshold_seconds"] = self.freshness_threshold_seconds
            timestamp = link["timestamp_utc"]
            if timestamp is None:
                link["telemetry_status"] = "UNKNOWN"
            else:
                try:
                    age = (now - datetime.fromisoformat(timestamp)).total_seconds()
                except (TypeError, ValueError):
                    age = math.inf
                if age > self.freshness_threshold_seconds:
                    link["telemetry_status"] = "STALE"
            bandwidth_timestamp = link["bandwidth_timestamp_utc"]
            if bandwidth_timestamp is not None:
                try:
                    bandwidth_age = (
                        now - datetime.fromisoformat(bandwidth_timestamp)
                    ).total_seconds()
                except (TypeError, ValueError):
                    bandwidth_age = math.inf
                link["bandwidth_status"] = (
                    "LIVE"
                    if bandwidth_age <= self.freshness_threshold_seconds
                    else "STALE"
                )
            link["source_mode"] = "real"
            links.append(link)
        links.sort(
            key=lambda link: (
                link["source_name"].casefold(),
                link["destination_name"].casefold(),
            )
        )
        return {
            "source_mode": "real",
            "probe_source_node_id": self.source_node_id,
            "freshness_threshold_seconds": self.freshness_threshold_seconds,
            "links": links,
        }

    def test_connectivity(
        self,
        source_node_id: str,
        destination_node_id: str,
        *,
        count: int = 4,
        timeout_ms: int = 1000,
    ) -> dict[str, Any]:
        source, destination, target = self._resolve_pair(
            source_node_id, destination_node_id
        )
        if not 1 <= count <= 10:
            raise ProviderError("network_monitor", "count must be between 1 and 10.", 400)
        if not 100 <= timeout_ms <= 3000:
            raise ProviderError(
                "network_monitor", "timeout_ms must be between 100 and 3000.", 400
            )

        command = ["ping"]
        if self.platform_name == "win32":
            command.extend(["-n", str(count), "-w", str(timeout_ms)])
        else:
            command.extend(["-n", "-c", str(count), "-W", str(max(1, math.ceil(timeout_ms / 1000)))])
        command.append(target)
        try:
            result = self.command_runner(
                command,
                capture_output=True,
                text=True,
                timeout=(count * timeout_ms / 1000) + 5,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ProviderError(
                "network_monitor",
                "The system ping utility is unavailable on the FogFlow host.",
                503,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProviderError(
                "network_monitor", "The connectivity probe timed out.", 504
            ) from exc
        output = f"{result.stdout or ''}\n{result.stderr or ''}"
        sent, received, latency = self._parse_ping(output, self.platform_name)
        if sent is None or received is None:
            raise ProviderError(
                "network_monitor",
                "Could not parse the system ping result; no measurement was stored.",
                502,
            )
        unreachable_count = len(
            re.findall(r"destination .{0,30}unreachable", output, re.IGNORECASE)
        )
        if unreachable_count:
            received = max(0, received - unreachable_count)
            if received == 0:
                latency = None
        packet_loss = ((sent - received) / sent) * 100 if sent else None
        status = "LIVE" if received > 0 else "OFFLINE"
        timestamp = datetime.now(timezone.utc).isoformat()
        measurement = {
            "source_node_id": source["node_id"],
            "destination_node_id": destination["node_id"],
            "latency_ms": latency,
            "packet_loss_percent": packet_loss,
            "bandwidth_mbps": None,
            "timestamp_utc": timestamp,
            "provenance": f"{self._platform_label()}_ping",
            "status": status,
            "source_mode": "real",
        }
        saved = self.database.save_real_network_measurement(measurement)
        return {"measurement": saved, "source_mode": "real"}

    def run_bandwidth_test(
        self,
        source_node_id: str,
        destination_node_id: str,
        *,
        duration_seconds: int = 5,
    ) -> dict[str, Any]:
        source, destination, target = self._resolve_pair(
            source_node_id, destination_node_id
        )
        if not 1 <= duration_seconds <= 10:
            raise ProviderError(
                "network_monitor",
                "duration_seconds must be between 1 and 10.",
                400,
            )
        command = [
            self.iperf3_path,
            "--client",
            target,
            "--time",
            str(duration_seconds),
            "--json",
        ]
        try:
            result = self.command_runner(
                command,
                capture_output=True,
                text=True,
                timeout=duration_seconds + 10,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ProviderError(
                "network_monitor",
                "iperf3 is not installed or IPERF3_PATH is invalid.",
                503,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("network_monitor", "iperf3 test timed out.", 504) from exc
        if result.returncode != 0:
            detail = (result.stderr or "").strip()
            message = "iperf3 could not connect to the destination server."
            if detail:
                message += f" {detail[:300]}"
            raise ProviderError("network_monitor", message, 502)
        try:
            payload = json.loads(result.stdout)
            end = payload["end"]
            summary = end.get("sum_received") or end["sum_sent"]
            bits_per_second = float(summary["bits_per_second"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ProviderError(
                "network_monitor",
                "iperf3 returned invalid JSON or no bandwidth sample.",
                502,
            ) from exc
        if not math.isfinite(bits_per_second) or bits_per_second < 0:
            raise ProviderError(
                "network_monitor", "iperf3 returned an invalid bandwidth sample.", 502
            )
        measurement = {
            "source_node_id": source["node_id"],
            "destination_node_id": destination["node_id"],
            "latency_ms": None,
            "packet_loss_percent": None,
            "bandwidth_mbps": bits_per_second / 1_000_000,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "provenance": "iperf3_client",
            "status": "UNKNOWN",
            "source_mode": "real",
        }
        saved = self.database.save_real_network_measurement(measurement)
        return {"measurement": saved, "source_mode": "real"}

    def list_interface_traffic(self) -> dict[str, Any]:
        nodes = self.database.list_real_compute_nodes()
        local_psutil_node = next(
            (
                node
                for node in nodes
                if node["metrics_provider"] == "windows_psutil"
            ),
            None,
        )
        source_node = (
            self._node(self.source_node_id)
            if self.platform_name == "win32" and self.source_node_id
            else None
        )
        if local_psutil_node is not None:
            interfaces = self.database.list_real_network_interfaces(
                local_psutil_node["node_id"]
            )
            for interface in interfaces:
                interface["telemetry_status"] = self._freshness_status(
                    interface["sampled_at"]
                )
            provenance = "windows_psutil"
        elif source_node and source_node["exporter_type"] == "windows_exporter":
            interfaces = self.database.list_real_network_interfaces(
                source_node["node_id"]
            )
            for interface in interfaces:
                interface["telemetry_status"] = self._freshness_status(
                    interface["sampled_at"]
                )
            provenance = "windows_exporter"
        else:
            interfaces = []
            for node in self.infrastructure.list_nodes()["nodes"]:
                interfaces.append(
                    {
                        "node_id": node["node_id"],
                        "node_name": node["name"],
                        "interface": "aggregate",
                        "bytes_received": None,
                        "bytes_sent": None,
                        "packets_received": None,
                        "packets_sent": None,
                        "bytes_received_per_second": node[
                            "network_receive_bytes_per_second"
                        ],
                        "bytes_sent_per_second": node[
                            "network_transmit_bytes_per_second"
                        ],
                        "sampled_at": node["sampled_at"],
                        "provenance": (
                            "node_exporter"
                            if node["exporter_type"] == "node_exporter"
                            else "windows_exporter"
                        ),
                        "telemetry_status": node["telemetry_status"],
                        "source_mode": "real",
                    }
                )
            provenance = "prometheus"
        return {
            "source_mode": "real",
            "provenance": provenance,
            "interfaces": interfaces,
        }

    def refresh_interface_traffic(self) -> dict[str, Any]:
        if (
            self.platform_name == "win32"
            and self.infrastructure.local_psutil_provider is not None
        ):
            refreshed = self.infrastructure.refresh_local_windows_node()
            return {
                **self.list_interface_traffic(),
                "refreshed_at": refreshed["refreshed_at"],
            }
        if self.platform_name != "win32":
            refreshed = self.infrastructure.refresh_metrics()
            return {
                **self.list_interface_traffic(),
                "refreshed_at": refreshed["refreshed_at"],
            }
        if not self.source_node_id:
            raise ProviderError(
                "network_monitor",
                "No local Windows psutil provider is available for interface sampling.",
                503,
            )
        node = self._node(self.source_node_id)
        if (
            node["metrics_provider"] != "windows_psutil"
            and node["exporter_type"] != "windows_exporter"
        ):
            raise ProviderError(
                "network_monitor",
                "The configured local probe source must use Windows psutil or Windows Exporter for interface sampling.",
                400,
            )
        try:
            counters = psutil.net_io_counters(pernic=True)
        except psutil.Error as exc:
            raise ProviderError(
                "network_monitor",
                f"psutil could not collect interface counters: {exc}.",
                502,
            ) from exc
        if not counters:
            raise ProviderError(
                "network_monitor", "psutil returned no network interface counters.", 502
            )
        now = datetime.now(timezone.utc).isoformat()
        previous = {
            item["interface"]: item
            for item in self.database.list_real_network_interfaces(node["node_id"])
        }
        samples = []
        for name, counter in counters.items():
            prior = previous.get(name)
            elapsed = None
            received_rate = None
            sent_rate = None
            if prior:
                try:
                    elapsed = (
                        datetime.fromisoformat(now)
                        - datetime.fromisoformat(prior["sampled_at"])
                    ).total_seconds()
                except ValueError:
                    elapsed = None
                if (
                    elapsed
                    and 0 < elapsed <= self.freshness_threshold_seconds
                ):
                    if counter.bytes_recv >= prior["bytes_received"]:
                        received_rate = (
                            counter.bytes_recv - prior["bytes_received"]
                        ) / elapsed
                    if counter.bytes_sent >= prior["bytes_sent"]:
                        sent_rate = (
                            counter.bytes_sent - prior["bytes_sent"]
                        ) / elapsed
            samples.append(
                {
                    "node_id": node["node_id"],
                    "node_name": node["name"],
                    "interface": name,
                    "bytes_received": counter.bytes_recv,
                    "bytes_sent": counter.bytes_sent,
                    "packets_received": counter.packets_recv,
                    "packets_sent": counter.packets_sent,
                    "bytes_received_per_second": received_rate,
                    "bytes_sent_per_second": sent_rate,
                    "sampled_at": now,
                    "provenance": "windows_psutil",
                    "source_mode": "real",
                }
            )
        self.database.save_real_network_interfaces(samples)
        return self.list_interface_traffic()

    def _resolve_pair(
        self, source_node_id: str, destination_node_id: str
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        if not self.configured:
            raise ProviderError(
                "network_monitor",
                "Network probes are not configured. Set NETWORK_PROBE_SOURCE_NODE_ID to a registered node running on the FogFlow host.",
                503,
            )
        if source_node_id != self.source_node_id:
            raise ProviderError(
                "network_monitor",
                "The probe source must be the configured FogFlow host node.",
                400,
            )
        if source_node_id == destination_node_id:
            raise ProviderError(
                "network_monitor", "Source and destination nodes must be different.", 400
            )
        source = self._node(source_node_id)
        destination = self._node(destination_node_id)
        target = self._target_host(destination["node_exporter_instance"])
        return source, destination, target

    def _node(self, node_id: str) -> dict[str, Any]:
        for node in self.database.list_real_compute_nodes():
            if node["node_id"] == node_id:
                return node
        raise ProviderError(
            "network_monitor", f"Registered node {node_id!r} was not found.", 404
        )

    @staticmethod
    def _target_host(instance: str) -> str:
        try:
            parsed = urlsplit(f"//{instance}")
            host = parsed.hostname
        except ValueError as exc:
            raise ProviderError(
                "network_monitor", "The destination exporter instance is invalid.", 400
            ) from exc
        if (
            not host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ProviderError(
                "network_monitor", "The destination exporter instance has no valid host.", 400
            )
        try:
            ipaddress.ip_address(host)
        except ValueError:
            labels = host.rstrip(".").split(".")
            if not labels or any(
                not re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",
                    label,
                )
                for label in labels
            ):
                raise ProviderError(
                    "network_monitor",
                    "The destination exporter instance has no valid host.",
                    400,
                )
        return host

    @staticmethod
    def _parse_ping(
        output: str, platform_name: str
    ) -> tuple[int | None, int | None, float | None]:
        if platform_name == "win32":
            summary = re.search(
                r"Packets:\s*Sent\s*=\s*(\d+),\s*Received\s*=\s*(\d+),\s*Lost\s*=\s*(\d+)",
                output,
                re.IGNORECASE,
            )
            average = re.search(r"Average\s*=\s*([\d.]+)\s*ms", output, re.IGNORECASE)
            if not summary:
                return None, None, None
            sent, received = int(summary.group(1)), int(summary.group(2))
        else:
            summary = re.search(
                r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets )?received",
                output,
                re.IGNORECASE,
            )
            average = re.search(
                r"(?:rtt|round-trip)[^=]*=\s*[\d.]+/([\d.]+)/",
                output,
                re.IGNORECASE,
            )
            if not summary:
                return None, None, None
            sent, received = int(summary.group(1)), int(summary.group(2))
        latency = float(average.group(1)) if average else None
        return sent, received, latency

    def _freshness_status(self, timestamp: str) -> str:
        try:
            age = (
                datetime.now(timezone.utc) - datetime.fromisoformat(timestamp)
            ).total_seconds()
        except (TypeError, ValueError):
            return "UNKNOWN"
        return "LIVE" if age <= self.freshness_threshold_seconds else "STALE"

    def _platform_label(self) -> str:
        return "windows" if self.platform_name == "win32" else "linux"
