import json
import platform
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from app import create_app
from mode_manager import OperatingMode
from task_handlers import TaskHandlerError, execute_allowed_task
from worker_agent import WorkerClient, WorkerLedger, _resource_snapshot
from werkzeug.serving import make_server


class WorkerShutdownTests(unittest.TestCase):
    def test_worker_stops_polling_after_stop_file_is_created(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            stop_file = Path(temp_dir) / "stop-worker"
            client = WorkerClient(
                "http://127.0.0.1:5000",
                "worker-stop-test",
                "node-stop-test",
                str(Path(temp_dir) / "worker-token"),
                str(Path(temp_dir) / "worker-ledger.sqlite3"),
                None,
                1,
                1,
                1,
                str(stop_file),
            )
            client._load_or_register = Mock()
            client._heartbeat = Mock()

            def poll_once(*_args, **_kwargs):
                stop_file.touch()
                return {"task": None}

            client._request = poll_once
            client.run()

            self.assertTrue(client.stop_event.is_set())
            self.assertTrue(stop_file.is_file())


class NativeWorkerExecutionTests(unittest.TestCase):
    registration_secret = "test-registration-secret-0123456789"
    admin_secret = "test-admin-token-0123456789abcdef"
    worker_token = ""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "worker.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "PROMETHEUS_URL": None,
                "NETWORK_PROBE_SOURCE_NODE_ID": "source",
                "FOGFLOW_WORKER_REGISTRATION_TOKEN": self.registration_secret,
                "FOGFLOW_WORKER_ADMIN_TOKEN": self.admin_secret,
                "FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS": 1,
                "FOGFLOW_WORKER_RETRY_LIMIT": 1,
            }
        )
        self.client = self.app.test_client()
        self.client.environ_base["HTTP_AUTHORIZATION"] = (
            "Bearer " + self.admin_secret
        )
        self.database = self.app.extensions["fogflow_database"]
        self.infrastructure = self.app.extensions["fogflow_infrastructure"]
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        self._register_node("source", "Probe", "192.0.2.1:9100")
        self._register_node("edge-1", "Edge", "192.0.2.2:9100")
        self._save_metrics()
        self._save_network_measurement()
        self.task = self._create_task()
        response = self.client.post(
            "/api/real/workers/register",
            headers={"X-FogFlow-Registration-Token": self.registration_secret},
            json={
                "worker_id": "worker-edge-1",
                "node_id": "edge-1",
                "operating_system": (
                    "Windows" if platform.system() == "Windows" else "Linux"
                ),
                "resources": self._resources(),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.worker_token = response.get_json()["worker_token"]
        self.worker_headers = {"Authorization": f"Bearer {self.worker_token}"}

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def _resources():
        return _resource_snapshot()

    def _register_node(self, node_id: str, name: str, instance: str):
        self.infrastructure.register_node(
            {
                "node_id": node_id,
                "name": name,
                "node_type": "physical",
                "node_exporter_instance": instance,
                "exporter_type": "node_exporter",
            }
        )

    def _save_metrics(self):
        sampled_at = datetime.now(timezone.utc).isoformat()
        self.database.save_real_compute_node_metrics(
            [
                {
                    "node_id": "edge-1",
                    "node_available": 1,
                    "cadvisor_available": None,
                    "cpu_utilization_percent": 15,
                    "cpu_cores": 4,
                    "memory_total_bytes": 4 * 1024 * 1024 * 1024,
                    "memory_available_bytes": 2 * 1024 * 1024 * 1024,
                    "memory_used_bytes": 2 * 1024 * 1024 * 1024,
                    "memory_utilization_percent": 50,
                    "disk_total_bytes": 20 * 1024 * 1024 * 1024,
                    "disk_available_bytes": 10 * 1024 * 1024 * 1024,
                    "disk_used_bytes": 10 * 1024 * 1024 * 1024,
                    "disk_utilization_percent": 50,
                    "network_receive_bytes_per_second": None,
                    "network_transmit_bytes_per_second": None,
                    "container_cpu_cores": None,
                    "container_memory_bytes": None,
                    "container_count": None,
                    "sampled_at": sampled_at,
                    "refreshed_at": sampled_at,
                    "source_mode": "real",
                }
            ]
        )

    def _save_network_measurement(self):
        self.database.save_real_network_measurement(
            {
                "source_node_id": "source",
                "destination_node_id": "edge-1",
                "latency_ms": 2.4,
                "packet_loss_percent": 0,
                "bandwidth_mbps": None,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "provenance": "linux_ping",
                "status": "LIVE",
                "source_mode": "real",
            }
        )

    def _create_task(self):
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
        return self.database.create_real_task(
            {
                "task_id": "worker-task-1",
                "source_sensor_id": "sensor-1",
                "source_mode": "real",
                "source": "mqtt",
                "task_type": "air_quality_classification",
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

    def _schedule(self):
        return self.client.post(
            f"/api/real/tasks/{self.task['task_id']}/schedule",
            headers={"Authorization": f"Bearer {self.admin_secret}"},
            json={"algorithm": "least_loaded"},
        )

    def _poll(self):
        return self.client.get(
            "/api/real/workers/worker-edge-1/tasks/next",
            headers=self.worker_headers,
        )

    def _start(self, task_id: str):
        return self.client.post(
            f"/api/real/workers/worker-edge-1/tasks/{task_id}/start",
            headers=self.worker_headers,
            json={"resources": self._resources()},
        )

    def test_registration_authentication_and_heartbeat(self):
        unauthorized = self.client.post(
            "/api/real/workers/register",
            headers={"X-FogFlow-Registration-Token": "wrong"},
            json={},
        )
        self.assertEqual(unauthorized.status_code, 401)
        unauthenticated_heartbeat = self.client.post(
            "/api/real/workers/worker-edge-1/heartbeat",
            headers={"Authorization": ""},
            json={"resources": self._resources()},
        )
        self.assertEqual(unauthenticated_heartbeat.status_code, 401)
        self.assertEqual(
            self.client.get(
                "/api/real/workers", headers={"Authorization": ""}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/api/real/executions", headers={"Authorization": ""}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                f"/api/real/tasks/{self.task['task_id']}/schedule",
                headers={"Authorization": ""},
                json={"algorithm": "least_loaded"},
            ).status_code,
            401,
        )
        heartbeat = self.client.post(
            "/api/real/workers/worker-edge-1/heartbeat",
            headers=self.worker_headers,
            json={"resources": self._resources()},
        )
        self.assertEqual(heartbeat.status_code, 200)
        self.assertNotIn("token_hash", heartbeat.get_json()["worker"])
        duplicate = self.client.post(
            "/api/real/workers/register",
            headers={"X-FogFlow-Registration-Token": self.registration_secret},
            json={
                "worker_id": "another-worker",
                "node_id": "edge-1",
                "operating_system": "Windows",
                "resources": self._resources(),
            },
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_authenticated_cancellation_of_queued_work(self):
        self.assertEqual(self._schedule().status_code, 200)
        unauthenticated = self.client.post(
            f"/api/real/executions/{self.task['task_id']}/cancel",
            headers={"Authorization": ""},
        )
        self.assertEqual(unauthenticated.status_code, 401)
        cancelled = self.client.post(
            f"/api/real/executions/{self.task['task_id']}/cancel",
            headers={"Authorization": f"Bearer {self.admin_secret}"},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(
            cancelled.get_json()["execution"]["status"], "CANCELLED"
        )
        self.assertIsNone(self._poll().get_json()["task"])

    def test_schedule_dispatch_success_and_duplicate_prevention(self):
        scheduled = self._schedule()
        self.assertEqual(scheduled.status_code, 200, scheduled.get_json())
        execution = scheduled.get_json()["execution"]
        self.assertEqual(execution["status"], "QUEUED")
        self.assertEqual(execution["selected_worker_id"], "worker-edge-1")

        unauthenticated = self.client.get(
            "/api/real/workers/worker-edge-1/tasks/next"
        )
        self.assertEqual(unauthenticated.status_code, 401)
        claimed = self._poll().get_json()
        self.assertEqual(claimed["task"]["task_id"], self.task["task_id"])
        self.assertEqual(claimed["task"]["handler"], "air_quality_classification")
        self.assertEqual(self._poll().get_json()["task"], None)

        started = self._start(self.task["task_id"])
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.get_json()["execution"]["status"], "RUNNING")
        result = execute_allowed_task(
            claimed["task"]["handler"], claimed["task"]["parameters"]
        )
        completed = self.client.post(
            f"/api/real/workers/worker-edge-1/tasks/{self.task['task_id']}/result",
            headers=self.worker_headers,
            json={
                "status": "COMPLETED",
                "result": result,
                "failure_reason": None,
                "resources": self._resources(),
            },
        )
        self.assertEqual(completed.status_code, 200, completed.get_json())
        persisted = self.database.get_real_execution(self.task["task_id"])
        self.assertEqual(persisted["status"], "COMPLETED")
        self.assertIsNotNone(persisted["duration_ms"])
        self.assertEqual(persisted["provenance"]["source_mode"], "real")
        self.assertEqual(persisted["result"]["result"]["status"], "not_classified")
        self.assertEqual(len(persisted["resource_observations"]), 2)

        duplicate_report = self.client.post(
            f"/api/real/workers/worker-edge-1/tasks/{self.task['task_id']}/result",
            headers=self.worker_headers,
            json={
                "status": "COMPLETED",
                "result": result,
                "failure_reason": None,
                "resources": self._resources(),
            },
        )
        self.assertEqual(duplicate_report.status_code, 409)
        duplicate_schedule = self._schedule()
        self.assertEqual(duplicate_schedule.status_code, 409)

    def test_real_benchmark_report_uses_actual_terminal_execution_records(self):
        admin_headers = {"Authorization": f"Bearer {self.admin_secret}"}
        self.assertEqual(
            self.client.get(
                "/api/real/benchmarks", headers={"Authorization": ""}
            ).status_code,
            401,
        )

        second_task = {
            **self.task,
            "task_id": "worker-task-2",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "created",
        }
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO real_sensor_measurements
                    (sensor_id, source, source_measurement_id, parameter,
                     value, unit, timestamp_utc, source_timestamp, ingested_at,
                     source_mode)
                VALUES ('sensor-1', 'mqtt', 'reading-2', 'pm25', 18, 'ug/m3',
                        ?, ?, ?, 'real')
                """,
                (
                    second_task["created_at"],
                    second_task["created_at"],
                    second_task["created_at"],
                ),
            )
            second_task["input_measurement_id"] = cursor.lastrowid
        self.database.create_real_task(second_task)

        for task_id, algorithm in (
            (self.task["task_id"], "least_loaded"),
            (second_task["task_id"], "round_robin"),
        ):
            scheduled = self.client.post(
                f"/api/real/tasks/{task_id}/schedule",
                headers=admin_headers,
                json={"algorithm": algorithm},
            )
            self.assertEqual(
                scheduled.status_code,
                200,
                f"{task_id} ({algorithm}): {scheduled.get_json()}",
            )
            claimed = self._poll().get_json()["task"]
            self.assertEqual(claimed["task_id"], task_id)
            self.assertEqual(self._start(task_id).status_code, 200)
            report = self.client.post(
                f"/api/real/workers/worker-edge-1/tasks/{task_id}/result",
                headers=self.worker_headers,
                json={
                    "status": "COMPLETED",
                    "result": {"status": "controlled_test"},
                    "failure_reason": None,
                    "resources": {
                        **self._resources(),
                        "cpu_percent": 20,
                        "memory_total_bytes": 1000,
                        "memory_available_bytes": 400,
                    },
                },
            )
            self.assertEqual(report.status_code, 200, report.get_json())
            if task_id == self.task["task_id"]:
                pending_report = self.client.post(
                    "/api/real/benchmarks",
                    headers=admin_headers,
                    json={"name": "Pending task", "task_ids": [second_task["task_id"]]},
                )
                self.assertEqual(pending_report.status_code, 409)
                missing_report = self.client.post(
                    "/api/real/benchmarks",
                    headers=admin_headers,
                    json={"name": "Missing task", "task_ids": ["unknown-task"]},
                )
                self.assertEqual(missing_report.status_code, 409)
            if task_id == second_task["task_id"]:
                with self.database.connection() as connection:
                    decision = connection.execute(
                        """
                        SELECT decision_id, input_metrics_json
                        FROM real_scheduling_decisions
                        WHERE task_id = ? AND source_mode = 'real'
                        """,
                        (task_id,),
                    ).fetchone()
                    input_metrics = json.loads(decision["input_metrics_json"])
                    selected_node_metrics = next(
                        metrics
                        for metrics in input_metrics
                        if metrics["node_id"] == "edge-1"
                    )
                    selected_node_metrics["network"].update(
                        {
                            "status": "STALE",
                            "latency_ms": 99,
                            "packet_loss_percent": 50,
                            "bandwidth_mbps": 100,
                        }
                    )
                    connection.execute(
                        """
                        UPDATE real_scheduling_decisions
                        SET input_metrics_json = ?
                        WHERE decision_id = ?
                        """,
                        (json.dumps(input_metrics), decision["decision_id"]),
                    )

        created = self.client.post(
            "/api/real/benchmarks",
            headers=admin_headers,
            json={
                "name": "Controlled actual worker observation test",
                "task_ids": [self.task["task_id"], second_task["task_id"]],
            },
        )
        self.assertEqual(created.status_code, 201, created.get_json())
        experiment = created.get_json()["experiment"]
        self.assertEqual(experiment["source_mode"], "real")
        self.assertEqual(len(experiment["input_snapshot"]), 2)
        results_by_algorithm = {
            result["algorithm"]: result for result in experiment["results"]
        }
        self.assertEqual(set(results_by_algorithm), {"least_loaded", "round_robin"})
        self.assertEqual(results_by_algorithm["least_loaded"]["execution_count"], 1)
        self.assertEqual(results_by_algorithm["round_robin"]["completed_count"], 1)
        self.assertEqual(
            results_by_algorithm["least_loaded"]["average_network_latency_ms"],
            2.4,
        )
        self.assertEqual(results_by_algorithm["least_loaded"]["average_packet_loss_percent"], 0)
        self.assertIsNotNone(
            results_by_algorithm["least_loaded"]["average_cpu_utilization_percent"]
        )
        self.assertIsNotNone(
            results_by_algorithm["least_loaded"]["average_memory_utilization_percent"]
        )
        self.assertIsNone(
            results_by_algorithm["least_loaded"]["average_bandwidth_mbps"]
        )
        self.assertEqual(results_by_algorithm["round_robin"]["network_sample_count"], 0)
        self.assertIsNone(
            results_by_algorithm["round_robin"]["average_network_latency_ms"]
        )
        self.assertIsNone(results_by_algorithm["least_loaded"]["scheduling_overhead_ms"])
        self.assertEqual(
            results_by_algorithm["least_loaded"]["scheduling_overhead_status"],
            "NOT_RECORDED",
        )
        self.assertEqual(
            experiment["input_snapshot"][0]["resource_requirement_calibration"],
            "not_calibrated",
        )

        listed = self.client.get(
            "/api/real/benchmarks", headers=admin_headers
        ).get_json()
        self.assertEqual(len(listed["experiments"]), 1)
        details = self.client.get(
            f"/api/real/benchmarks/{experiment['experiment_id']}",
            headers=admin_headers,
        )
        self.assertEqual(details.status_code, 200)
        exported = self.client.get(
            f"/api/real/benchmarks/{experiment['experiment_id']}/results.csv",
            headers=admin_headers,
        )
        self.assertEqual(exported.status_code, 200)
        self.assertIn("text/csv", exported.content_type)
        self.assertIn("worker_execution", exported.get_data(as_text=True))

        self.client.put("/api/mode", json={"mode": "demo"})
        self.assertEqual(
            self.client.get(
                "/api/real/benchmarks", headers=admin_headers
            ).status_code,
            409,
        )

    def test_timeout_retry_limit_and_offline_health(self):
        scheduled = self._schedule()
        self.assertEqual(scheduled.status_code, 200, scheduled.get_json())
        self.assertEqual(self._poll().status_code, 200)
        self.assertEqual(self._start(self.task["task_id"]).status_code, 200)

        time.sleep(1.05)
        admin_headers = {"Authorization": f"Bearer {self.admin_secret}"}
        first_reap = self.client.get(
            "/api/real/executions", headers=admin_headers
        ).get_json()
        first = first_reap["executions"][0]
        self.assertEqual(first["status"], "QUEUED")
        self.assertEqual(first["attempt_count"], 1)

        second_claim = self._poll().get_json()
        self.assertEqual(second_claim["task"]["task_id"], self.task["task_id"])
        self.assertEqual(self._start(self.task["task_id"]).status_code, 200)
        time.sleep(1.05)
        final = self.client.get(
            "/api/real/executions", headers=admin_headers
        ).get_json()["executions"][0]
        self.assertEqual(final["status"], "TIMED_OUT")
        self.assertEqual(final["attempt_count"], 2)
        self.assertIsNotNone(final["completed_at"])

        old_heartbeat = datetime.now(timezone.utc).replace(year=2020).isoformat()
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE real_workers SET heartbeat_at = ? WHERE worker_id = ?",
                (old_heartbeat, "worker-edge-1"),
            )
        workers = self.client.get(
            "/api/real/workers", headers=admin_headers
        ).get_json()["workers"]
        self.assertEqual(workers[0]["status"], "OFFLINE")

    def test_failed_execution_retries_are_bounded_and_record_reason(self):
        self.assertEqual(self._schedule().status_code, 200)
        self.assertEqual(self._poll().get_json()["task"]["task_id"], self.task["task_id"])
        self.assertEqual(self._start(self.task["task_id"]).status_code, 200)

        def report_failure(reason):
            return self.client.post(
                f"/api/real/workers/worker-edge-1/tasks/{self.task['task_id']}/result",
                headers=self.worker_headers,
                json={
                    "status": "FAILED",
                    "result": None,
                    "failure_reason": reason,
                    "resources": self._resources(),
                },
            )

        first = report_failure("first measured handler failure")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.get_json()["execution"]["status"], "QUEUED")
        self.assertEqual(self._poll().get_json()["task"]["task_id"], self.task["task_id"])
        self.assertEqual(self._start(self.task["task_id"]).status_code, 200)
        final = report_failure("second measured handler failure")
        self.assertEqual(final.status_code, 200)
        record = self.database.get_real_execution(self.task["task_id"])
        self.assertEqual(record["status"], "FAILED")
        self.assertEqual(record["failure_reason"], "second measured handler failure")
        self.assertEqual(
            record["resource_observations"][2]["failure_reason"],
            "first measured handler failure",
        )

    def test_native_agent_executes_locally_over_authenticated_http(self):
        scheduled = self._schedule()
        self.assertEqual(scheduled.status_code, 200, scheduled.get_json())
        server = make_server("127.0.0.1", 0, self.app)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        api_url = f"http://127.0.0.1:{server.server_port}"
        client = WorkerClient(
            api_url,
            "worker-edge-1",
            "edge-1",
            str(Path(self.temp_dir.name) / "worker-token"),
            str(Path(self.temp_dir.name) / "worker-ledger.sqlite3"),
            None,
            1,
            5,
        )
        client.token = self.worker_token
        try:
            claim = client._request(
                "GET", "/api/real/workers/worker-edge-1/tasks/next"
            )
            client._execute(claim["task"])
        finally:
            server.shutdown()
            server_thread.join(timeout=5)
        execution = self.database.get_real_execution(self.task["task_id"])
        self.assertEqual(execution["status"], "COMPLETED")
        self.assertEqual(execution["result"]["handler"], "air_quality_classification")

    def test_demo_mode_rejects_worker_control_and_windows_worker_is_supported(self):
        self.client.put("/api/mode", json={"mode": OperatingMode.DEMO.value})
        heartbeat = self.client.post(
            "/api/real/workers/worker-edge-1/heartbeat",
            headers=self.worker_headers,
            json={"resources": self._resources()},
        )
        self.assertEqual(heartbeat.status_code, 409)
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        self._register_node("edge-windows", "Windows Edge", "192.0.2.3:9182")
        response = self.client.post(
            "/api/real/workers/register",
            headers={"X-FogFlow-Registration-Token": self.registration_secret},
            json={
                "worker_id": "worker-windows",
                "node_id": "edge-windows",
                "operating_system": "Windows",
                "resources": self._resources(),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.get_json()["worker"]["operating_system"], "Windows"
        )

    def test_worker_ledger_and_handler_allowlist(self):
        path = str(Path(self.temp_dir.name) / "ledger.sqlite3")
        ledger = WorkerLedger(path)
        state, _, is_new = ledger.begin("idempotent-task", 1)
        self.assertEqual(state, "RUNNING")
        self.assertTrue(is_new)
        ledger.complete("idempotent-task", 1, {"ok": True})
        state, result, is_new = ledger.begin("idempotent-task", 1)
        self.assertEqual(state, "COMPLETED")
        self.assertEqual(result, {"ok": True})
        self.assertFalse(is_new)
        state, _, is_new = ledger.begin("idempotent-task", 2)
        self.assertEqual(state, "COMPLETED")
        self.assertFalse(is_new)
        with self.assertRaises(TaskHandlerError):
            execute_allowed_task("shell", {"command": "whoami"})
        with self.assertRaises(TaskHandlerError):
            execute_allowed_task(
                "trend_analysis",
                {"parameter": "pm25", "value": 1, "unit": "ug/m3"},
            )
        with self.assertRaises(ValueError):
            WorkerClient(
                "http://192.0.2.10:5000",
                "worker",
                "node",
                str(Path(self.temp_dir.name) / "token"),
                str(Path(self.temp_dir.name) / "ledger.sqlite3"),
                None,
                3,
                5,
            )


if __name__ == "__main__":
    unittest.main()
