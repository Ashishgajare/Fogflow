import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from mode_manager import OperatingMode
from simulation.scheduler import ALGORITHMS
from simulation.virtual_fog_lab import EXPERIMENT_TYPE


class VirtualFogLabTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "virtual-fog.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "PROMETHEUS_URL": None,
                "OPENAQ_API_KEY": None,
                "NETWORK_PROBE_SOURCE_NODE_ID": "physical-probe",
            }
        )
        self.client = self.app.test_client()
        self.database = self.app.extensions["fogflow_database"]
        self.lab = self.app.extensions["fogflow_virtual_fog_lab"]
        self._save_observations()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _save_observations(self):
        now = datetime.now(timezone.utc)
        self.database.save_real_measurements(
            [
                {
                    "sensor_id": f"openaq:station-{index}:sensor-{index}",
                    "source": "openaq",
                    "source_sensor_id": f"sensor-{index}",
                    "source_measurement_id": f"reading-{index}",
                    "station_id": f"station-{index}",
                    "station_name": f"Station {index}",
                    "region": "Mumbai",
                    "latitude": 19.0 + index / 100,
                    "longitude": 72.0 + index / 100,
                    "parameter": "pm25",
                    "value": 10.0 * index,
                    "unit": "µg/m³",
                    "timestamp_utc": (now - timedelta(minutes=index)).isoformat(),
                    "source_timestamp": (now - timedelta(minutes=index)).isoformat(),
                    "ingested_at": now.isoformat(),
                    "source_mode": "real",
                }
                for index in range(1, 4)
            ]
        )

    def _generate_tasks(self, count=3, operations=None):
        return self.lab.generate_tasks(
            count=count,
            operations=operations or ["air_quality_classification"],
        )

    def test_device_generation_profiles_unique_ids_and_persistence(self):
        response = self.client.post(
            "/api/virtual-fog/nodes/generate",
            json={
                "count": 4,
                "hardware_profile": "edge_cloud",
                "utilization": "variable",
                "overrides": {"cpu_cores": 6, "ram_mb": 12288},
                "availability_percent": 100,
                "randomize": True,
                "random_seed": 1234,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        nodes = response.get_json()["nodes"]
        self.assertEqual(response.get_json()["random_seed"], 1234)
        self.assertEqual(len(nodes), 4)
        self.assertEqual(len({node["node_id"] for node in nodes}), 4)
        self.assertEqual(len({node["name"] for node in nodes}), 4)
        self.assertTrue(any(node["name"].startswith("VFOG-EDGE-") for node in nodes))
        self.assertTrue(any(node["name"].startswith("VFOG-CLOUD-") for node in nodes))
        self.assertTrue(all(node["config"]["cpu_cores"] == 6 for node in nodes))
        self.assertTrue(all(node["config"]["ram_mb"] == 12288 for node in nodes))
        self.assertTrue(all(node["source_mode"] == "virtual" for node in nodes))
        self.assertTrue(all(node["provenance"] == "SIMULATED" for node in nodes))
        self.assertTrue(
            all(node["experiment_type"] == EXPERIMENT_TYPE for node in nodes)
        )
        self.assertTrue(
            all(node["config"]["random_seed"] == 1234 for node in nodes)
        )
        self.assertEqual(
            [node["node_id"] for node in self.lab.list_nodes()["nodes"]],
            [node["node_id"] for node in nodes],
        )

    def test_generator_rejects_out_of_range_device_count(self):
        response = self.client.post(
            "/api/virtual-fog/nodes/generate",
            json={
                "count": 21,
                "hardware_profile": "homogeneous",
                "utilization": "low",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_real_openaq_observation_task_creation_and_duplicate_prevention(self):
        observations = self.lab.list_observations()["observations"]
        measurement_id = observations[0]["measurement_id"]
        first = self.lab.generate_tasks(
            count=2,
            operations=["air_quality_classification", "anomaly_analysis"],
            measurement_ids=[measurement_id],
        )
        second = self.lab.generate_tasks(
            count=2,
            operations=["air_quality_classification", "anomaly_analysis"],
            measurement_ids=[measurement_id],
        )
        self.assertEqual(first["created_count"], 2)
        self.assertEqual(second["created_count"], 0)
        self.assertEqual(second["duplicate_count"], 2)
        task = first["tasks"][0]
        self.assertEqual(task["source_observation"]["measurement_id"], measurement_id)
        self.assertEqual(task["source_observation"]["station_id"], observations[0]["station_id"])
        self.assertEqual(task["source_observation"]["sensor_id"], observations[0]["sensor_id"])
        self.assertEqual(task["source_observation"]["timestamp_utc"], observations[0]["timestamp_utc"])
        self.assertEqual(task["source_observation"]["value"], observations[0]["value"])
        self.assertEqual(task["source_observation"]["unit"], observations[0]["unit"])
        self.assertEqual(task["source_observation"]["source"], "openaq")
        self.assertEqual(task["experiment_type"], EXPERIMENT_TYPE)
        self.assertEqual(task["resource_estimate"]["calibration_status"], "not_calibrated")
        self.assertEqual(task["resource_estimate"]["method"], "op-resource-v3")
        self.assertEqual(task["resource_estimate"]["observation_count"], 1)
        self.assertEqual(task["random_seed"], None)

    def test_clear_virtual_tasks_preserves_saved_experiments(self):
        self.lab.generate_nodes(1, "homogeneous", "low", availability_percent=100)
        tasks = self._generate_tasks(count=1)["tasks"]
        experiment = self.lab.run_experiment(
            task_ids=[tasks[0]["task_id"]],
            algorithms=["round_robin"],
            repetitions=1,
            random_seed=11,
        )

        response = self.client.delete("/api/virtual-fog/tasks")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["source_mode"], "virtual")
        self.assertEqual(response.get_json()["deleted_count"], 1)
        self.assertEqual(self.lab.list_tasks()["tasks"], [])
        self.assertEqual(
            self.lab.get_experiment(experiment["experiment_id"])["experiment_id"],
            experiment["experiment_id"],
        )

    def test_clear_virtual_nodes_preserves_tasks_and_saved_experiments(self):
        nodes = self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )["nodes"]
        task = self._generate_tasks(count=1)["tasks"][0]
        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            selected_node_ids=[nodes[0]["node_id"]],
            algorithms=["round_robin"],
            repetitions=1,
            random_seed=12,
        )

        response = self.client.delete("/api/virtual-fog/nodes")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["source_mode"], "virtual")
        self.assertEqual(response.get_json()["deleted_count"], 1)
        self.assertEqual(self.lab.list_nodes()["nodes"], [])
        self.assertEqual(self.lab.list_tasks()["tasks"][0]["task_id"], task["task_id"])
        self.assertEqual(
            self.lab.get_experiment(experiment["experiment_id"])["experiment_id"],
            experiment["experiment_id"],
        )

    def test_task_creation_never_substitutes_non_openaq_or_missing_observations(self):
        empty_temp = tempfile.TemporaryDirectory()
        try:
            empty_app = create_app(
                {
                    "TESTING": True,
                    "DATABASE": str(Path(empty_temp.name) / "empty.sqlite3"),
                    "BACKGROUND_SIMULATION": False,
                    "OPENAQ_API_KEY": None,
                }
            )
            response = empty_app.test_client().post(
                "/api/virtual-fog/tasks/generate",
                json={
                    "count": 1,
                    "operations": ["trend_analysis"],
                },
            )
            self.assertEqual(response.status_code, 409)
            self.assertIn("Refresh OpenAQ", response.get_json()["error"]["message"])
        finally:
            empty_temp.cleanup()

    def test_all_eight_registered_algorithms_run_and_persist_virtual_only(self):
        nodes = self.lab.generate_nodes(
            3, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        tasks = self._generate_tasks(count=2)["tasks"]
        algorithm_response = self.client.get("/api/virtual-fog/algorithms").get_json()
        self.assertEqual(
            {item["id"] for item in algorithm_response["algorithms"]},
            ALGORITHMS,
        )
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "task_ids": [task["task_id"] for task in tasks],
                "algorithms": sorted(ALGORITHMS),
                "repetitions": 2,
                "selected_node_ids": [node["node_id"] for node in nodes],
                "random_seed": 12345,
                "processing_repetitions": 2,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        self.assertEqual(experiment["experiment_id"], experiment["name"])
        self.assertTrue(experiment["name"].startswith("FFLAB-"))
        self.assertEqual(experiment["experiment_type"], EXPERIMENT_TYPE)
        self.assertEqual(experiment["provenance"], "SIMULATED")
        self.assertEqual(len(experiment["results"]["runs"]), 16)
        self.assertEqual(experiment["configuration"]["random_seed"], 12345)
        self.assertEqual(experiment["configuration"]["processing_repetitions"], 2)
        self.assertEqual(
            {run["algorithm"] for run in experiment["results"]["runs"]},
            ALGORITHMS,
        )
        self.assertTrue(
            all(run["provenance"] == "SIMULATED" for run in experiment["results"]["runs"])
        )
        for result in experiment["results"]["algorithms"]:
            self.assertEqual(
                result["accepted_task_count"],
                result["completed_task_count"] + result["failed_task_count"],
            )
            self.assertEqual(
                result["completed_task_count"]
                + result["failed_task_count"]
                + result["rejected_task_count"],
                result["task_count"],
            )
            self.assertEqual(result["repetition_count"], 2)
        first_outcome = experiment["results"]["runs"][0]["task_outcomes"][0]
        self.assertIn(first_outcome["status"], {"COMPLETED", "FAILED", "REJECTED"})
        if first_outcome["accepted"]:
            self.assertGreaterEqual(first_outcome["processing_duration_ms"], 0)
            self.assertIn("processing_started_at", first_outcome)
            self.assertIn("host_resource_observations", first_outcome)
            self.assertIn("virtual_node_resource_observations", first_outcome)
        self.assertEqual(experiment["configuration"]["virtual_nodes"], nodes)
        self.assertEqual(self.database.list_real_compute_nodes(), [])
        with self.database.connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM real_tasks").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_task_executions"
                ).fetchone()[0],
                0,
            )

    def test_adaptive_selection_is_deterministic_explainable_and_reuses_policies(self):
        nodes = self.lab.generate_nodes(
            3, "heterogeneous", "medium", availability_percent=100
        )["nodes"]
        tasks = self._generate_tasks(count=4)["tasks"]
        request = {
            "task_ids": [task["task_id"] for task in tasks],
            "algorithms": sorted(ALGORITHMS),
            "repetitions": 2,
            "selected_node_ids": [node["node_id"] for node in nodes],
            "random_seed": 845,
            "scheduling_mode": "adaptive",
            "adaptive_objective": "latency",
        }

        first = self.client.post("/api/virtual-fog/experiments", json=request)
        second = self.client.post("/api/virtual-fog/experiments", json=request)

        self.assertEqual(first.status_code, 201, first.get_json())
        self.assertEqual(second.status_code, 201, second.get_json())
        experiment = first.get_json()["experiment"]
        repeated = second.get_json()["experiment"]
        decision = experiment["configuration"]["adaptive_selection"]
        self.assertEqual(experiment["configuration"]["scheduling_mode"], "adaptive")
        self.assertEqual(decision["selected_algorithm"], repeated["configuration"]["adaptive_selection"]["selected_algorithm"])
        self.assertIn(decision["selected_algorithm"], ALGORITHMS)
        self.assertEqual(
            {item["algorithm"] for item in decision["alternatives"]},
            ALGORITHMS,
        )
        self.assertEqual(decision["input_features"]["task_count"], len(tasks))
        self.assertEqual(decision["prediction"]["status"], "UNAVAILABLE")
        self.assertEqual(len(experiment["results"]["runs"]), 2)
        self.assertTrue(
            all(
                run["algorithm"] == decision["selected_algorithm"]
                and run["adaptive_selection"]["policy_version"]
                == decision["policy_version"]
                for run in experiment["results"]["runs"]
            )
        )
        self.assertTrue(decision["selection_rationale"])

    def test_controlled_faults_replan_only_unstarted_virtual_tasks(self):
        nodes = self.lab.generate_nodes(
            2, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        tasks = self._generate_tasks(count=3)["tasks"]
        event_schedule = [
            {
                "before_task_id": tasks[1]["task_id"],
                "node_id": nodes[0]["node_id"],
                "available": False,
            },
            {
                "before_task_id": tasks[2]["task_id"],
                "node_id": nodes[0]["node_id"],
                "available": True,
            },
        ]

        response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "task_ids": [task["task_id"] for task in tasks],
                "algorithms": ["round_robin"],
                "repetitions": 1,
                "selected_node_ids": [node["node_id"] for node in nodes],
                "random_seed": 71,
                "concurrent_tasks": 1,
                "fault_injections": event_schedule,
            },
        )

        self.assertEqual(response.status_code, 201, response.get_json())
        run = response.get_json()["experiment"]["results"]["runs"][0]
        outcomes = run["task_outcomes"]
        self.assertEqual(outcomes[0]["assigned_node_id"], nodes[0]["node_id"])
        self.assertNotEqual(outcomes[1]["assigned_node_id"], nodes[0]["node_id"])
        self.assertEqual(len(run["fault_history"]), 2)
        self.assertEqual(
            [event["event"] for event in run["fault_history"]],
            ["NODE_UNAVAILABLE", "NODE_RECOVERED"],
        )
        self.assertTrue(all(outcome["retry_count"] == 0 for outcome in outcomes))
        self.assertTrue(all(outcome["retry_history"] == [] for outcome in outcomes))
        self.assertTrue(
            self.database.list_virtual_fog_nodes()[0]["config"]["online"]
        )

    def test_resource_constraints_reject_ineligible_virtual_nodes(self):
        self.lab.generate_nodes(
            1,
            "homogeneous",
            "low",
            overrides={"ram_mb": 2048, "bandwidth_mbps": 0},
            availability_percent=100,
        )
        task = self._generate_tasks(count=1)["tasks"][0]
        no_ram = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"memory_mb": 4096},
        )
        outcome = no_ram["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(outcome["status"], "REJECTED")
        self.assertIn("insufficient available RAM", next(iter(outcome["excluded_nodes"].values())))
        summary = no_ram["results"]["algorithms"][0]
        self.assertEqual(summary["accepted_task_count"], 0)
        self.assertEqual(summary["rejected_task_count"], 1)
        self.assertEqual(summary["rejection_rate_percent"], 100)
        self.assertEqual(summary["rejection_reason_counts"]["Insufficient RAM"], 1)
        csv_export = self.lab.export_csv(no_ram["experiment_id"])
        self.assertIn("rejection_reason", csv_export)
        self.assertIn("insufficient available RAM", csv_export)

        no_bandwidth = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"memory_mb": 64, "network_payload_mb": 1},
        )
        rejected = no_bandwidth["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertIn("bandwidth", next(iter(rejected["excluded_nodes"].values())))

        no_required_bandwidth = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"memory_mb": 64, "network_bandwidth_mbps": 1},
        )
        bandwidth_rejected = no_required_bandwidth["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(bandwidth_rejected["status"], "REJECTED")
        self.assertIn(
            "network bandwidth",
            next(iter(bandwidth_rejected["excluded_nodes"].values())),
        )

        no_cpu = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"cpu_cores": 5},
        )
        cpu_rejected = no_cpu["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(cpu_rejected["status"], "REJECTED")
        self.assertIn("CPU", next(iter(cpu_rejected["excluded_nodes"].values())))

        no_storage = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"memory_mb": 64, "storage_mb": 200000},
        )
        storage_rejected = no_storage["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(storage_rejected["status"], "REJECTED")
        self.assertIn(
            "storage",
            next(iter(storage_rejected["excluded_nodes"].values())),
        )

    def test_execution_error_after_admission_is_failed_not_rejected(self):
        self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )
        task = self._generate_tasks(count=1)["tasks"][0]
        with patch.object(
            self.lab,
            "_execute_simulated_task",
            side_effect=ValueError("simulated execution error"),
        ):
            experiment = self.lab.run_experiment(
                task_ids=[task["task_id"]],
                algorithms=["least_loaded"],
                repetitions=1,
            )
        outcome = experiment["results"]["runs"][0]["task_outcomes"][0]
        summary = experiment["results"]["algorithms"][0]
        self.assertEqual(outcome["status"], "FAILED")
        self.assertTrue(outcome["accepted"])
        self.assertEqual(summary["failed_task_count"], 1)
        self.assertEqual(summary["rejected_task_count"], 0)
        self.assertEqual(summary["failure_rate_percent"], 100)

    def test_matched_repetitions_reset_node_state_without_random_failures(self):
        self.lab.generate_nodes(
            2,
            "homogeneous",
            "low",
            availability_percent=100,
        )
        tasks = self._generate_tasks(count=3)["tasks"]
        result = self.lab.run_experiment(
            task_ids=[task["task_id"] for task in tasks],
            algorithms=["round_robin", "least_loaded"],
            repetitions=2,
            random_seed=42,
        )
        runs = result["results"]["runs"]
        self.assertEqual(len(runs), 4)
        for algorithm in ("round_robin", "least_loaded"):
            matched = [run for run in runs if run["algorithm"] == algorithm]
            self.assertEqual(
                [
                    (
                        outcome["task_id"],
                        outcome["status"],
                        outcome["assigned_node_id"],
                        outcome["accepted"],
                    )
                    for outcome in matched[0]["task_outcomes"]
                ],
                [
                    (
                        outcome["task_id"],
                        outcome["status"],
                        outcome["assigned_node_id"],
                        outcome["accepted"],
                    )
                    for outcome in matched[1]["task_outcomes"]
                ],
            )
            self.assertEqual(matched[0]["node_failure_count"], 0)
            self.assertEqual(matched[0]["node_recovery_count"], 0)

    def test_generation_caps_tasks_to_actual_requested_observation_batch(self):
        observations = self.lab.list_observations()["observations"]
        response = self.lab.generate_tasks(
            count=1,
            operations=["regional_aggregation"],
            measurement_ids=[observations[0]["measurement_id"]],
            observations_per_task=2,
        )
        task = response["tasks"][0]
        self.assertEqual(task["resource_estimate"]["observation_count"], 2)
        self.assertEqual(len(task["input_observations"]), 2)
        self.assertEqual(task["resource_estimate"]["observations_requested_per_task"], 2)
        self.assertTrue(
            all(item["source"] == "openaq" for item in task["input_observations"])
        )

    def test_fitting_tasks_release_resources_before_the_next_sequential_task(self):
        self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )
        tasks = self._generate_tasks(count=2)["tasks"]
        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"] for task in tasks],
            algorithms=["least_loaded"],
            repetitions=1,
            requirements={"cpu_cores": 2},
            concurrent_tasks=1,
        )
        run = experiment["results"]["runs"][0]
        self.assertEqual(run["accepted_task_count"], 2)
        for outcome in run["task_outcomes"]:
            self.assertEqual(outcome["status"], "COMPLETED")
            self.assertEqual(
                outcome["resource_reservation"]["resources"]["cpu_cores"], 2
            )
            self.assertEqual(outcome["resource_release"]["event"], "RELEASED")
            self.assertEqual(
                outcome["resource_release"]["available_after"]["cpu_reserved_cores"],
                0,
            )
        self.assertEqual(
            [entry["event"] for entry in run["reservation_history"]],
            ["RESERVED", "RELEASED", "RESERVED", "RELEASED"],
        )

    def test_concurrent_reservations_prevent_cpu_overallocation(self):
        self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )
        tasks = self._generate_tasks(count=2)["tasks"]
        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"] for task in tasks],
            algorithms=["round_robin"],
            repetitions=1,
            requirements={"cpu_cores": 2},
            concurrent_tasks=2,
        )
        run = experiment["results"]["runs"][0]
        self.assertEqual(run["accepted_task_count"], 1)
        self.assertEqual(run["rejected_task_count"], 1)
        rejected = next(
            outcome
            for outcome in run["task_outcomes"]
            if outcome["status"] == "REJECTED"
        )
        self.assertEqual(
            next(iter(rejected["excluded_nodes"].values())),
            "insufficient available CPU capacity",
        )
        reserved_events = [
            item
            for item in run["reservation_history"]
            if item["event"] == "RESERVED"
        ]
        self.assertEqual(len(reserved_events), 1)
        self.assertLessEqual(
            reserved_events[0]["available_after"]["cpu_reserved_cores"],
            reserved_events[0]["available_after"]["cpu_total_cores"],
        )

    def test_all_schedulers_apply_shared_resource_eligibility(self):
        self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )
        task = self._generate_tasks(count=1)["tasks"][0]
        for algorithm in sorted(ALGORITHMS):
            report = self.lab.run_experiment(
                task_ids=[task["task_id"]],
                algorithms=[algorithm],
                repetitions=1,
                requirements={"cpu_cores": 100},
                random_seed=17,
            )
            outcome = report["results"]["runs"][0]["task_outcomes"][0]
            self.assertEqual(outcome["status"], "REJECTED", algorithm)
            self.assertEqual(
                next(iter(outcome["excluded_nodes"].values())),
                "insufficient available CPU capacity",
                algorithm,
            )

    def test_random_node_failures_are_disabled(self):
        self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )
        task = self._generate_tasks(count=1)["tasks"][0]
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "task_ids": [task["task_id"]],
                "algorithms": ["least_loaded"],
                "repetitions": 1,
                "failure_probability": 0.1,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Random node failures", response.get_json()["error"]["message"]
        )

    def test_experiment_history_csv_and_mode_isolation(self):
        self.lab.generate_nodes(2, "heterogeneous", "low")
        task = self._generate_tasks(count=1)["tasks"][0]
        self.client.put("/api/mode", json={"mode": OperatingMode.DEMO.value})
        response = self.client.post(
            "/api/virtual-fog/experiments",
            json={
                "task_ids": [task["task_id"]],
                "algorithms": ["least_loaded"],
                "repetitions": 1,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        experiment = response.get_json()["experiment"]
        saved = self.client.get("/api/virtual-fog/experiments").get_json()
        self.assertEqual(saved["experiments"][0]["experiment_id"], experiment["experiment_id"])
        csv_response = self.client.get(
            f"/api/virtual-fog/experiments/{experiment['experiment_id']}/results.csv"
        )
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn("processing_duration_ms", csv_response.get_data(as_text=True))
        self.assertIn("resource_requirements", csv_response.get_data(as_text=True))
        self.assertIn("resource_release", csv_response.get_data(as_text=True))
        self.assertIn("SIMULATED", csv_response.get_data(as_text=True))
        self.client.put("/api/mode", json={"mode": OperatingMode.REAL.value})
        self.assertEqual(self.client.get("/api/virtual-fog/nodes").status_code, 200)
        self.assertEqual(self.client.get("/api/real/nodes").get_json()["nodes"], [])
        self.client.put("/api/mode", json={"mode": OperatingMode.DEMO.value})
        self.assertFalse(
            any(
                node["id"].startswith("vnode-")
                for node in self.client.get("/api/nodes").get_json()["nodes"]
            )
        )

    def test_seeded_random_device_regeneration_and_offline_rejection(self):
        created = self.lab.generate_nodes(
            2,
            "heterogeneous",
            "medium",
            availability_percent=100,
            randomize=True,
            random_seed=9876,
        )["nodes"]
        selected_id = created[0]["node_id"]
        regenerate_response = self.client.post(
            "/api/virtual-fog/nodes/regenerate",
            json={"node_ids": [selected_id], "random_seed": 2222},
        )
        self.assertEqual(regenerate_response.status_code, 200)
        regenerated = regenerate_response.get_json()
        node = next(item for item in regenerated["nodes"] if item["node_id"] == selected_id)
        self.assertEqual(node["name"], created[0]["name"])
        self.assertEqual(node["config"]["random_seed"], 2222)
        self.assertTrue(node["config"]["randomized_configuration"])
        self.assertGreaterEqual(node["config"]["cpu_cores"], 2)
        self.assertLessEqual(node["config"]["cpu_cores"], 32)
        self.assertGreaterEqual(node["config"]["ram_mb"], 2048)
        self.assertLessEqual(node["config"]["ram_mb"], 131072)
        self.assertGreaterEqual(node["config"]["storage_gb"], 32)
        self.assertLessEqual(node["config"]["storage_gb"], 4096)
        replayed = self.lab.regenerate_nodes([selected_id], 2222)
        replayed_node = next(
            item for item in replayed["nodes"] if item["node_id"] == selected_id
        )
        self.assertEqual(replayed_node["config"], node["config"])

        offline = next(
            node for node in self.lab.generate_nodes(
                1, "homogeneous", "low", availability_percent=0
            )["nodes"]
            if node["config"]["availability_percent"] == 0
        )
        task = self._generate_tasks(count=1)["tasks"][0]
        report = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            selected_node_ids=[offline["node_id"]],
            algorithms=["least_loaded"],
            repetitions=1,
            random_seed=17,
        )
        outcome = report["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(outcome["status"], "REJECTED")
        self.assertIn("offline", next(iter(outcome["excluded_nodes"].values())))

    def test_open_observation_workloads_are_computed_and_timed(self):
        self.lab.generate_nodes(2, "homogeneous", "low", availability_percent=100)
        measurement_ids = [
            item["measurement_id"]
            for item in self.lab.list_observations(limit=10)["observations"]
        ]
        generated = self.lab.generate_tasks(
            count=3,
            operations=["regional_aggregation"],
            measurement_ids=measurement_ids,
            random_seed=333,
            observations_per_task=3,
        )
        tasks = generated["tasks"]
        self.assertEqual(generated["random_seed"], 333)
        self.assertTrue(all(len(task["input_observations"]) == 3 for task in tasks))
        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"] for task in tasks],
            algorithms=["least_loaded"],
            repetitions=1,
            processing_repetitions=5,
            random_seed=444,
        )
        self.assertEqual(experiment["configuration"]["random_seed"], 444)
        self.assertEqual(experiment["configuration"]["processing_repetitions"], 5)
        run = experiment["results"]["runs"][0]
        for outcome in run["task_outcomes"]:
            if outcome["status"] == "COMPLETED":
                self.assertEqual(outcome["result"]["status"], "calculated")
                self.assertEqual(outcome["result"]["observation_count"], 3)
                self.assertAlmostEqual(outcome["result"]["mean"], 20.0)
                self.assertGreaterEqual(outcome["processing_duration_ms"], 0)
                self.assertEqual(
                    outcome["host_resource_observations"]["provenance"],
                    "HOST_OBSERVATION",
                )
        self.assertEqual(run["timing_provenance"], "MEASURED_ON_HOST_WITH_PERF_COUNTER")

    def test_sensor_data_processing_operation_runs_and_returns_payload_digest(self):
        node = self.lab.generate_nodes(
            1, "homogeneous", "low", availability_percent=100
        )["nodes"][0]
        task = self.lab.generate_tasks(
            count=1,
            operations=["sensor_data_processing"],
            measurement_ids=[self.lab.list_observations()["observations"][0]["measurement_id"]],
        )["tasks"][0]

        experiment = self.lab.run_experiment(
            task_ids=[task["task_id"]],
            selected_node_ids=[node["node_id"]],
            algorithms=["round_robin"],
            repetitions=1,
            random_seed=20261207,
        )

        outcome = experiment["results"]["runs"][0]["task_outcomes"][0]
        self.assertEqual(outcome["status"], "COMPLETED")
        self.assertEqual(outcome["result"]["status"], "processed")
        self.assertEqual(len(outcome["result"]["payload_sha256"]), 64)

    def test_anomaly_and_trend_calculations_use_persisted_sensor_history(self):
        self.lab.generate_nodes(2, "homogeneous", "low", availability_percent=100)
        stored, _ = self.database.list_real_measurements(
            limit=10, offset=0, source="openaq"
        )
        base = next(item for item in stored if item["source_sensor_id"] == "sensor-1")
        now = datetime.now(timezone.utc)
        records = []
        for index, value in enumerate((10.0, 12.0, 11.0, 100.0)):
            timestamp = now - timedelta(minutes=4 - index)
            records.append(
                {
                    "sensor_id": base["sensor_id"],
                    "source": "openaq",
                    "source_sensor_id": base["source_sensor_id"],
                    "source_measurement_id": f"history-reading-{index}",
                    "station_id": base["station_id"],
                    "station_name": base["station_name"],
                    "region": base["region"],
                    "latitude": base["latitude"],
                    "longitude": base["longitude"],
                    "parameter": "pm25",
                    "value": value,
                    "unit": "µg/m³",
                    "timestamp_utc": timestamp.isoformat(),
                    "source_timestamp": timestamp.isoformat(),
                    "ingested_at": now.isoformat(),
                    "source_mode": "real",
                }
            )
        self.database.save_real_measurements(records)
        with self.database.connection() as connection:
            latest_measurement_id = connection.execute(
                """
                SELECT measurement_id FROM real_sensor_measurements
                WHERE source_measurement_id = 'history-reading-3'
                """
            ).fetchone()[0]
        generated = self.lab.generate_tasks(
            count=2,
            operations=["anomaly_analysis", "trend_analysis"],
            measurement_ids=[latest_measurement_id],
            random_seed=99,
            observations_per_task=4,
        )
        self.assertEqual(len(generated["tasks"]), 2)
        for task in generated["tasks"]:
            self.assertGreaterEqual(len(task["input_observations"]), 4)
        results = {
            outcome["operation"]: outcome["result"]
            for outcome in self.lab.run_experiment(
                task_ids=[task["task_id"] for task in generated["tasks"]],
                algorithms=["least_loaded"],
                repetitions=1,
                random_seed=100,
            )["results"]["runs"][0]["task_outcomes"]
        }
        self.assertTrue(results["anomaly_analysis"]["anomaly"])
        self.assertGreater(results["trend_analysis"]["slope_per_hour"], 0)

    def test_python_topology_save_apply_list_and_delete(self):
        nodes = self.lab.generate_nodes(
            2, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        response = self.client.post(
            "/api/virtual-fog/topologies",
            json={
                "name": "Stage2 topology",
                "nodes": nodes,
                "links": [
                    {
                        "source": nodes[0]["node_id"],
                        "target": nodes[1]["node_id"],
                        "bandwidth_mbps": 100,
                        "latency_ms": 5,
                        "link_type": "configured",
                    }
                ],
                "layout": {
                    "nodes": {
                        nodes[0]["node_id"]: {"x": 100, "y": 100},
                        nodes[1]["node_id"]: {"x": 320, "y": 100},
                    },
                    "viewport": {"x": 0, "y": 0, "zoom": 1},
                },
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        topology = response.get_json()["topology"]
        topology_id = topology["topology_id"]

        listed = self.client.get("/api/virtual-fog/topologies")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.get_json()["topologies"][0]["topology_id"], topology_id)

        applied = self.client.post(
            f"/api/virtual-fog/topologies/{topology_id}/apply"
        )
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(len(applied.get_json()["nodes"]), 2)

        deleted = self.client.delete(
            f"/api/virtual-fog/topologies/{topology_id}"
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.get_json()["deleted_count"], 1)

    def test_synthetic_workload_preview_is_unpersisted_and_fingerprinted(self):
        response = self.client.post(
            "/api/virtual-fog/workloads/synthetic/preview",
            json={
                "count": 12,
                "profile": "industrial_iot",
                "random_seed": 20261207,
                "requirements": {},
            },
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        preview = response.get_json()
        self.assertEqual(preview["provenance"], "SYNTHETIC")
        self.assertEqual(len(preview["tasks"]), 12)
        self.assertTrue(preview["workload_fingerprint"])
        self.assertTrue(
            all(
                task["synthetic_workload"]["sensor_observation_included"] is False
                for task in preview["tasks"]
            )
        )

    def test_synthetic_preview_generates_seeded_topology_infeasible_tasks(self):
        nodes = self.lab.generate_nodes(
            3, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        request = {
            "count": 20,
            "profile": "balanced",
            "random_seed": 87,
            "requirements": {},
            "selected_node_ids": [node["node_id"] for node in nodes],
        }
        first_response = self.client.post(
            "/api/virtual-fog/workloads/synthetic/preview", json=request
        )
        second_response = self.client.post(
            "/api/virtual-fog/workloads/synthetic/preview", json=request
        )
        self.assertEqual(first_response.status_code, 200, first_response.get_json())
        first = first_response.get_json()
        second = second_response.get_json()
        self.assertEqual(first["infeasible_task_percentage"], 15)
        self.assertEqual(first["workload_fingerprint"], second["workload_fingerprint"])
        self.assertEqual(
            sum(task["synthetic_workload"]["target_infeasible"] for task in first["tasks"]),
            3,
        )
        self.assertGreaterEqual(
            first["feasibility_counts"]["INFEASIBLE"],
            3,
        )
        self.assertTrue(
            all(
                task["synthetic_workload"]["feasibility_classification"]
                == "INFEASIBLE"
                for task in first["tasks"]
                if task["synthetic_workload"]["target_infeasible"]
            )
        )
