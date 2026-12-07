import json
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import create_app
from infrastructure import (
    PrometheusClient,
    RealInfrastructureProvider,
    WindowsPsutilMetricsProvider,
)
from mode_manager import OperatingMode
from real_world import ProviderError
from simulation.database import SimulationDatabase


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return self.payload


class PrometheusClientTests(unittest.TestCase):
    def test_query_posts_promql_and_uses_optional_bearer_auth(self):
        requests = []

        def opener(request, timeout):
            requests.append((request, timeout))
            return FakeResponse(
                {
                    "status": "success",
                    "data": {"resultType": "vector", "result": []},
                }
            )

        client = PrometheusClient(
            "http://prometheus.example/",
            bearer_token="secret-token",
            opener=opener,
        )

        self.assertEqual(client.query("up"), [])
        request, timeout = requests[0]
        self.assertEqual(request.full_url, "http://prometheus.example/api/v1/query")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(
            urllib.parse.parse_qs(request.data.decode("ascii")),
            {"query": ["up"]},
        )
        self.assertEqual(
            request.get_header("Authorization"), "Bearer " + "secret" + "-token"
        )
        self.assertEqual(timeout, 10.0)

    def test_invalid_prometheus_url_and_api_errors_are_explicit(self):
        with self.assertRaisesRegex(ValueError, "HTTP or HTTPS"):
            PrometheusClient("file:///tmp/prometheus")

        def unauthorized(request, timeout):
            raise urllib.error.HTTPError(
                request.full_url, 401, "unauthorized", {}, None
            )

        with self.assertRaisesRegex(ProviderError, "authentication failed"):
            PrometheusClient("http://prometheus.test", opener=unauthorized).query("up")


class RealInfrastructureTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = SimulationDatabase(
            str(Path(self.temp_dir.name) / "infrastructure.sqlite3")
        )
        self.provider = RealInfrastructureProvider(
            self.database,
            PrometheusClient("http://prometheus.test"),
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _register_node(self):
        return self.provider.register_node(
            {
                "node_id": "physical-1",
                "name": "Lab server",
                "node_type": "physical",
                "exporter_type": "node_exporter",
                "node_exporter_instance": "10.0.0.8:9100",
                "cadvisor_instance": "10.0.0.8:8080",
            }
        )

    def test_registration_validates_node_and_requires_unique_instances(self):
        registered = self._register_node()
        self.assertEqual(registered["source_mode"], "real")
        self.assertEqual(registered["node_type"], "physical")
        self.assertIsNone(registered["cpu_utilization_percent"])
        with self.assertRaisesRegex(ProviderError, "unique"):
            self.provider.register_node(
                {
                    "node_id": "cloud-1",
                    "name": "Cloud VM",
                    "node_type": "cloud",
                    "node_exporter_instance": "10.0.0.8:9100",
                }
            )
        with self.assertRaisesRegex(ProviderError, "node_type"):
            self.provider.register_node(
                {
                    "node_id": "bad",
                    "name": "Invalid",
                    "node_type": "demo",
                    "node_exporter_instance": "10.0.0.9:9100",
                }
            )

    def test_refresh_maps_actual_prometheus_samples_and_persists_them(self):
        self._register_node()
        samples = {
            "cpu_utilization_percent": ("10.0.0.8:9100", "23.5"),
            "cpu_cores": ("10.0.0.8:9100", "4"),
            "memory_total_bytes": ("10.0.0.8:9100", "1600"),
            "memory_available_bytes": ("10.0.0.8:9100", "400"),
            "disk_total_bytes": ("10.0.0.8:9100", "1000"),
            "disk_available_bytes": ("10.0.0.8:9100", "250"),
            "network_receive_bytes_per_second": ("10.0.0.8:9100", "120"),
            "network_transmit_bytes_per_second": ("10.0.0.8:9100", "45"),
            "node_available": ("10.0.0.8:9100", "1"),
            "cadvisor_available": ("10.0.0.8:8080", "0"),
            "container_count": ("10.0.0.8:8080", "2"),
            "container_cpu_cores": ("10.0.0.8:8080", "0.75"),
            "container_memory_bytes": ("10.0.0.8:8080", "300"),
        }

        def query(expression):
            if "node_cpu_seconds_total" in expression and "rate(" in expression:
                name = "cpu_utilization_percent"
            elif "count by (instance) (node_cpu_seconds_total" in expression:
                name = "cpu_cores"
            elif expression.startswith("node_memory_MemTotal_bytes"):
                name = "memory_total_bytes"
            elif expression.startswith("node_memory_MemAvailable_bytes"):
                name = "memory_available_bytes"
            elif "node_filesystem_size_bytes" in expression:
                name = "disk_total_bytes"
            elif "node_filesystem_avail_bytes" in expression:
                name = "disk_available_bytes"
            elif "node_network_receive_bytes_total" in expression:
                name = "network_receive_bytes_per_second"
            elif "node_network_transmit_bytes_total" in expression:
                name = "network_transmit_bytes_per_second"
            elif 'job="node_exporter"' in expression:
                name = "node_available"
            elif 'job="cadvisor"' in expression and "container_last_seen" in expression:
                name = "container_count"
            elif "container_cpu_usage_seconds_total" in expression:
                name = "container_cpu_cores"
            elif "container_memory_working_set_bytes" in expression:
                name = "container_memory_bytes"
            elif 'job="cadvisor"' in expression:
                name = "cadvisor_available"
            else:
                self.fail(f"Unexpected Prometheus query: {expression}")
            instance, value = samples[name]
            return [
                {
                    "metric": {"instance": instance},
                    "value": [datetime.now(timezone.utc).timestamp(), value],
                }
            ]

        self.provider.prometheus.query = Mock(side_effect=query)

        response = self.provider.refresh_metrics()

        self.assertEqual(response["source_mode"], "real")
        node = response["nodes"][0]
        self.assertEqual(node["node_available"], True)
        self.assertEqual(node["cadvisor_available"], False)
        self.assertEqual(node["cpu_utilization_percent"], 23.5)
        self.assertEqual(node["cpu_cores"], 4)
        self.assertEqual(node["memory_used_bytes"], 1200)
        self.assertEqual(node["memory_utilization_percent"], 75)
        self.assertEqual(node["disk_used_bytes"], 750)
        self.assertEqual(node["disk_utilization_percent"], 75)
        self.assertEqual(node["network_receive_bytes_per_second"], 120)
        self.assertEqual(node["network_transmit_bytes_per_second"], 45)
        self.assertEqual(node["telemetry_status"], "LIVE")
        self.assertEqual(node["last_successful_collection_at"], response["refreshed_at"])
        self.assertEqual(node["container_count"], 2)
        self.assertEqual(node["container_cpu_cores"], 0.75)
        self.assertEqual(node["container_memory_bytes"], 300)
        self.assertIsNotNone(node["sampled_at"])
        self.assertEqual(self.provider.status()["integrations"]["prometheus"], "connected")
        self.assertEqual(
            self.provider.status()["integrations"]["cadvisor"], "disconnected"
        )
        self.assertEqual(self.provider.prometheus.query.call_count, 13)
        restarted_provider = RealInfrastructureProvider(
            self.database,
            PrometheusClient("http://prometheus.test"),
        )
        self.assertEqual(
            restarted_provider.status()["last_metrics_refresh_at"],
            response["refreshed_at"],
        )

    def test_windows_exporter_queries_windows_metric_families(self):
        self.provider.register_node(
            {
                "node_id": "windows-1",
                "name": "Windows workstation",
                "node_type": "physical",
                "exporter_type": "windows_exporter",
                "node_exporter_instance": "10.0.0.20:9182",
            }
        )
        metric_names = {
            "windows_cpu_time_seconds_total": "cpu_utilization_percent",
            "windows_cpu_logical_processor": "cpu_cores",
            "windows_memory_physical_total_bytes": "memory_total_bytes",
            "windows_memory_available_bytes": "memory_available_bytes",
            "windows_logical_disk_size_bytes": "disk_total_bytes",
            "windows_logical_disk_free_bytes": "disk_available_bytes",
            "windows_net_bytes_received_total": "network_receive_bytes_per_second",
            "windows_net_bytes_sent_total": "network_transmit_bytes_per_second",
            'job="windows_exporter"': "node_available",
        }
        values = {
            "cpu_utilization_percent": "21",
            "cpu_cores": "8",
            "memory_total_bytes": "16000",
            "memory_available_bytes": "6000",
            "disk_total_bytes": "50000",
            "disk_available_bytes": "10000",
            "network_receive_bytes_per_second": "150",
            "network_transmit_bytes_per_second": "70",
            "node_available": "1",
        }
        expressions = []

        def query(expression):
            expressions.append(expression)
            metric_name = next(name for name in metric_names if name in expression)
            metric_key = metric_names[metric_name]
            return [
                {
                    "metric": {"instance": "10.0.0.20:9182"},
                    "value": [
                        datetime.now(timezone.utc).timestamp(),
                        values[metric_key],
                    ],
                }
            ]

        self.provider.prometheus.query = Mock(side_effect=query)
        result = self.provider.refresh_metrics()

        node = result["nodes"][0]
        self.assertEqual(node["exporter_type"], "windows_exporter")
        self.assertEqual(node["telemetry_status"], "LIVE")
        self.assertEqual(node["cpu_utilization_percent"], 21)
        self.assertEqual(node["memory_total_bytes"], 16000)
        self.assertEqual(node["memory_available_bytes"], 6000)
        self.assertEqual(node["disk_total_bytes"], 50000)
        self.assertEqual(node["network_receive_bytes_per_second"], 150)
        self.assertEqual(node["network_transmit_bytes_per_second"], 70)
        self.assertTrue(all("node_cpu_seconds_total" not in q for q in expressions))
        self.assertTrue(
            all(
                "windows_" in q or 'job="windows_exporter"' in q
                for q in expressions
            )
        )
        self.assertEqual(len(expressions), 9)

    def test_local_windows_psutil_maps_real_metrics_and_network_counters_without_prometheus(
        self,
    ):
        local_psutil = WindowsPsutilMetricsProvider(
            self.database, disk_path="C:\\"
        )
        provider = RealInfrastructureProvider(
            self.database,
            PrometheusClient(None),
            local_psutil_provider=local_psutil,
        )
        registered = provider.register_local_windows_node(hostname="FogFlow Host")
        self.assertEqual(registered["metrics_provider"], "windows_psutil")
        self.assertEqual(registered["node_id"], "windows-local-FogFlow-Host")

        with (
            patch("infrastructure.psutil.cpu_percent", return_value=23.5),
            patch("infrastructure.psutil.cpu_count", return_value=8),
            patch(
                "infrastructure.psutil.virtual_memory",
                return_value=SimpleNamespace(
                    total=16_000, available=6_000, percent=62.5
                ),
            ),
            patch(
                "infrastructure.psutil.disk_usage",
                return_value=SimpleNamespace(
                    total=50_000, free=20_000, percent=60.0
                ),
            ),
            patch(
                "infrastructure.psutil.net_io_counters",
                return_value={
                    "Ethernet": SimpleNamespace(bytes_recv=1_000, bytes_sent=2_000)
                },
            ),
        ):
            first_refresh = provider.refresh_metrics()

        node = first_refresh["nodes"][0]
        self.assertEqual(node["telemetry_status"], "LIVE")
        self.assertEqual(node["metrics_provenance"], "windows_psutil")
        self.assertEqual(node["cpu_utilization_percent"], 23.5)
        self.assertEqual(node["cpu_cores"], 8)
        self.assertEqual(node["memory_total_bytes"], 16_000)
        self.assertEqual(node["memory_available_bytes"], 6_000)
        self.assertEqual(node["memory_utilization_percent"], 62.5)
        self.assertEqual(node["disk_total_bytes"], 50_000)
        self.assertEqual(node["disk_available_bytes"], 20_000)
        self.assertEqual(node["disk_utilization_percent"], 60.0)
        self.assertIsNone(node["network_receive_bytes_per_second"])
        self.assertTrue(
            any(
                "two counter samples" in warning
                for warning in first_refresh["warnings"]
            )
        )
        interface = self.database.list_real_network_interfaces(node["node_id"])[0]
        self.assertEqual(interface["bytes_received"], 1_000)
        self.assertEqual(interface["bytes_sent"], 2_000)
        self.assertEqual(interface["provenance"], "windows_psutil")

        time.sleep(0.01)
        with (
            patch("infrastructure.psutil.cpu_percent", return_value=24.0),
            patch("infrastructure.psutil.cpu_count", return_value=8),
            patch(
                "infrastructure.psutil.virtual_memory",
                return_value=SimpleNamespace(
                    total=16_000, available=5_000, percent=68.75
                ),
            ),
            patch(
                "infrastructure.psutil.disk_usage",
                return_value=SimpleNamespace(
                    total=50_000, free=19_000, percent=62.0
                ),
            ),
            patch(
                "infrastructure.psutil.net_io_counters",
                return_value={
                    "Ethernet": SimpleNamespace(bytes_recv=2_000, bytes_sent=3_000)
                },
            ),
        ):
            second_refresh = provider.refresh_metrics()
        second_node = second_refresh["nodes"][0]
        self.assertGreater(second_node["network_receive_bytes_per_second"], 0)
        self.assertGreater(second_node["network_transmit_bytes_per_second"], 0)
        self.assertEqual(
            provider.status()["integrations"]["windows_psutil"], "connected"
        )
        self.assertEqual(
            provider.status()["integrations"]["windows_exporter"], "not_configured"
        )
        self.assertEqual(
            provider.status()["integrations"]["prometheus"], "not_configured"
        )

    def test_local_psutil_missing_stale_and_offline_states_are_not_fabricated(self):
        provider = RealInfrastructureProvider(
            self.database,
            PrometheusClient(None),
            local_psutil_provider=WindowsPsutilMetricsProvider(
                self.database, disk_path="C:\\"
            ),
        )
        node = provider.register_local_windows_node(hostname="FogFlow Host")
        self.assertEqual(node["telemetry_status"], "UNKNOWN")

        with patch(
            "infrastructure.psutil.cpu_percent",
            side_effect=PermissionError("access denied"),
        ):
            refreshed = provider.refresh_metrics()
        unavailable = refreshed["nodes"][0]
        self.assertEqual(unavailable["telemetry_status"], "OFFLINE")
        self.assertIsNone(unavailable["cpu_utilization_percent"])
        self.assertTrue(
            any("access denied" in warning for warning in refreshed["warnings"])
        )

        old_sample = (
            datetime.now(timezone.utc) - timedelta(seconds=600)
        ).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                """
                UPDATE real_compute_node_metrics
                SET node_available = 1, refreshed_at = ?, sampled_at = ?
                WHERE node_id = ?
                """,
                (old_sample, old_sample, node["node_id"]),
            )
        self.assertEqual(
            provider.list_nodes()["nodes"][0]["telemetry_status"], "STALE"
        )

    def test_stale_offline_unknown_and_query_failure_are_distinguished(self):
        self._register_node()
        self.provider.prometheus.query = Mock(return_value=[])
        refresh_result = self.provider.refresh_metrics()
        unknown = refresh_result["nodes"][0]
        self.assertEqual(unknown["telemetry_status"], "UNKNOWN")
        self.assertTrue(
            any("No up-series" in warning for warning in unknown["telemetry_warnings"])
        )

        old_collection = (
            datetime.now(timezone.utc) - timedelta(seconds=600)
        ).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                """
                UPDATE real_compute_node_metrics
                SET node_available = 1, refreshed_at = ?, sampled_at = ?
                WHERE node_id = 'physical-1'
                """,
                (old_collection, old_collection),
            )
        stale = self.provider.list_nodes()["nodes"][0]
        self.assertEqual(stale["telemetry_status"], "STALE")
        self.assertEqual(stale["last_successful_collection_at"], old_collection)

        recent_collection = datetime.now(timezone.utc).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                """
                UPDATE real_compute_node_metrics
                SET node_available = 0, refreshed_at = ?, sampled_at = ?
                WHERE node_id = 'physical-1'
                """,
                (recent_collection, recent_collection),
            )
        offline = self.provider.list_nodes()["nodes"][0]
        self.assertEqual(offline["telemetry_status"], "OFFLINE")

        previous_collection = offline["last_successful_collection_at"]
        self.provider.prometheus.query = Mock(
            side_effect=ProviderError(
                "prometheus", "Prometheus request timed out.", 504
            )
        )
        with self.assertRaisesRegex(ProviderError, "timed out"):
            self.provider.refresh_metrics()
        self.assertEqual(
            self.provider.status()["integrations"]["prometheus"], "error"
        )
        preserved = self.provider.list_nodes()["nodes"][0]
        self.assertEqual(
            preserved["last_successful_collection_at"], previous_collection
        )
        self.assertEqual(preserved["telemetry_status"], "OFFLINE")

    def test_missing_prometheus_configuration_never_returns_demo_metrics(self):
        provider = RealInfrastructureProvider(
            self.database,
            PrometheusClient(None),
        )
        with self.assertRaisesRegex(ProviderError, "PROMETHEUS_URL"):
            provider.refresh_metrics()
        self.assertEqual(provider.list_nodes()["nodes"], [])


class InfrastructureSchemaMigrationTests(unittest.TestCase):
    def test_existing_phase3_registry_and_metrics_are_preserved(self):
        temp_dir = tempfile.TemporaryDirectory()
        try:
            path = Path(temp_dir.name) / "previous-phase3.sqlite3"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE real_compute_nodes (
                    node_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    node_type TEXT NOT NULL,
                    node_exporter_instance TEXT NOT NULL UNIQUE,
                    cadvisor_instance TEXT,
                    source_mode TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE real_compute_node_metrics (
                    node_id TEXT PRIMARY KEY REFERENCES real_compute_nodes(node_id),
                    node_available INTEGER,
                    cadvisor_available INTEGER,
                    cpu_utilization_percent REAL,
                    cpu_cores REAL,
                    memory_total_bytes REAL,
                    memory_available_bytes REAL,
                    memory_used_bytes REAL,
                    memory_utilization_percent REAL,
                    disk_total_bytes REAL,
                    disk_available_bytes REAL,
                    disk_used_bytes REAL,
                    disk_utilization_percent REAL,
                    container_cpu_cores REAL,
                    container_memory_bytes REAL,
                    container_count INTEGER,
                    sampled_at TEXT,
                    refreshed_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL
                );
                INSERT INTO real_compute_nodes VALUES (
                    'existing-1', 'Existing node', 'physical',
                    '127.0.0.1:9100', NULL, 'real', '2026-01-01', '2026-01-01'
                );
                INSERT INTO real_compute_node_metrics (
                    node_id, node_available, cpu_utilization_percent,
                    refreshed_at, source_mode
                ) VALUES ('existing-1', 1, 12.5, '2026-01-01', 'real');
                """
            )
            connection.commit()
            connection.close()

            migrated = SimulationDatabase(str(path))
            node = migrated.list_real_compute_nodes()[0]

            self.assertEqual(node["node_id"], "existing-1")
            self.assertEqual(node["exporter_type"], "node_exporter")
            self.assertEqual(node["metrics_provider"], "prometheus")
            self.assertEqual(node["cpu_utilization_percent"], 12.5)
            self.assertIsNone(node["network_receive_bytes_per_second"])
            self.assertIsNone(node["network_transmit_bytes_per_second"])
        finally:
            temp_dir.cleanup()


class RealInfrastructureApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "api.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": None,
                "OPENAQ_LATITUDE": None,
                "OPENAQ_LONGITUDE": None,
                "MQTT_HOST": None,
                "PROMETHEUS_URL": "http://prometheus.test",
                "FOGFLOW_WORKER_ADMIN_TOKEN": "test-admin-token-0123456789abcdef",
            }
        )
        self.client = self.app.test_client()
        self.client.environ_base["HTTP_AUTHORIZATION"] = (
            "Bearer test-admin-token-0123456789abcdef"
        )
        self.app.extensions["fogflow_infrastructure"].prometheus.query = Mock(
            return_value=[]
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_local_windows_node_registration_preserves_demo_mode_isolation(self):
        infrastructure = self.app.extensions["fogflow_infrastructure"]
        infrastructure.local_psutil_provider = WindowsPsutilMetricsProvider(
            self.app.extensions["fogflow_database"]
        )

        rejected_in_demo = self.client.post("/api/real/nodes/local")
        self.assertEqual(rejected_in_demo.status_code, 409)
        self.assertEqual(self.client.get("/api/nodes").status_code, 200)
        self.assertEqual(
            self.app.extensions["fogflow_database"].list_real_compute_nodes(), []
        )

        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        unauthorized = self.client.post(
            "/api/real/nodes/local",
            headers={"Authorization": ""},
        )
        self.assertEqual(unauthorized.status_code, 401)
        registered = self.client.post("/api/real/nodes/local")
        self.assertEqual(registered.status_code, 201)
        body = registered.get_json()
        self.assertEqual(body["node"]["metrics_provider"], "windows_psutil")
        self.assertEqual(
            body["probe_source_node_id"], body["node"]["node_id"]
        )
        self.assertEqual(self.client.get("/api/nodes").status_code, 409)
        self.assertEqual(
            self.client.get("/api/real/nodes").get_json()["nodes"][0][
                "metrics_provenance"
            ],
            "windows_psutil",
        )
        status = self.client.get("/api/mode/status").get_json()
        self.assertEqual(status["integrations"]["prometheus"], "configured")
        self.assertEqual(status["integrations"]["windows_exporter"], "not_configured")

    def test_local_monitoring_auto_registers_without_token_only_on_loopback(self):
        infrastructure = self.app.extensions["fogflow_infrastructure"]
        infrastructure.local_psutil_provider = WindowsPsutilMetricsProvider(
            self.app.extensions["fogflow_database"], disk_path="C:\\"
        )
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})

        with (
            patch("infrastructure.psutil.cpu_percent", return_value=23.5),
            patch("infrastructure.psutil.cpu_count", return_value=8),
            patch(
                "infrastructure.psutil.virtual_memory",
                return_value=SimpleNamespace(
                    total=16_000, available=6_000, percent=62.5
                ),
            ),
            patch(
                "infrastructure.psutil.disk_usage",
                return_value=SimpleNamespace(
                    total=50_000, free=20_000, percent=60.0
                ),
            ),
            patch(
                "infrastructure.psutil.net_io_counters",
                return_value={
                    "Ethernet": SimpleNamespace(
                        bytes_recv=1_000, bytes_sent=2_000
                    )
                },
            ),
        ):
            response = self.client.post(
                "/api/real/nodes/local/monitor",
                headers={
                    "Authorization": "",
                    "Origin": "http://127.0.0.1:5173",
                },
            )

        self.assertEqual(response.status_code, 200)
        node = response.get_json()["node"]
        self.assertEqual(node["metrics_provider"], "windows_psutil")
        self.assertEqual(node["metrics_provenance"], "windows_psutil")
        self.assertEqual(node["telemetry_status"], "LIVE")
        self.assertEqual(node["cpu_utilization_percent"], 23.5)
        self.assertEqual(node["cpu_cores"], 8)
        self.assertEqual(
            response.get_json()["probe_source_node_id"], node["node_id"]
        )

        remote_request = self.client.post(
            "/api/real/nodes/local/monitor",
            headers={"Authorization": ""},
            environ_overrides={"REMOTE_ADDR": "192.0.2.10"},
        )
        self.assertEqual(remote_request.status_code, 403)
        bad_origin = self.client.post(
            "/api/real/nodes/local/monitor",
            headers={
                "Authorization": "",
                "Origin": "https://attacker.example",
            },
        )
        self.assertEqual(bad_origin.status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/real/nodes",
                headers={"Authorization": ""},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.put(
                "/api/mode",
                json={"mode": OperatingMode.DEMO.value},
                headers={"Authorization": ""},
            ).status_code,
            401,
        )

    def test_local_monitoring_cannot_write_real_data_in_demo_mode(self):
        infrastructure = self.app.extensions["fogflow_infrastructure"]
        infrastructure.local_psutil_provider = WindowsPsutilMetricsProvider(
            self.app.extensions["fogflow_database"]
        )
        response = self.client.post(
            "/api/real/nodes/local/monitor",
            headers={"Authorization": ""},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            self.app.extensions["fogflow_database"].list_real_compute_nodes(),
            [],
        )

    def test_real_node_registry_and_refresh_are_mode_gated(self):
        self.assertEqual(self.client.get("/api/real/nodes").status_code, 409)
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        unauthorized = self.client.post(
            "/api/real/nodes",
            json={
                "node_id": "unauthorized",
                "name": "Unauthorized",
                "node_type": "physical",
                "node_exporter_instance": "10.0.0.22:9100",
            },
            headers={"Authorization": ""},
        )
        self.assertEqual(unauthorized.status_code, 401)

        registered = self.client.post(
            "/api/real/nodes",
            json={
                "node_id": "cloud-1",
                "name": "Cloud VM",
                "node_type": "cloud",
                "node_exporter_instance": "10.0.0.21:9100",
            },
        )

        self.assertEqual(registered.status_code, 201)
        self.assertEqual(
            self.client.get("/api/real/nodes").get_json()["nodes"][0]["node_id"],
            "cloud-1",
        )
        self.assertEqual(
            self.client.post("/api/real/nodes/refresh").status_code,
            200,
        )
        refreshed = self.client.post("/api/real/nodes/refresh").get_json()
        self.assertIn("warnings", refreshed)
        self.assertTrue(
            any("No up-series" in warning for warning in refreshed["warnings"])
        )
        removed = self.client.delete("/api/real/nodes/cloud-1")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.client.get("/api/real/nodes").get_json()["nodes"], [])

    def test_invalid_registration_and_refresh_without_prometheus_are_reported(self):
        self.client.put("/api/mode", json={"mode": "real"})
        invalid = self.client.post(
            "/api/real/nodes",
            json={
                "node_id": "invalid",
                "name": "No exporter",
                "node_type": "physical",
            },
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("node_exporter_instance", invalid.get_json()["error"]["message"])
