import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from mode_manager import OperatingMode
from simulation.scheduler import ALGORITHMS


class RealWorldSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "scheduling.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": None,
                "OPENAQ_LATITUDE": None,
                "OPENAQ_LONGITUDE": None,
                "MQTT_HOST": None,
                "PROMETHEUS_URL": None,
                "NETWORK_PROBE_SOURCE_NODE_ID": "source",
                "FOGFLOW_WORKER_REGISTRATION_TOKEN": "test-registration-secret-0123456789",
            }
        )
        self.client = self.app.test_client()
        self.database = self.app.extensions["fogflow_database"]
        self.infrastructure = self.app.extensions["fogflow_infrastructure"]
        self.network_monitor = self.app.extensions["fogflow_network_monitor"]
        self.scheduler = self.app.extensions["fogflow_real_scheduler"]
        self.scheduler.platform_name = "linux"
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        self._register_node("source", "Probe host", "192.0.2.1:9182", "windows_exporter")
        self._register_node("edge-a", "Edge A", "192.0.2.2:9100")
        self._register_node("edge-b", "Edge B", "192.0.2.3:9100")
        self._register_worker("edge-a")
        self._register_worker("edge-b")
        self._create_real_task()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _register_node(
        self,
        node_id: str,
        name: str,
        instance: str,
        exporter_type: str = "node_exporter",
    ):
        self.infrastructure.register_node(
            {
                "node_id": node_id,
                "name": name,
                "node_type": "physical",
                "node_exporter_instance": instance,
                "exporter_type": exporter_type,
            }
        )

    def _register_worker(self, node_id: str):
        now = datetime.now(timezone.utc).isoformat()
        self.app.extensions["fogflow_worker_service"].register(
            "test-registration-secret-0123456789",
            {
                "worker_id": f"worker-{node_id}",
                "node_id": node_id,
                "operating_system": "Linux",
                "resources": {
                    "cpu_count": 4,
                    "cpu_percent": 5,
                    "memory_total_bytes": 4 * 1024 * 1024 * 1024,
                    "memory_available_bytes": 2 * 1024 * 1024 * 1024,
                    "sampled_at": now,
                },
            },
        )

    def _save_node_metrics(
        self,
        node_id: str,
        *,
        cpu_percent: float = 20,
        available_memory: int = 1024 * 1024 * 1024,
        available_disk: int = 10 * 1024 * 1024 * 1024,
        age_seconds: int = 0,
    ):
        timestamp = (
            datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
        ).isoformat()
        self.database.save_real_compute_node_metrics(
            [
                {
                    "node_id": node_id,
                    "node_available": 1,
                    "cadvisor_available": None,
                    "cpu_utilization_percent": cpu_percent,
                    "cpu_cores": 4,
                    "memory_total_bytes": 4 * 1024 * 1024 * 1024,
                    "memory_available_bytes": available_memory,
                    "memory_used_bytes": (
                        4 * 1024 * 1024 * 1024 - available_memory
                    ),
                    "memory_utilization_percent": 50,
                    "disk_total_bytes": 20 * 1024 * 1024 * 1024,
                    "disk_available_bytes": available_disk,
                    "disk_used_bytes": (
                        20 * 1024 * 1024 * 1024 - available_disk
                    ),
                    "disk_utilization_percent": 50,
                    "network_receive_bytes_per_second": 1000,
                    "network_transmit_bytes_per_second": 500,
                    "container_cpu_cores": None,
                    "container_memory_bytes": None,
                    "container_count": None,
                    "sampled_at": timestamp,
                    "refreshed_at": timestamp,
                    "source_mode": "real",
                }
            ]
        )

    def _save_link(
        self,
        destination: str,
        *,
        latency_ms: float = 5,
        packet_loss: float = 0,
        bandwidth_mbps: float | None = None,
        age_seconds: int = 0,
        status: str = "LIVE",
        provenance: str = "linux_ping",
    ):
        timestamp = (
            datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
        ).isoformat()
        self.database.save_real_network_measurement(
            {
                "source_node_id": "source",
                "destination_node_id": destination,
                "latency_ms": latency_ms,
                "packet_loss_percent": packet_loss,
                "bandwidth_mbps": bandwidth_mbps,
                "timestamp_utc": timestamp,
                "provenance": provenance,
                "status": status,
                "source_mode": "real",
            }
        )

    def _create_real_task(self):
        created_at = datetime.now(timezone.utc).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT INTO real_sensor_locations
                    (sensor_id, source, source_sensor_id, station_id,
                     station_name, region, latitude, longitude, source_mode,
                     updated_at)
                VALUES ('sensor-1', 'mqtt', 'source-1', 'station-1',
                        'Station 1', NULL, 0, 0, 'real', ?)
                """,
                (created_at,),
            )
            cursor = connection.execute(
                """
                INSERT INTO real_sensor_measurements
                    (sensor_id, source, source_measurement_id, parameter,
                     value, unit, timestamp_utc, source_timestamp, ingested_at,
                     source_mode)
                VALUES ('sensor-1', 'mqtt', 'reading-1', 'pm25', 12, 'ug/m3',
                        ?, ?, ?, 'real')
                """,
                (created_at, created_at, created_at),
            )
            measurement_id = cursor.lastrowid
        self.task = self.database.create_real_task(
            {
                "task_id": "real-task-1",
                "source_sensor_id": "sensor-1",
                "source_mode": "real",
                "source": "mqtt",
                "task_type": "anomaly_analysis",
                "input_measurement_id": measurement_id,
                "resource_estimate": {
                    "cpu_cores": 0.2,
                    "memory_mb": 128,
                    "estimated_execution_ms": 100,
                    "method": "test-profile",
                    "calibration_status": "not_calibrated",
                },
                "created_at": created_at,
                "status": "created",
            }
        )

    def test_existing_scheduler_uses_cpu_ram_and_network_metrics(self):
        self._save_node_metrics(
            "edge-a", cpu_percent=10, available_memory=2 * 1024 * 1024 * 1024
        )
        self._save_node_metrics(
            "edge-b", cpu_percent=80, available_memory=1024 * 1024 * 1024
        )
        self._save_link("edge-a", latency_ms=35, packet_loss=4)
        self._save_link("edge-b", latency_ms=3, packet_loss=0)

        decision = self.scheduler.schedule(
            self.task["task_id"],
            "least_loaded",
        )

        self.assertEqual(decision["status"], "scheduled")
        self.assertEqual(decision["selected_node_id"], "edge-a")
        self.assertIn("CPU was 10.0%", decision["explanation"])
        self.assertIn("fresh verified linux_ping link", decision["explanation"])
        selected = next(
            item for item in decision["candidates"] if item["node_id"] == "edge-a"
        )
        self.assertEqual(selected["network_provenance"], "linux_ping")
        self.assertEqual(selected["execution_type"], "remote")
        self.assertTrue(selected["network_eligibility_required"])
        self.assertEqual(selected["network_eligibility_status"], "LIVE")
        self.assertEqual(selected["measured_network_latency_ms"], 35)
        self.assertAlmostEqual(selected["projected_utilization_percent"], 15)
        self.assertEqual(decision["requirements"]["memory_mb"], 128)
        self.assertEqual(decision["source_mode"], "real")

    def test_network_latency_changes_existing_algorithm_ranking(self):
        self._save_node_metrics("edge-a", cpu_percent=20)
        self._save_node_metrics("edge-b", cpu_percent=20)
        self._save_link("edge-a", latency_ms=40, packet_loss=0)
        self._save_link("edge-b", latency_ms=2, packet_loss=0)

        decision = self.scheduler.schedule(
            self.task["task_id"],
            "least_loaded",
        )

        self.assertEqual(decision["selected_node_id"], "edge-b")
        self.assertIn("Least Loaded selected Edge B", decision["explanation"])

    def test_missing_stale_and_unverified_network_samples_are_unknown_and_ineligible(self):
        self._save_node_metrics("edge-a")
        self._save_node_metrics("edge-b")
        self._save_link("edge-a", age_seconds=600)
        self._save_link("edge-b", provenance="unverified_probe")
        self._register_node(
            "no-telemetry", "No telemetry", "192.0.2.4:9100"
        )
        self._register_node("edge-c", "Edge C", "192.0.2.5:9100")
        self._register_worker("edge-c")
        self._save_link("no-telemetry")
        self._save_node_metrics("edge-c")

        decision = self.scheduler.schedule(
            self.task["task_id"],
            "adaptive_fog_cloud",
        )

        self.assertEqual(decision["status"], "rejected")
        self.assertIsNone(decision["selected_node_id"])
        network_by_node = {
            row["node_id"]: row["network"] for row in decision["input_metrics"]
        }
        self.assertEqual(network_by_node["edge-a"]["status"], "STALE")
        self.assertEqual(network_by_node["edge-b"]["status"], "UNKNOWN")
        self.assertEqual(network_by_node["edge-c"]["status"], "UNKNOWN")
        self.assertIn("network status is STALE", decision["excluded_nodes"]["edge-a"])
        self.assertIn("network status is UNKNOWN", decision["excluded_nodes"]["edge-b"])
        self.assertIn("network status is UNKNOWN", decision["excluded_nodes"]["edge-c"])
        self.assertIn("telemetry is UNKNOWN", decision["excluded_nodes"]["no-telemetry"])
        node_inputs = {
            row["node_id"]: row for row in decision["input_metrics"]
        }
        self.assertIsNone(node_inputs["no-telemetry"]["cpu_cores"])
        self.assertIsNone(node_inputs["no-telemetry"]["memory_available_bytes"])
        self.assertEqual(decision["candidates"], [])

    def test_missing_or_stale_cpu_ram_and_insufficient_disk_are_ineligible(self):
        self._save_node_metrics("edge-a", age_seconds=600)
        self._save_node_metrics("edge-b", age_seconds=600)
        self._save_link("edge-a")
        self._save_link("edge-b")

        stale = self.scheduler.schedule(self.task["task_id"], "round_robin")
        self.assertEqual(stale["status"], "rejected")
        self.assertIn("STALE", stale["excluded_nodes"]["edge-a"])

        self._save_node_metrics("edge-a", available_disk=10)
        self._save_node_metrics("edge-b", available_disk=10)
        disk = self.scheduler.schedule(
            self.task["task_id"],
            "round_robin",
            required_disk_mb=1,
        )
        self.assertEqual(disk["status"], "rejected")
        self.assertIn("insufficient available disk", disk["excluded_nodes"]["edge-b"])

    def test_payload_requires_fresh_bandwidth_and_uses_measured_value(self):
        self._save_node_metrics("edge-a")
        self._save_node_metrics("edge-b")
        self._save_link("edge-a", bandwidth_mbps=10, age_seconds=600)
        self._save_link("edge-a", latency_ms=5, packet_loss=0)
        self._save_link("edge-b", latency_ms=10, packet_loss=0)

        rejected = self.scheduler.schedule(
            self.task["task_id"],
            "round_robin",
            data_size_mb=1,
        )
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("fresh measured bandwidth", rejected["excluded_nodes"]["edge-b"])
        edge_a_input = next(
            item
            for item in rejected["input_metrics"]
            if item["node_id"] == "edge-a"
        )
        self.assertEqual(edge_a_input["network"]["bandwidth_status"], "STALE")
        self.assertEqual(
            edge_a_input["network"]["eligibility_status"],
            "STALE",
        )

        self._save_link("edge-b", latency_ms=10, packet_loss=0, bandwidth_mbps=100)
        scheduled = self.scheduler.schedule(
            self.task["task_id"],
            "least_loaded",
            data_size_mb=1,
        )
        self.assertEqual(scheduled["status"], "scheduled")
        self.assertIn("measured_payload_transfer_time", next(
            row for row in scheduled["input_metrics"] if row["node_id"] == "edge-b"
        )["network"]["effective_latency_method"])

    def test_all_existing_algorithms_are_reused(self):
        self._save_node_metrics("edge-a")
        self._save_node_metrics("edge-b")
        self._save_link("edge-a")
        self._save_link("edge-b")

        for algorithm in sorted(ALGORITHMS):
            decision = self.scheduler.schedule(self.task["task_id"], algorithm)
            self.assertEqual(decision["algorithm"], algorithm)
            self.assertEqual(decision["status"], "scheduled")
            self.assertIn(decision["selected_node_id"], {"edge-a", "edge-b"})

    def test_single_node_local_task_does_not_require_or_create_a_self_link(self):
        self.assertTrue(self.infrastructure.remove_node("edge-a"))
        self.assertTrue(self.infrastructure.remove_node("edge-b"))
        self._register_worker("source")
        self._save_node_metrics("source")

        self.assertEqual(
            [node["node_id"] for node in self.infrastructure.list_nodes()["nodes"]],
            ["source"],
        )
        decision = self.scheduler.schedule(self.task["task_id"], "least_loaded")
        local_input = next(
            item
            for item in decision["input_metrics"]
            if item["node_id"] == "source"
        )
        persisted = self.database.list_real_scheduling_decisions(
            task_id=self.task["task_id"]
        )[0]

        self.assertEqual(decision["status"], "scheduled")
        self.assertEqual(decision["selected_node_id"], "source")
        self.assertEqual(local_input["execution_type"], "local")
        self.assertFalse(local_input["network_eligibility_required"])
        self.assertEqual(local_input["network"]["status"], "NOT_REQUIRED")
        self.assertIsNone(local_input["network"]["latency_ms"])
        self.assertIsNone(local_input["network"]["packet_loss_percent"])
        self.assertIsNone(local_input["network"]["bandwidth_mbps"])
        self.assertIn("network eligibility NOT_REQUIRED", decision["explanation"])
        self.assertEqual(
            persisted["requirements"]["execution"],
            {
                "type": "local",
                "network_eligibility_required": False,
                "network_eligibility_status": "NOT_REQUIRED",
            },
        )
        self.assertEqual(decision["candidates"][0]["execution_type"], "local")
        self.assertIsNone(
            decision["candidates"][0]["effective_network_latency_ms"]
        )
        self.assertFalse(
            any(
                link["source_node_id"] == link["destination_node_id"]
                for link in self.network_monitor.list_links()["links"]
            )
        )

    def test_local_task_with_declared_network_transfer_requires_verified_link(self):
        self._register_worker("source")
        self._save_node_metrics("source")

        decision = self.scheduler.schedule(
            self.task["task_id"],
            "least_loaded",
            data_size_mb=1,
        )

        local_input = next(
            item
            for item in decision["input_metrics"]
            if item["node_id"] == "source"
        )
        self.assertEqual(decision["status"], "rejected")
        self.assertEqual(local_input["execution_type"], "local")
        self.assertTrue(local_input["network_eligibility_required"])
        self.assertEqual(local_input["network"]["status"], "UNKNOWN")
        self.assertIn(
            "network transfer is required",
            decision["excluded_nodes"]["source"],
        )
        self.assertIn("self-links are not used", decision["excluded_nodes"]["source"])
        self.assertIsNone(local_input["network"]["latency_ms"])

    def test_local_resource_constraints_remain_enforced_without_network_link(self):
        self._register_worker("source")
        self._save_node_metrics("source", cpu_percent=100)

        cpu_decision = self.scheduler.schedule(
            self.task["task_id"], "least_loaded"
        )
        self.assertEqual(cpu_decision["status"], "rejected")
        self.assertIn("capacity exceeded", cpu_decision["excluded_nodes"]["source"])

        self._save_node_metrics("source", cpu_percent=20, available_memory=1)
        memory_decision = self.scheduler.schedule(
            self.task["task_id"], "least_loaded"
        )
        self.assertEqual(memory_decision["status"], "rejected")
        self.assertIn(
            "insufficient available RAM",
            memory_decision["excluded_nodes"]["source"],
        )

    def test_local_candidate_requires_registered_worker_with_fresh_heartbeat(self):
        self._save_node_metrics("source")
        missing = self.scheduler.schedule(self.task["task_id"], "least_loaded")
        self.assertIn("NOT_REGISTERED", missing["excluded_nodes"]["source"])

        self._register_worker("source")
        stale_time = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE real_workers SET heartbeat_at = ? WHERE worker_id = ?",
                (stale_time, "worker-source"),
            )
        stale = self.scheduler.schedule(self.task["task_id"], "least_loaded")
        self.assertIn("OFFLINE", stale["excluded_nodes"]["source"])

    def test_decision_is_persisted_with_inputs_and_updates_real_task(self):
        self._save_node_metrics("edge-a")
        self._save_link("edge-a")

        response = self.client.post(
            f"/api/real/tasks/{self.task['task_id']}/schedule",
            json={"algorithm": "adaptive_fog_cloud"},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()["decision"]
        stored = self.database.list_real_scheduling_decisions(task_id=self.task["task_id"])
        task = self.database.get_real_task(self.task["task_id"])
        self.assertEqual(len(stored), 1)
        self.assertEqual(body["decision_id"], stored[0]["decision_id"])
        self.assertEqual(stored[0]["input_metrics"][1]["metrics_provenance"], "node_exporter")
        self.assertEqual(task["status"], "scheduled")
        self.assertEqual(task["assigned_node_id"], "edge-a")
        self.assertEqual(task["scheduling_decision_id"], body["decision_id"])

    def test_adaptive_real_schedule_uses_live_eligible_nodes_and_persists_reason(self):
        self._save_node_metrics("edge-a", cpu_percent=10)
        self._save_node_metrics("edge-b", cpu_percent=70)
        self._save_link("edge-a", latency_ms=8)
        self._save_link("edge-b", latency_ms=35)

        response = self.client.post(
            f"/api/real/tasks/{self.task['task_id']}/schedule",
            json={
                "algorithm": "adaptive",
                "adaptive_objective": "balanced",
            },
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        decision = body["decision"]
        self.assertEqual(decision["status"], "scheduled")
        self.assertIn(decision["algorithm"], ALGORITHMS)
        self.assertEqual(
            decision["requirements"]["requested_algorithm"], "adaptive"
        )
        self.assertEqual(
            decision["requirements"]["scheduling_mode"], "adaptive"
        )
        adaptive = decision["requirements"]["adaptive_selection"]
        self.assertEqual(adaptive["input_features"]["task_count"], 1)
        self.assertEqual(adaptive["prediction"]["status"], "UNAVAILABLE")
        self.assertTrue(adaptive["selection_rationale"])
        self.assertTrue(
            all(
                item["network_provenance"] in {"linux_ping", "windows_ping"}
                for item in decision["candidates"]
            )
        )
        self.assertIsNotNone(body["execution"])
        persisted = self.database.list_real_scheduling_decisions(
            task_id=self.task["task_id"]
        )[0]
        self.assertEqual(
            persisted["requirements"]["adaptive_selection"]["selected_algorithm"],
            decision["algorithm"],
        )

    def test_real_task_can_be_created_and_scheduled_without_operator_auth(self):
        client = self.app.test_client()
        self._save_node_metrics("edge-a")
        self._save_link("edge-a")

        response = client.post(
            "/api/real/tasks/generate",
            json={
                "measurement_id": self.task["input_measurement_id"],
                "operation": "anomaly_analysis",
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        task_id = response.get_json()["task"]["task_id"]
        response = client.post(
            f"/api/real/tasks/{task_id}/schedule",
            json={"algorithm": "adaptive_fog_cloud"},
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        decision = response.get_json()["decision"]
        self.assertEqual(decision["status"], "scheduled")
        self.assertEqual(decision["selected_node_id"], "edge-a")

    def test_scheduling_consumes_persisted_windows_psutil_metrics(self):
        local_id = "source"
        self.infrastructure.register_node(
            {
                "node_id": local_id,
                "name": "Probe host",
                "node_type": "physical",
                "node_exporter_instance": "192.0.2.1:9182",
                "exporter_type": "windows_exporter",
                "metrics_provider": "windows_psutil",
            }
        )
        self._save_node_metrics(
            local_id,
            cpu_percent=25,
            available_memory=8_000,
            available_disk=10_000,
        )

        normalized = self.scheduler._normalized_nodes(
            data_size_mb=0, required_disk_mb=0
        )
        local = next(node for node in normalized if node["node_id"] == local_id)

        self.assertEqual(local["metrics_provenance"], "windows_psutil")
        self.assertEqual(local["cpu_cores"], 4)
        self.assertEqual(local["cpu_utilization_percent"], 25)
        self.assertEqual(local["memory_available_bytes"], 8_000)
        self.assertEqual(local["disk_available_bytes"], 10_000)
        self.assertEqual(local["telemetry_status"], "LIVE")

    def test_existing_algorithm_schedules_from_windows_psutil_metrics(self):
        self.infrastructure.register_node(
            {
                "node_id": "edge-a",
                "name": "Edge A",
                "node_type": "physical",
                "node_exporter_instance": "192.0.2.2:9100",
                "exporter_type": "windows_exporter",
                "metrics_provider": "windows_psutil",
            }
        )
        self._save_node_metrics("edge-a", cpu_percent=10)
        self._save_link("edge-a")

        decision = self.scheduler.schedule(
            self.task["task_id"],
            "least_loaded",
        )
        input_node = next(
            node
            for node in decision["input_metrics"]
            if node["node_id"] == "edge-a"
        )

        self.assertEqual(decision["status"], "scheduled")
        self.assertEqual(decision["selected_node_id"], "edge-a")
        self.assertEqual(input_node["metrics_provenance"], "windows_psutil")
        self.assertEqual(input_node["cpu_utilization_percent"], 10)

    def test_real_scheduling_isolated_from_demo_mode(self):
        self.client.put("/api/mode", json={"mode": OperatingMode.DEMO.value})
        response = self.client.post(
            f"/api/real/tasks/{self.task['task_id']}/schedule",
            json={"algorithm": "least_loaded"},
        )
        decisions = self.client.get("/api/real/scheduling/decisions")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(decisions.status_code, 409)
        self.assertEqual(
            self.client.get("/api/metrics").status_code,
            200,
        )


if __name__ == "__main__":
    unittest.main()
