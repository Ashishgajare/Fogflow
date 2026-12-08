import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import create_app
from infrastructure import WindowsPsutilMetricsProvider
from mode_manager import OperatingMode


class RealNetworkMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "network.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": None,
                "OPENAQ_LATITUDE": None,
                "OPENAQ_LONGITUDE": None,
                "MQTT_HOST": None,
                "PROMETHEUS_URL": "http://prometheus.test",
                "NETWORK_PROBE_SOURCE_NODE_ID": "source",
            }
        )
        self.client = self.app.test_client()
        self.database = self.app.extensions["fogflow_database"]
        self.monitor = self.app.extensions["fogflow_network_monitor"]
        self._register_node(
            "source", "Probe host", "192.0.2.10:9182", "windows_exporter"
        )
        self._register_node(
            "destination", "Remote host", "192.0.2.11:9100", "node_exporter"
        )
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})

    def tearDown(self):
        self.temp_dir.cleanup()

    def _register_node(self, node_id, name, instance, exporter_type):
        return self.app.extensions["fogflow_infrastructure"].register_node(
            {
                "node_id": node_id,
                "name": name,
                "node_type": "physical",
                "node_exporter_instance": instance,
                "exporter_type": exporter_type,
            }
        )

    def test_explicit_connectivity_probe_persists_real_latency_and_loss(self):
        self.monitor.platform_name = "win32"
        self.monitor.command_runner = Mock(
            return_value=SimpleNamespace(
                returncode=0,
                stdout=(
                    "Packets: Sent = 4, Received = 3, Lost = 1 (25% loss)\n"
                    "Average = 12ms"
                ),
                stderr="",
            )
        )

        response = self.client.post(
            "/api/real/network/links/test",
            json={
                "source_node_id": "source",
                "destination_node_id": "destination",
            },
        )

        self.assertEqual(response.status_code, 200)
        measurement = response.get_json()["measurement"]
        self.assertEqual(measurement["latency_ms"], 12)
        self.assertEqual(measurement["packet_loss_percent"], 25)
        self.assertEqual(measurement["provenance"], "windows_ping")
        self.assertEqual(measurement["source_mode"], "real")
        self.assertEqual(
            self.monitor.command_runner.call_args.args[0][-1], "192.0.2.11"
        )
        links = self.client.get("/api/real/network/links").get_json()["links"]
        self.assertEqual(links[0]["telemetry_status"], "LIVE")

    def test_unreachable_and_stale_links_keep_missing_values_explicit(self):
        self.monitor.platform_name = "win32"
        self.monitor.command_runner = Mock(
            return_value=SimpleNamespace(
                returncode=1,
                stdout=(
                    ("Destination host unreachable.\n" * 4)
                    + "Packets: Sent = 4, Received = 4, Lost = 0 (0% loss)"
                ),
                stderr="",
            )
        )
        offline = self.monitor.test_connectivity("source", "destination")[
            "measurement"
        ]
        self.assertEqual(offline["status"], "OFFLINE")
        self.assertIsNone(offline["latency_ms"])
        self.assertEqual(offline["packet_loss_percent"], 100)

        self._register_node(
            "stale-destination",
            "Stale destination",
            "192.0.2.13:9100",
            "node_exporter",
        )
        old = dict(offline)
        old["destination_node_id"] = "stale-destination"
        old["timestamp_utc"] = (
            datetime.now(timezone.utc) - timedelta(seconds=600)
        ).isoformat()
        self.database.save_real_network_measurement(old)
        links = self.client.get("/api/real/network/links").get_json()["links"]
        link = next(row for row in links if row["destination_node_id"] == "stale-destination")
        self.assertEqual(link["telemetry_status"], "STALE")
        self.assertIsNone(link["latency_ms"])
        self.assertIsNone(link["bandwidth_mbps"])

    def test_bandwidth_test_is_explicit_bounded_and_persists_iperf3_result(self):
        self.monitor.command_runner = Mock(
            return_value=SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    {"end": {"sum_received": {"bits_per_second": 2_500_000}}}
                ),
                stderr="",
            )
        )

        unknown_links = self.client.get("/api/real/network/links").get_json()["links"]
        self.assertEqual(len(unknown_links), 1)
        self.assertEqual(unknown_links[0]["telemetry_status"], "UNKNOWN")
        self.monitor.command_runner.assert_not_called()
        response = self.client.post(
            "/api/real/network/bandwidth-test",
            json={
                "source_node_id": "source",
                "destination_node_id": "destination",
                "duration_seconds": 3,
            },
        )

        self.assertEqual(response.status_code, 200)
        measurement = response.get_json()["measurement"]
        self.assertEqual(measurement["bandwidth_mbps"], 2.5)
        self.assertEqual(measurement["provenance"], "iperf3_client")
        self.assertIsNone(measurement["latency_ms"])
        command = self.monitor.command_runner.call_args.args[0]
        self.assertIn("--time", command)
        self.assertIn("3", command)
        self.assertIn("192.0.2.11", command)

    def test_missing_utilities_and_invalid_pairs_do_not_create_samples(self):
        self.monitor.command_runner = Mock(side_effect=FileNotFoundError())
        response = self.client.post(
            "/api/real/network/links/test",
            json={
                "source_node_id": "source",
                "destination_node_id": "destination",
            },
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.database.list_real_network_measurements(), [])

        invalid = self.client.post(
            "/api/real/network/bandwidth-test",
            json={
                "source_node_id": "source",
                "destination_node_id": "destination",
                "duration_seconds": 11,
            },
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.database.list_real_network_measurements(), [])

    def test_registered_destination_is_validated_before_os_command(self):
        self._register_node(
            "invalid-host",
            "Invalid host",
            "-unexpected-option:9100",
            "node_exporter",
        )
        self.monitor.command_runner = Mock()

        response = self.client.post(
            "/api/real/network/links/test",
            json={
                "source_node_id": "source",
                "destination_node_id": "invalid-host",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.monitor.command_runner.assert_not_called()
        self.assertEqual(self.database.list_real_network_measurements(), [])

    def test_demo_mode_blocks_network_endpoints(self):
        self.client.put("/api/mode", json={"mode": OperatingMode.DEMO.value})
        self.assertEqual(self.client.get("/api/real/network/links").status_code, 409)
        self.assertEqual(
            self.client.post(
                "/api/real/network/links/test",
                json={
                    "source_node_id": "source",
                    "destination_node_id": "destination",
                },
            ).status_code,
            409,
        )

    def test_windows_interface_counters_use_psutil_and_real_provenance(self):
        self.monitor.platform_name = "win32"
        self.app.extensions[
            "fogflow_infrastructure"
        ].local_psutil_provider = None
        old_sample_time = (
            datetime.now(timezone.utc) - timedelta(seconds=10)
        ).isoformat()
        self.database.save_real_network_interfaces(
            [
                {
                    "node_id": "source",
                    "interface": "Ethernet",
                    "bytes_received": 1000,
                    "bytes_sent": 2000,
                    "packets_received": 10,
                    "packets_sent": 20,
                    "bytes_received_per_second": None,
                    "bytes_sent_per_second": None,
                    "sampled_at": old_sample_time,
                    "provenance": "windows_psutil",
                    "source_mode": "real",
                }
            ]
        )
        counters = {
            "Ethernet": SimpleNamespace(
                bytes_recv=6000,
                bytes_sent=7000,
                packets_recv=60,
                packets_sent=70,
            )
        }
        with patch("network_monitor.psutil.net_io_counters", return_value=counters):
            result = self.monitor.refresh_interface_traffic()

        interface = result["interfaces"][0]
        self.assertEqual(interface["provenance"], "windows_psutil")
        self.assertEqual(interface["bytes_received"], 6000)
        self.assertEqual(interface["bytes_sent"], 7000)
        self.assertEqual(interface["packets_received"], 60)
        self.assertEqual(interface["packets_sent"], 70)
        self.assertIsNotNone(interface["bytes_received_per_second"])
        self.assertEqual(interface["source_mode"], "real")

    def test_local_psutil_refresh_needs_no_prometheus_or_probe_source(self):
        self.monitor.platform_name = "win32"
        self.monitor.source_node_id = None
        self.app.extensions["fogflow_infrastructure"].prometheus.base_url = None
        local_node = self.app.extensions[
            "fogflow_infrastructure"
        ].register_local_windows_node()
        previous_time = (
            datetime.now(timezone.utc) - timedelta(seconds=10)
        ).isoformat()
        self.database.save_real_network_interfaces(
            [
                {
                    "node_id": local_node["node_id"],
                    "interface": "Ethernet",
                    "bytes_received": 1000,
                    "bytes_sent": 2000,
                    "packets_received": 10,
                    "packets_sent": 20,
                    "bytes_received_per_second": None,
                    "bytes_sent_per_second": None,
                    "sampled_at": previous_time,
                    "provenance": "windows_psutil",
                    "source_mode": "real",
                }
            ]
        )
        counters = {
            "Ethernet": SimpleNamespace(
                bytes_recv=6000,
                bytes_sent=7000,
                packets_recv=60,
                packets_sent=70,
            )
        }
        memory = SimpleNamespace(total=16_000, available=8_000, percent=50.0)
        disk = SimpleNamespace(total=100_000, free=40_000, percent=60.0)
        with (
            patch("infrastructure.psutil.cpu_percent", return_value=20.0),
            patch("infrastructure.psutil.cpu_count", return_value=8),
            patch("infrastructure.psutil.virtual_memory", return_value=memory),
            patch("infrastructure.psutil.disk_usage", return_value=disk),
            patch("infrastructure.psutil.net_io_counters", return_value=counters),
        ):
            response = self.client.post("/api/real/network/interfaces/refresh")

        self.assertEqual(response.status_code, 200)
        interface = response.get_json()["interfaces"][0]
        self.assertEqual(interface["node_id"], local_node["node_id"])
        self.assertEqual(interface["interface"], "Ethernet")
        self.assertEqual(interface["bytes_received"], 6000)
        self.assertEqual(interface["bytes_sent"], 7000)
        self.assertEqual(interface["packets_received"], 60)
        self.assertEqual(interface["packets_sent"], 70)
        self.assertGreater(interface["bytes_received_per_second"], 0)
        self.assertGreater(interface["bytes_sent_per_second"], 0)
        self.assertEqual(interface["provenance"], "windows_psutil")
        self.assertEqual(interface["source_mode"], "real")

    def test_local_psutil_interface_endpoints_are_accessible_without_operator_auth(self):
        self.monitor.platform_name = "win32"
        self.monitor.source_node_id = None
        infrastructure = self.app.extensions["fogflow_infrastructure"]
        infrastructure.local_psutil_provider = WindowsPsutilMetricsProvider(
            self.database, disk_path="C:\\"
        )
        counters = {
            "Ethernet": SimpleNamespace(
                bytes_recv=6000,
                bytes_sent=7000,
                packets_recv=60,
                packets_sent=70,
            )
        }
        memory = SimpleNamespace(total=16_000, available=8_000, percent=50.0)
        disk = SimpleNamespace(total=100_000, free=40_000, percent=60.0)
        local_headers = {
            "Origin": "http://127.0.0.1:5173",
        }
        with (
            patch("infrastructure.psutil.cpu_percent", return_value=20.0),
            patch("infrastructure.psutil.cpu_count", return_value=8),
            patch("infrastructure.psutil.virtual_memory", return_value=memory),
            patch("infrastructure.psutil.disk_usage", return_value=disk),
            patch("infrastructure.psutil.net_io_counters", return_value=counters),
        ):
            refreshed = self.client.post(
                "/api/real/network/interfaces/refresh",
                headers=local_headers,
            )
        self.assertEqual(refreshed.status_code, 200)
        sample = refreshed.get_json()["interfaces"][0]
        self.assertEqual(sample["interface"], "Ethernet")
        self.assertEqual(sample["bytes_received"], 6000)
        self.assertEqual(sample["bytes_sent"], 7000)
        self.assertEqual(sample["source_mode"], "real")
        self.assertEqual(sample["provenance"], "windows_psutil")

        listed = self.client.get(
            "/api/real/network/interfaces",
            headers=local_headers,
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.get_json()["interfaces"], refreshed.get_json()["interfaces"])

        remote = self.client.get(
            "/api/real/network/interfaces",
            headers=local_headers,
            environ_overrides={"REMOTE_ADDR": "192.0.2.10"},
        )
        self.assertEqual(remote.status_code, 200)

        infrastructure.local_psutil_provider = None
        still_accessible = self.client.get(
            "/api/real/network/interfaces",
        )
        self.assertEqual(still_accessible.status_code, 200)

    def test_linux_interface_traffic_uses_stored_node_exporter_metrics(self):
        self._register_node(
            "linux",
            "Linux host",
            "192.0.2.12:9100",
            "node_exporter",
        )
        self.database.save_real_compute_node_metrics(
            [
                {
                    "node_id": "linux",
                    "node_available": 1,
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
                    "network_receive_bytes_per_second": 300,
                    "network_transmit_bytes_per_second": 150,
                    "container_cpu_cores": None,
                    "container_memory_bytes": None,
                    "container_count": None,
                    "sampled_at": datetime.now(timezone.utc).isoformat(),
                    "refreshed_at": datetime.now(timezone.utc).isoformat(),
                    "source_mode": "real",
                }
            ]
        )

        self.monitor.platform_name = "linux"
        result = self.monitor.list_interface_traffic()
        linux = next(row for row in result["interfaces"] if row["node_id"] == "linux")
        self.assertEqual(result["provenance"], "prometheus")
        self.assertEqual(linux["provenance"], "node_exporter")
        self.assertEqual(linux["bytes_received_per_second"], 300)
        self.assertEqual(linux["bytes_sent_per_second"], 150)


if __name__ == "__main__":
    unittest.main()
