import json
import logging
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from simulation.ifogsim2_engine import (
    ADAPTER_MAIN_CLASS,
    IFogSim2ExecutionError,
    IFogSim2Runner,
    PINNED_IFOGSIM2_REVISION,
    build_topology,
)
from simulation.scheduler import ALGORITHMS


METRIC_NAMES = (
    "average_loop_delay_ms",
    "average_task_cpu_execution_ms",
    "minimum_task_cpu_execution_ms",
    "maximum_task_cpu_execution_ms",
    "simulated_clock_duration_seconds",
    "simulated_makespan_ms",
    "simulated_energy_joules",
    "simulated_execution_cost",
    "network_usage_byte_seconds",
)


def adapter_response(
    request, expected_placements, *, reject=False, unexecuted_rejection=False
):
    task_specs = {task["task_id"]: task for task in request["tasks"]}
    tasks = []
    placements = []
    for task_id, expected in expected_placements.items():
        selected = expected["selected_device_id"]
        accepted = not reject
        status = "COMPLETED" if accepted else "REJECTED"
        task_result = {
                "task_id": task_id,
                "status": status,
                "accepted": accepted,
                "selected_device_id": selected,
                "assigned_device_id": selected if accepted else None,
                "scheduling_algorithm": expected["scheduling_algorithm"],
                "simulated_loop_delay_ms": 8.0 if accepted else None,
                "simulated_cpu_execution_ms": 3.0 if accepted else None,
                "reason": None if accepted else "insufficient available CPU capacity",
            }
        if task_specs[task_id].get("input_type") == "synthetic":
            task_result["input_observation"] = None
            task_result["synthetic_workload"] = task_specs[task_id][
                "synthetic_workload"
            ]
        else:
            task_result["input_observation"] = {
                "observation_id": task_specs[task_id]["input_observation_id"],
                "source": task_specs[task_id]["input_observation_source"],
                "value": task_specs[task_id]["input_value"],
                "unit": task_specs[task_id]["input_unit"],
                "timestamp": task_specs[task_id]["input_timestamp"],
            }
        tasks.append(task_result)
        placements.append(
            {
                "task_id": task_id,
                "selected_device_id": selected,
                "actual_device_id": selected if accepted else None,
                "scheduling_algorithm": expected["scheduling_algorithm"],
                "placement_source": "FOGFLOW_PROVIDED_PLAN",
                "placement_verified": accepted,
            }
        )
    units = {
        "average_loop_delay_ms": "ms",
        "average_task_cpu_execution_ms": "ms",
        "minimum_task_cpu_execution_ms": "ms",
        "maximum_task_cpu_execution_ms": "ms",
        "simulated_clock_duration_seconds": "s",
        "simulated_makespan_ms": "ms",
        "simulated_energy_joules": "J",
        "simulated_execution_cost": "configured_cost_units",
        "network_usage_byte_seconds": "byte_seconds",
    }
    metrics = {
        name: None if unexecuted_rejection else 1.0
        for name in METRIC_NAMES
    }
    availability = {
        name: {
            "available": not unexecuted_rejection,
            "status": "UNAVAILABLE" if unexecuted_rejection else "AVAILABLE",
            "unit": units[name],
            "source": None if unexecuted_rejection else "IFOGSIM2_SIMULATION",
            "reason": "No simulation was executed." if unexecuted_rejection else None,
        }
        for name in METRIC_NAMES
    }
    if not unexecuted_rejection:
        availability["simulated_energy_joules"] = {
            "available": True,
            "status": "COMPLETE",
            "unit": "J",
            "source": "IFOGSIM2_SIMULATION",
            "measurement_window": {"start_seconds": 0.0, "end_seconds": 1.0},
        }
    return {
        "schema_version": "1.0",
        "experiment_id": request["experiment_id"],
        "engine": "ifogsim2",
        "workload_mode": request.get("workload_mode", "openaq"),
        "status": "rejected" if unexecuted_rejection else "completed",
        "simulation": {
            "executed": not unexecuted_rejection,
            "clock_end_seconds": None if unexecuted_rejection else 1.0,
        },
        "placements": placements,
        "tasks": tasks,
        "metrics": metrics,
        "metric_availability": availability,
        "node_metrics": [],
        "events": [],
        "errors": [],
        "provenance": {
            "execution_type": "SIMULATED",
            "placement_source": "FOGFLOW_PROVIDED_PLAN",
            "scheduling_policy_executed_in_java": False,
        },
    }


class IFogSim2BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        adapter_build = (
            self.root
            / "ifogsim2"
            / "fogflow-adapter"
            / "build"
            / "com"
            / "fogflow"
            / "ifogsim"
            / "adapter"
        )
        adapter_build.mkdir(parents=True)
        (adapter_build / "Main.class").write_bytes(b"class")
        (self.root / "ifogsim2" / "jars" / "commons-math3-3.5").mkdir(
            parents=True
        )
        self.runner = IFogSim2Runner(
            repository_root=self.root,
            java_executable="java",
            process_timeout_seconds=1,
            simulation_timeout_seconds=100,
            mips_per_core=1000,
            busy_watts_per_core=10,
            idle_watts_per_core=2,
            processing_rate=0,
            logger=logging.getLogger("ifogsim2-test"),
        )
        self.request = {
            "schema_version": "1.0",
            "experiment_id": "test-experiment",
            "random_seed": 1,
            "engine": "ifogsim2",
            "devices": [],
            "network_topology": [],
            "tasks": [
                {
                    "task_id": "task-1",
                    "input_observation_id": "42",
                    "input_observation_source": "openaq",
                    "input_value": 1.0,
                    "input_unit": "ug/m3",
                    "input_timestamp": "2026-12-08T00:00:00+00:00",
                }
            ],
            "placement_plan": [],
        }
        self.expected = {
            "task-1": {
                "selected_device_id": "device-1",
                "scheduling_algorithm": "least_loaded",
            }
        }

    def tearDown(self):
        self.temporary.cleanup()

    def _run_results(self, response):
        return [
            subprocess.CompletedProcess(["git"], 0, PINNED_IFOGSIM2_REVISION, ""),
            subprocess.CompletedProcess(["java"], 0, json.dumps(response), ""),
        ]

    def test_java_uses_fixed_argv_stdin_and_validates_result(self):
        response = adapter_response(self.request, self.expected)
        with patch("simulation.ifogsim2_engine.shutil.which", return_value="java.exe"), patch(
            "simulation.ifogsim2_engine.subprocess.run",
            side_effect=self._run_results(response),
        ) as run:
            result, process_duration_ms = self.runner.run(self.request, self.expected)

        self.assertEqual(result["engine"], "ifogsim2")
        self.assertGreaterEqual(process_duration_ms, 0)
        java_call = run.call_args_list[1]
        self.assertEqual(
            java_call.args[0],
            [
                "java.exe",
                "-Dfile.encoding=UTF-8",
                "-Dstdout.encoding=UTF-8",
                "-Dstderr.encoding=UTF-8",
                "-cp",
                java_call.args[0][5],
                ADAPTER_MAIN_CLASS,
            ],
        )
        self.assertNotIn("shell", java_call.kwargs)
        self.assertTrue(java_call.kwargs["capture_output"])
        self.assertEqual(
            json.loads(java_call.kwargs["input"])["experiment_id"],
            "test-experiment",
        )

    def test_java_all_rejected_response_preserves_unavailable_metrics(self):
        response = adapter_response(
            self.request,
            self.expected,
            reject=True,
            unexecuted_rejection=True,
        )
        with patch("simulation.ifogsim2_engine.shutil.which", return_value="java.exe"), patch(
            "simulation.ifogsim2_engine.subprocess.run",
            side_effect=self._run_results(response),
        ):
            result, _ = self.runner.run(self.request, self.expected)

        self.assertEqual(result["status"], "rejected")
        self.assertFalse(result["simulation"]["executed"])
        self.assertEqual(result["tasks"][0]["status"], "REJECTED")
        self.assertIsNone(result["metrics"]["simulated_energy_joules"])
        self.assertFalse(
            result["metric_availability"]["simulated_energy_joules"]["available"]
        )

    def test_missing_java_and_missing_build_are_explicit(self):
        with patch("simulation.ifogsim2_engine.shutil.which", return_value=None):
            with self.assertRaises(IFogSim2ExecutionError) as missing_java:
                self.runner.verify_ready()
        self.assertEqual(missing_java.exception.code, "JAVA_NOT_FOUND")

        empty_root = Path(self.temporary.name) / "empty"
        empty_root.mkdir()
        missing_build_runner = IFogSim2Runner(
            repository_root=empty_root,
            java_executable="java",
            process_timeout_seconds=1,
            simulation_timeout_seconds=100,
            mips_per_core=1000,
            busy_watts_per_core=10,
            idle_watts_per_core=2,
            processing_rate=0,
            logger=logging.getLogger("ifogsim2-test"),
        )
        with patch("simulation.ifogsim2_engine.shutil.which", return_value="java.exe"):
            with self.assertRaises(IFogSim2ExecutionError) as missing_build:
                missing_build_runner.verify_ready()
        self.assertEqual(missing_build.exception.code, "ADAPTER_NOT_BUILT")

    def test_timeout_invalid_json_and_placement_mismatch_are_explicit(self):
        timeout_runner = IFogSim2Runner(
            repository_root=self.root,
            java_executable="java",
            process_timeout_seconds=1,
            simulation_timeout_seconds=100,
            mips_per_core=1000,
            busy_watts_per_core=10,
            idle_watts_per_core=2,
            processing_rate=0,
            logger=logging.getLogger("ifogsim2-test"),
        )
        with patch("simulation.ifogsim2_engine.shutil.which", return_value="java.exe"), patch(
            "simulation.ifogsim2_engine.subprocess.run",
            side_effect=[
                subprocess.CompletedProcess(["git"], 0, PINNED_IFOGSIM2_REVISION, ""),
                subprocess.TimeoutExpired(["java"], 1, stderr="timeout details"),
            ],
        ):
            with self.assertRaises(IFogSim2ExecutionError) as timed_out:
                timeout_runner.run(self.request, self.expected)
        self.assertEqual(timed_out.exception.code, "SIMULATION_TIMEOUT")
        self.assertIsNotNone(timed_out.exception.process_duration_ms)

        for stdout, expected_code in (
            ("not-json", "INVALID_ADAPTER_OUTPUT"),
            (
                json.dumps(
                    adapter_response(
                        self.request,
                        {"task-1": {
                            "selected_device_id": "wrong-device",
                            "scheduling_algorithm": "least_loaded",
                        }},
                    )
                ),
                "INVALID_ADAPTER_RESPONSE",
            ),
        ):
            runner = IFogSim2Runner(
                repository_root=self.root,
                java_executable="java",
                process_timeout_seconds=1,
                simulation_timeout_seconds=100,
                mips_per_core=1000,
                busy_watts_per_core=10,
                idle_watts_per_core=2,
                processing_rate=0,
                logger=logging.getLogger("ifogsim2-test"),
            )
            with patch("simulation.ifogsim2_engine.shutil.which", return_value="java.exe"), patch(
                "simulation.ifogsim2_engine.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess(["git"], 0, PINNED_IFOGSIM2_REVISION, ""),
                    subprocess.CompletedProcess(["java"], 0, stdout, ""),
                ],
            ):
                with self.assertRaises(IFogSim2ExecutionError) as failure:
                    runner.run(self.request, self.expected)
            self.assertEqual(failure.exception.code, expected_code)


class IFogSim2VirtualFogIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temporary.name) / "ifogsim2.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "PROMETHEUS_URL": None,
                "OPENAQ_API_KEY": None,
                "NETWORK_PROBE_SOURCE_NODE_ID": "physical-probe",
            }
        )
        self.client = self.app.test_client()
        self.database = self.app.extensions["fogflow_database"]
        self.lab = self.app.extensions["fogflow_virtual_fog_lab"]
        now = datetime.now(timezone.utc).isoformat()
        self.database.save_real_measurements(
            [
                {
                    "sensor_id": "openaq:station-1:sensor-1",
                    "source": "openaq",
                    "source_sensor_id": "sensor-1",
                    "source_measurement_id": "reading-1",
                    "station_id": "station-1",
                    "station_name": "Station 1",
                    "region": "Mumbai",
                    "latitude": 19.01,
                    "longitude": 72.01,
                    "parameter": "pm25",
                    "value": 21.5,
                    "unit": "µg/m³",
                    "timestamp_utc": now,
                    "source_timestamp": now,
                    "ingested_at": now,
                    "source_mode": "real",
                }
            ]
        )
        self.nodes = self.lab.generate_nodes(
            3, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        self.task = self.lab.generate_tasks(
            count=1, operations=["air_quality_classification"]
        )["tasks"][0]

    def tearDown(self):
        self.temporary.cleanup()

    def _run_config(self, **overrides):
        return {
            "engine": "ifogsim2",
            "algorithms": ["least_loaded"],
            "repetitions": 1,
            "task_ids": [self.task["task_id"]],
            "selected_node_ids": [node["node_id"] for node in self.nodes],
            "random_seed": 123,
            **overrides,
        }

    def _ifog_topology(self):
        cloud = {
            "device_id": "ifog-cloud-root",
            "device_name": "Custom Cloud",
            "device_type": "cloud",
            "cpu_cores": 8,
            "ram_mb": 16384,
            "storage_mb": 65536,
            "mips_per_core": 1200,
            "uplink_bandwidth": 500,
            "downlink_bandwidth": 500,
            "processing_rate": 0.002,
            "power_model_parameters": {"busy_watts": 100, "idle_watts": 30},
        }
        edge = {
            "device_id": "ifog-edge-1",
            "device_name": "Custom Edge",
            "device_type": "edge",
            "cpu_cores": 4,
            "ram_mb": 8192,
            "storage_mb": 32768,
            "mips_per_core": 900,
            "uplink_bandwidth": 100,
            "downlink_bandwidth": 100,
            "processing_rate": 0.001,
            "power_model_parameters": {"busy_watts": 60, "idle_watts": 20},
        }
        return {
            "name": "Custom adapter topology",
            "devices": [cloud, edge],
            "network_topology": [
                {
                    "source_device_id": cloud["device_id"],
                    "destination_device_id": edge["device_id"],
                    "bandwidth": 80,
                    "latency_ms": 14,
                    "link_type": "parent_child",
                }
            ],
            "layout": {
                "nodes": {
                    cloud["device_id"]: {"x": 120, "y": 40},
                    edge["device_id"]: {"x": 240, "y": 220},
                },
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            },
        }

    def _save_ifog_topology(self):
        response = self.client.post(
            "/api/ifogsim2/topologies", json=self._ifog_topology()
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["topology"]

    def test_ifogsim2_topology_save_load_and_validation_are_isolated(self):
        saved = self._save_ifog_topology()
        self.assertEqual(saved["engine"], "ifogsim2")
        self.assertEqual(saved["topology"]["devices"][0]["device_type"], "cloud")
        self.assertEqual(
            saved["topology"]["network_topology"][0]["bandwidth"], 80
        )
        self.assertEqual(saved["layout"]["nodes"]["ifog-edge-1"]["x"], 240)
        listed = self.client.get("/api/ifogsim2/topologies").get_json()
        self.assertEqual(listed["topologies"][0]["topology_id"], saved["topology_id"])
        loaded = self.client.get(
            f"/api/ifogsim2/topologies/{saved['topology_id']}"
        ).get_json()
        self.assertEqual(loaded["topology"]["topology"], saved["topology"])
        self.assertEqual(
            {node["node_id"] for node in self.database.list_virtual_fog_nodes()},
            {node["node_id"] for node in self.nodes},
        )

        invalid = self._ifog_topology()
        invalid["network_topology"] = []
        response = self.client.post("/api/ifogsim2/topologies", json=invalid)
        self.assertEqual(response.status_code, 400)
        self.assertIn("connected", response.get_json()["error"]["message"])

        multiple_clouds = self._ifog_topology()
        multiple_clouds["devices"][1]["device_type"] = "cloud"
        response = self.client.post(
            "/api/ifogsim2/topologies", json=multiple_clouds
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("exactly one cloud root", response.get_json()["error"]["message"])

    def test_custom_ifogsim2_workspace_run_uses_saved_topology_and_isolated_history(self):
        saved = self._save_ifog_topology()
        python_response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "engine": "python",
                "algorithms": ["least_loaded"],
                "repetitions": 1,
                "task_ids": [self.task["task_id"]],
            },
        )
        self.assertEqual(python_response.status_code, 201, python_response.get_json())
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        response = self.client.post(
            "/api/ifogsim2/experiments",
            json={
                "topology_id": saved["topology_id"],
                "algorithms": ["least_loaded"],
                "task_ids": [self.task["task_id"]],
                "workload_mode": "openaq",
                "repetitions": 1,
                "random_seed": 123,
                "concurrent_tasks": 1,
                "simulation_timeout_seconds": 2000,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        request = runner.requests[0]
        self.assertEqual(request["devices"], saved["topology"]["devices"])
        self.assertEqual(
            request["network_topology"], saved["topology"]["network_topology"]
        )
        self.assertEqual(
            experiment["topology"]["source"],
            "USER_CONFIGURED_IFOGSIM2_TOPOLOGY",
        )
        self.assertEqual(
            experiment["configuration"]["ifogsim2_revision"],
            PINNED_IFOGSIM2_REVISION,
        )
        self.assertEqual(
            experiment["configuration"]["ifogsim2_topology_id"],
            saved["topology_id"],
        )
        history = self.client.get("/api/ifogsim2/experiments").get_json()
        self.assertEqual(
            [item["experiment_id"] for item in history["experiments"]],
            [experiment["experiment_id"]],
        )
        self.assertNotEqual(
            history["experiments"][0]["experiment_id"],
            python_response.get_json()["experiment"]["experiment_id"],
        )
        self.assertEqual(
            self.client.get(
                f"/api/ifogsim2/experiments/{experiment['experiment_id']}"
            ).status_code,
            200,
        )

    def test_workspace_java_failure_is_saved_without_python_fallback(self):
        saved = self._save_ifog_topology()

        class FailingRunner(StubRunner):
            def run(self, request, expected_placements):
                self.requests.append(request)
                raise IFogSim2ExecutionError(
                    "SIMULATION_FAILED", "Simulated Java process failure.", 502
                )

        self.lab.ifogsim2_runner = FailingRunner()
        with patch.object(
            self.lab,
            "_execute_simulated_task",
            side_effect=AssertionError("Java failures must not switch engines."),
        ):
            response = self.client.post(
                "/api/ifogsim2/experiments",
                json={
                    "topology_id": saved["topology_id"],
                    "algorithms": ["least_loaded"],
                    "task_ids": [self.task["task_id"]],
                    "workload_mode": "openaq",
                    "random_seed": 1,
                },
            )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(experiment["engine"], "ifogsim2")
        self.assertEqual(experiment["status"], "failed")
        self.assertEqual(
            experiment["results"]["runs"][0]["simulation_status"],
            "failed",
        )
        self.assertEqual(
            experiment["results"]["runs"][0]["errors"][0]["code"],
            "SIMULATION_FAILED",
        )

    def test_ifogsim2_workspace_synthetic_input_is_not_persisted_as_observations(self):
        saved = self._save_ifog_topology()
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        preview_response = self.client.post(
            "/api/virtual-fog/workloads/synthetic/preview",
            json={
                "count": 2,
                "profile": "balanced",
                "random_seed": 456,
                "ifogsim2_topology_id": saved["topology_id"],
                "infeasible_task_percentage": 50,
            },
        )
        self.assertEqual(preview_response.status_code, 200, preview_response.get_json())
        response = self.client.post(
            "/api/ifogsim2/experiments",
            json={
                "topology_id": saved["topology_id"],
                "algorithms": sorted(ALGORITHMS),
                "workload_mode": "synthetic",
                "task_count": 2,
                "synthetic_profile": "balanced",
                "infeasible_task_percentage": 50,
                "repetitions": 1,
                "random_seed": 456,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(experiment["source_observations"], [])
        self.assertEqual(experiment["configuration"]["workload_mode"], "SYNTHETIC")
        self.assertEqual(experiment["configuration"]["infeasible_task_percentage"], 50)
        self.assertEqual(len(experiment["configuration"]["workload_fingerprint"]), 64)
        self.assertEqual(
            experiment["configuration"]["workload_fingerprint"],
            preview_response.get_json()["workload_fingerprint"],
        )
        self.assertEqual(len(experiment["results"]["runs"]), len(ALGORITHMS))
        task_snapshots = []
        for run in experiment["results"]["runs"]:
            self.assertEqual(run["rejected_task_count"], 1)
            self.assertEqual(run["rejection_rate_percent"], 50)
            self.assertTrue(run["rejection_reason_counts"])
            rejected = next(
                item for item in run["task_outcomes"]
                if item["status"] == "REJECTED"
            )
            self.assertTrue(rejected["rejection_reasons"])
            task_snapshots.append(
                [
                    {
                        key: task[key]
                        for key in (
                            "task_id",
                            "cpu_requirement",
                            "ram_requirement_mb",
                            "storage_requirement_mb",
                            "network_payload_mb",
                            "synthetic_workload",
                        )
                    }
                    for task in run["submitted_request"]["tasks"]
                ]
            )
        self.assertTrue(all(snapshot == task_snapshots[0] for snapshot in task_snapshots))
        for request in runner.requests:
            for task in request["tasks"]:
                self.assertEqual(task["input_type"], "synthetic")
                self.assertNotIn("input_value", task)
                self.assertNotIn("input_observation_id", task)

    def test_ifogsim2_workspace_accepts_101_synthetic_tasks(self):
        saved = self._save_ifog_topology()
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        response = self.client.post(
            "/api/ifogsim2/experiments",
            json={
                "topology_id": saved["topology_id"],
                "algorithms": ["least_loaded"],
                "workload_mode": "synthetic",
                "task_count": 101,
                "synthetic_profile": "balanced",
                "infeasible_task_percentage": 0,
                "repetitions": 1,
                "random_seed": 456,
            },
        )

        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        run = experiment["results"]["runs"][0]
        self.assertEqual(run["task_count"], 101)
        self.assertEqual(len(run["task_outcomes"]), 101)
        self.assertEqual(len(runner.requests[0]["tasks"]), 101)

    def test_engine_field_defaults_to_python_and_rejects_invalid_values(self):
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "algorithms": ["least_loaded"],
                "repetitions": 1,
                "task_ids": [self.task["task_id"]],
                "selected_node_ids": [self.nodes[0]["node_id"]],
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(response.get_json()["experiment"]["engine"], "python")

        invalid = self.client.post(
            "/api/virtual-fog/experiments",
            json=self._run_config(engine="java"),
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("engine must be", invalid.get_json()["error"]["message"])

    def test_all_algorithms_use_placement_only_and_preserve_provenance(self):
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        with patch.object(
            self.lab,
            "_execute_simulated_task",
            side_effect=AssertionError("iFogSim2 must not run Python handlers"),
        ):
            response = self.client.post(
                "/api/virtual-fog/experiments",
                json=self._run_config(algorithms=sorted(ALGORITHMS)),
            )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(experiment["engine"], "ifogsim2")
        self.assertEqual(experiment["provenance_details"]["execution_type"], "SIMULATED")
        self.assertEqual(
            experiment["provenance_details"]["placement_source"],
            "FOGFLOW_PYTHON_SCHEDULER",
        )
        self.assertEqual(
            experiment["provenance_details"]["topology_source"],
            "MODELED_SIMULATED_TOPOLOGY",
        )
        self.assertEqual(
            experiment["provenance_details"]["workload_calibration"],
            "UNCALIBRATED_SIMULATION_INPUT",
        )
        self.assertEqual(len(runner.requests), len(ALGORITHMS))
        self.assertEqual(
            {run["algorithm"] for run in experiment["results"]["runs"]},
            ALGORITHMS,
        )
        self.assertTrue(experiment["topology"]["synthetic_root"])
        self.assertEqual(
            experiment["topology"]["root_label"],
            "MODELED_SIMULATED_CLOUD_ROOT",
        )
        for run in experiment["results"]["runs"]:
            self.assertEqual(
                run["placement_source"],
                "FOGFLOW_PYTHON_SCHEDULER",
            )
            self.assertEqual(
                run["placement_plan"][0]["selected_device_id"],
                runner.placement_for(run["algorithm"], run["task_outcomes"][0]["task_id"]),
            )
            matching_request = next(
                request
                for request in runner.requests
                if request["placement_plan"][0]["scheduling_algorithm"]
                == run["algorithm"]
            )
            self.assertEqual(
                matching_request["tasks"][0]["sensor_gateway_device_id"],
                run["placement_plan"][0]["selected_device_id"],
            )
            self.assertEqual(run["task_outcomes"][0]["status"], "COMPLETED")
            self.assertIsNone(run["task_outcomes"][0]["processing_duration_ms"])
            self.assertEqual(
                run["task_outcomes"][0]["input_observation"]["value"],
                self.task["source_observation"]["value"],
            )
            self.assertEqual(
                run["metric_availability"]["simulated_execution_cost"]["status"],
                "UNAVAILABLE",
            )
        loaded = self.client.get(
            f"/api/virtual-fog/experiments/{experiment['experiment_id']}"
        ).get_json()["experiment"]
        self.assertEqual(loaded["engine"], "ifogsim2")
        self.assertEqual(loaded["topology"]["source"], "MODELED_SIMULATED_TOPOLOGY")
        csv_response = self.client.get(
            f"/api/virtual-fog/experiments/{experiment['experiment_id']}/results.csv"
        )
        csv_text = csv_response.get_data(as_text=True)
        self.assertIn("network_usage_byte_seconds", csv_text)
        self.assertIn("host_java_process_duration_ms", csv_text)
        self.assertIn("FOGFLOW_PYTHON_SCHEDULER", csv_text)

    def test_synthetic_workload_bridge_omits_observation_fields(self):
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        manager = self.app.extensions["fogflow_virtual_fog_benchmarks"]
        _, nodes, tasks, observations = manager._prepare(
            {
                "engines": ["ifogsim2"],
                "algorithms": ["least_loaded"],
                "repetitions": 1,
                "random_seed": 123,
                "selected_node_ids": [self.nodes[0]["node_id"]],
                "workload_mode": "synthetic",
                "synthetic_profile": "balanced",
                "scale_profiles": [
                    {"name": "synthetic-one", "task_count": 1, "device_count": 1}
                ],
            }
        )
        self.assertEqual(observations, [])
        experiment = self.lab.run_experiment(
            task_ids=[tasks[0]["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            selected_node_ids=[nodes[0]["node_id"]],
            random_seed=123,
            engine="ifogsim2",
            _canonical_tasks=tasks,
            _canonical_nodes=nodes,
            _persist=False,
            _benchmark_mode=True,
        )
        submitted = runner.requests[0]
        self.assertEqual(submitted["workload_mode"], "synthetic")
        task_spec = submitted["tasks"][0]
        self.assertEqual(task_spec["input_type"], "synthetic")
        self.assertEqual(task_spec["synthetic_workload"]["label"], "SYNTHETIC")
        self.assertNotIn("input_value", task_spec)
        self.assertNotIn("input_observation_id", task_spec)
        outcome = experiment["results"]["runs"][0]["task_outcomes"][0]
        self.assertIsNone(outcome["source_observation_id"])
        self.assertEqual(outcome["input_observation_ids"], [])
        self.assertEqual(outcome["workload_mode"], "SYNTHETIC")

    def test_ifogsim_admission_rejection_is_not_overridden(self):
        runner = StubRunner(reject=True)
        self.lab.ifogsim2_runner = runner
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json=self._run_config(),
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        run = response.get_json()["experiment"]["results"]["runs"][0]
        outcome = run["task_outcomes"][0]
        self.assertEqual(outcome["status"], "REJECTED")
        self.assertFalse(outcome["accepted"])
        self.assertEqual(outcome["admission_phase"], "IFOGSIM2_ADAPTER")
        self.assertIn("insufficient", outcome["error"])
        self.assertEqual(run["rejected_task_count"], 1)
        self.assertEqual(run["completed_task_count"], 0)
        self.assertEqual(run["submitted_task_count"], 1)

    def test_ifogsim2_accepts_more_than_100_tasks(self):
        self.lab.ifogsim2_runner = StubRunner()
        tasks = []
        for index in range(101):
            task = dict(self.task)
            task["task_id"] = f"over-limit-task-{index + 1}"
            task["resource_estimate"] = {
                **self.task["resource_estimate"],
                "cpu_cores": 0.001,
                "memory_mb": 1,
                "storage_mb": 1,
                "network_payload_mb": 0,
            }
            tasks.append(task)

        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"] for task in tasks],
            algorithms=["least_loaded"],
            repetitions=1,
            selected_node_ids=[node["node_id"] for node in self.nodes],
            random_seed=321,
            engine="ifogsim2",
            _canonical_tasks=tasks,
            _canonical_nodes=self.nodes,
            _persist=False,
        )

        run = experiment["results"]["runs"][0]
        self.assertEqual(run["task_count"], 101)
        self.assertEqual(len(run["task_outcomes"]), 101)
        self.assertEqual(run["accepted_task_count"], 101)
        self.assertEqual(run["submitted_task_count"], 101)

    def test_cloud_node_selection_and_connected_topology(self):
        cloud_nodes = self.lab.generate_nodes(
            3, "edge_cloud", "low", availability_percent=100
        )["nodes"]
        devices, links, metadata = build_topology(
            cloud_nodes,
            mips_per_core=1000,
            busy_watts_per_core=10,
            idle_watts_per_core=2,
            processing_rate=0,
        )
        self.assertFalse(metadata["synthetic_root"])
        self.assertEqual(
            sum(device["device_type"] == "cloud" for device in devices),
            1,
        )
        self.assertEqual(len(links), len(devices) - 1)
        self.assertEqual(
            {link["source_device_id"] for link in links},
            {metadata["root_device_id"]},
        )
        self.assertEqual(
            sum(item["synthetic"] for item in metadata["modeled_device_resources"]),
            0,
        )

    def test_python_scheduler_rejection_is_explicit_and_java_is_not_called(self):
        self.lab.clear_nodes()
        offline = self.lab.generate_nodes(
            2,
            "heterogeneous",
            "low",
            availability_percent=0,
        )["nodes"]
        runner = StubRunner()
        self.lab.ifogsim2_runner = runner
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json=self._run_config(
                selected_node_ids=[node["node_id"] for node in offline]
            ),
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(runner.requests, [])
        self.assertEqual(
            experiment["results"]["runs"][0]["submitted_task_count"], 0
        )
        outcome = experiment["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(outcome["status"], "REJECTED")
        self.assertEqual(
            outcome["admission_phase"],
            "FOGFLOW_PYTHON_SCHEDULER",
        )
        self.assertEqual(
            experiment["results"]["runs"][0]["metric_availability"][
                "simulated_energy_joules"
            ]["status"],
            "UNAVAILABLE",
        )

    def test_actual_java_adapter_end_to_end_when_available(self):
        runner = self.lab.ifogsim2_runner
        try:
            runner.verify_ready()
        except IFogSim2ExecutionError as exc:
            self.skipTest(str(exc))
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json=self._run_config(),
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(experiment["engine"], "ifogsim2")
        self.assertEqual(experiment["status"], "completed")
        self.assertEqual(experiment["errors"], [])
        run = experiment["results"]["runs"][0]
        self.assertIsNotNone(run["native_result"])
        self.assertEqual(
            run["native_result"]["provenance"]["placement_source"],
            "FOGFLOW_PROVIDED_PLAN",
        )
        task_outcome = run["task_outcomes"][0]
        self.assertEqual(task_outcome["status"], "COMPLETED")
        self.assertEqual(
            task_outcome["selected_node_id"],
            task_outcome["assigned_node_id"],
            {
                "status": task_outcome["status"],
                "error": task_outcome["error"],
                "native_tasks": run["native_result"]["tasks"],
            },
        )
        self.assertEqual(
            task_outcome["input_observation"]["value"],
            self.task["source_observation"]["value"],
        )
        self.assertEqual(
            task_outcome["input_observation"]["unit"],
            self.task["source_observation"]["unit"],
        )
        self.assertEqual(
            run["native_result"]["tasks"][0]["input_observation"]["unit"],
            self.task["source_observation"]["unit"],
        )
        self.assertIn(
            run["metric_availability"]["simulated_energy_joules"]["status"],
            {"COMPLETE", "INCOMPLETE"},
        )
        self.assertIsInstance(run["host_java_process_duration_ms"], (int, float))
        metrics = run["simulated_metrics"]
        availability = run["metric_availability"]
        self.assertGreater(
            metrics["simulated_clock_duration_seconds"],
            0,
            {
                "metrics": metrics,
                "availability": availability,
                "simulation": run["native_result"]["simulation"],
            },
        )
        self.assertLessEqual(
            metrics["minimum_task_cpu_execution_ms"],
            metrics["average_task_cpu_execution_ms"],
        )
        self.assertLessEqual(
            metrics["average_task_cpu_execution_ms"],
            metrics["maximum_task_cpu_execution_ms"],
        )
        self.assertEqual(
            availability["simulated_clock_duration_seconds"]["unit"], "s"
        )
        self.assertEqual(
            availability["simulated_clock_duration_seconds"]["source"],
            "IFOGSIM2_SIMULATION",
        )
        self.assertEqual(
            availability["network_usage_byte_seconds"]["unit"], "byte_seconds"
        )


class StubRunner:
    mips_per_core = 1000
    busy_watts_per_core = 10.0
    idle_watts_per_core = 2.0
    processing_rate = 0.0
    simulation_timeout_seconds = 2_000

    def __init__(self, *, reject=False):
        self.requests = []
        self.reject = reject

    def verify_ready(self):
        return "java", "classpath"

    def run(self, request, expected_placements):
        self.requests.append(request)
        return adapter_response(
            request, expected_placements, reject=self.reject
        ), 1.25

    def placement_for(self, algorithm, task_id):
        for request in self.requests:
            for entry in request["placement_plan"]:
                if (
                    entry["task_id"] == task_id
                    and entry["scheduling_algorithm"] == algorithm
                ):
                    return entry["selected_device_id"]
        return None


if __name__ == "__main__":
    unittest.main()
