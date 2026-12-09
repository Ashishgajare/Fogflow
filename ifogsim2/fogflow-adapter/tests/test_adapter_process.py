import copy
import json
import os
from pathlib import Path
import subprocess
import unittest


ADAPTER_ROOT = Path(__file__).resolve().parents[1]
IFOGSIM_ROOT = ADAPTER_ROOT.parent
BUILD_ROOT = ADAPTER_ROOT / "build"
EXAMPLE_PATH = ADAPTER_ROOT / "examples" / "minimal-experiment.json"
CLASSPATH = os.pathsep.join(
    (
        str(BUILD_ROOT),
        str(IFOGSIM_ROOT / "jars" / "*"),
        str(IFOGSIM_ROOT / "jars" / "commons-math3-3.5" / "*"),
    )
)


def load_example():
    with EXAMPLE_PATH.open(encoding="utf-8") as example_file:
        return json.load(example_file)


def run_adapter(request):
    return subprocess.run(
        ["java", "-cp", CLASSPATH, "com.fogflow.ifogsim.adapter.Main"],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def assert_complete_energy(test_case, result, expected_end):
    availability = result["metric_availability"]["simulated_energy_joules"]
    test_case.assertTrue(availability["available"])
    test_case.assertEqual(availability["status"], "COMPLETE")
    test_case.assertEqual(availability["unit"], "J")
    test_case.assertEqual(availability["measurement_window"]["start_seconds"], 0.0)
    test_case.assertAlmostEqual(availability["measurement_window"]["end_seconds"], expected_end)

    nodes = result["node_metrics"]
    test_case.assertTrue(nodes)
    for node in nodes:
        test_case.assertEqual(node["energy_accounting_status"], "COMPLETE")
        test_case.assertAlmostEqual(node["energy_measurement_start_seconds"], 0.0)
        test_case.assertAlmostEqual(node["energy_measurement_end_seconds"], expected_end)
        test_case.assertGreaterEqual(node["simulated_energy_joules"], 0.0)
        test_case.assertGreaterEqual(node["energy_final_interval_seconds"], 0.0)
        test_case.assertAlmostEqual(
            node["energy_final_interval_seconds"],
            expected_end - node["energy_last_update_seconds"],
        )
        test_case.assertAlmostEqual(
            node["simulated_energy_joules"],
            node["energy_accumulated_before_final_interval_joules"]
            + node["energy_final_interval_joules"],
        )

    test_case.assertAlmostEqual(
        result["metrics"]["simulated_energy_joules"],
        sum(node["simulated_energy_joules"] for node in nodes),
    )


class AdapterProcessTests(unittest.TestCase):
    def test_runs_simulation_and_returns_one_json_document(self):
        process = run_adapter(load_example())
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(process.stdout.count("\n"), 1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["simulation"]["clock_end_seconds"], 120.0)
        self.assertEqual(result["provenance"]["execution_type"], "SIMULATED")
        self.assertEqual(result["provenance"]["placement_source"], "FOGFLOW_PROVIDED_PLAN")
        self.assertEqual(result["placements"][0]["actual_device_id"], "cloud-1")
        self.assertTrue(result["placements"][0]["placement_verified"])
        self.assertEqual(result["tasks"][0]["input_observation"]["source"], "TEST_FIXTURE_NOT_REAL_DATA")
        self.assertGreater(result["metrics"]["network_usage_byte_seconds"], 0)
        self.assertTrue(any(event["event"] == "TASK_COMPLETED" for event in result["events"]))

    def test_device_display_names_with_spaces_run_as_cloudsim_entities(self):
        request = load_example()
        request["devices"][0]["device_name"] = "Cloud Root"
        request["devices"][1]["device_name"] = "Edge Gateway"

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            [device["device_name"] for device in result["node_metrics"]],
            ["Cloud Root", "Edge Gateway"],
        )

    def test_synthetic_workload_runs_without_sensor_observation_fields(self):
        request = load_example()
        request["workload_mode"] = "synthetic"
        task = request["tasks"][0]
        task["input_type"] = "synthetic"
        task["operation"] = "synthetic_workload"
        for field in (
            "input_observation_id",
            "input_observation_source",
            "input_value",
            "input_unit",
            "input_timestamp",
        ):
            task.pop(field)
        task["synthetic_workload"] = {
            "label": "SYNTHETIC",
            "profile": "balanced",
            "task_index": 1,
            "random_seed": request["random_seed"],
            "resource_estimate": {
                "cpu_cores": task["cpu_requirement"],
                "memory_mb": task["ram_requirement_mb"],
                "storage_mb": task["storage_requirement_mb"],
                "network_payload_mb": task["network_payload_mb"],
                "estimated_processing_ms": 100.0,
            },
            "calibration_status": "UNCALIBRATED",
            "sensor_observation_included": False,
        }

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["workload_mode"], "synthetic")
        self.assertEqual(
            result["provenance"]["input_provenance"],
            "SYNTHETIC_WORKLOAD_DESCRIPTOR",
        )
        self.assertIsNone(result["tasks"][0]["input_observation"])
        self.assertEqual(
            result["tasks"][0]["synthetic_workload"]["label"],
            "SYNTHETIC",
        )
        self.assertEqual(result["tasks"][0]["status"], "COMPLETED")

    def test_accepts_all_existing_algorithm_identifiers_as_placement_metadata(self):
        request = load_example()
        algorithms = (
            "round_robin",
            "weighted_round_robin",
            "least_loaded",
            "adaptive_fog_cloud",
            "fuzzy_logic",
            "topsis",
            "ant_colony",
            "particle_swarm",
        )
        template_task = request["tasks"][0]
        template_task["estimated_work_length"] = 10000
        template_placement = request["placement_plan"][0]
        request["tasks"] = []
        request["placement_plan"] = []
        for index, algorithm in enumerate(algorithms, start=1):
            task = copy.deepcopy(template_task)
            task["task_id"] = "algorithm-task-{}".format(index)
            task["input_observation_id"] = "algorithm-observation-{}".format(index)
            request["tasks"].append(task)
            placement = copy.deepcopy(template_placement)
            placement["task_id"] = task["task_id"]
            placement["scheduling_algorithm"] = algorithm
            request["placement_plan"].append(placement)

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(
            [placement["scheduling_algorithm"] for placement in result["placements"]],
            list(algorithms),
        )
        self.assertTrue(all(task["status"] == "COMPLETED" for task in result["tasks"]))

    def test_rejects_disconnected_topology_as_json_error(self):
        request = load_example()
        request["network_topology"] = []
        process = run_adapter(request)
        self.assertEqual(process.returncode, 2)
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["errors"][0]["code"], "INVALID_REQUEST")

    def test_rejects_excess_resource_reservation_without_simulating_that_task(self):
        request = load_example()
        request["devices"][0]["ram_mb"] = 1500
        first = request["tasks"][0]
        first["ram_requirement_mb"] = 1200
        second = copy.deepcopy(first)
        second["task_id"] = "fixture-task-2"
        second["input_observation_id"] = "fixture-observation-2"
        request["tasks"].append(second)
        second_placement = copy.deepcopy(request["placement_plan"][0])
        second_placement["task_id"] = "fixture-task-2"
        request["placement_plan"].append(second_placement)

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        task_statuses = {task["task_id"]: task["status"] for task in result["tasks"]}
        self.assertEqual(task_statuses["fixture-task-1"], "COMPLETED")
        self.assertEqual(task_statuses["fixture-task-2"], "REJECTED")

    def test_repeated_runs_return_same_simulated_metrics_and_placements(self):
        request = load_example()
        first = run_adapter(request)
        second = run_adapter(request)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        first_result = json.loads(first.stdout)
        second_result = json.loads(second.stdout)
        self.assertEqual(first_result["metrics"], second_result["metrics"])
        self.assertEqual(first_result["placements"], second_result["placements"])

    def test_energy_finalization_at_periodic_update_boundary(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 100
        request["tasks"][0]["estimated_work_length"] = 1000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        assert_complete_energy(self, result, 100)

    def test_energy_finalization_between_periodic_updates(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 125
        request["tasks"][0]["estimated_work_length"] = 1000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        assert_complete_energy(self, result, 125)
        self.assertTrue(
            any(node["energy_final_interval_seconds"] > 0 for node in result["node_metrics"])
        )

    def test_energy_finalization_before_first_periodic_update(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 25
        request["tasks"][0]["estimated_work_length"] = 1000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        assert_complete_energy(self, result, 25)

    def test_longer_simulation_accounts_for_the_additional_idle_window(self):
        request = load_example()
        request["tasks"][0]["estimated_work_length"] = 1000
        request["simulation_timeout_seconds"] = 120
        short_process = run_adapter(request)
        request["simulation_timeout_seconds"] = 200
        long_process = run_adapter(request)
        self.assertEqual(short_process.returncode, 0, short_process.stderr)
        self.assertEqual(long_process.returncode, 0, long_process.stderr)
        short_result = json.loads(short_process.stdout)
        long_result = json.loads(long_process.stdout)

        assert_complete_energy(self, short_result, 120)
        assert_complete_energy(self, long_result, 200)
        self.assertGreater(
            long_result["metrics"]["simulated_energy_joules"],
            short_result["metrics"]["simulated_energy_joules"],
        )

    def test_idle_device_uses_its_configured_idle_power(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 25
        request["tasks"][0]["estimated_work_length"] = 1000
        idle_device = copy.deepcopy(request["devices"][1])
        idle_device.update(
            device_id="idle-edge",
            device_name="idle-edge",
            power_model_parameters={"busy_watts": 60, "idle_watts": 10},
        )
        request["devices"].append(idle_device)
        request["network_topology"].append(
            {
                "source_device_id": "cloud-1",
                "destination_device_id": "idle-edge",
                "bandwidth": 20,
                "latency_ms": 5,
                "link_type": "parent_child",
            }
        )

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        assert_complete_energy(self, result, 25)
        idle_metrics = next(
            node for node in result["node_metrics"] if node["device_id"] == "idle-edge"
        )
        self.assertEqual(idle_metrics["energy_final_interval_utilization"], 0.0)
        self.assertEqual(idle_metrics["energy_final_interval_power_watts"], 10.0)
        self.assertAlmostEqual(idle_metrics["simulated_energy_joules"], 250.0)

    def test_each_device_uses_its_own_power_model(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 125
        request["tasks"][0]["estimated_work_length"] = 1000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        assert_complete_energy(self, result, 125)
        devices = {device["device_id"]: device for device in request["devices"]}
        for metrics in result["node_metrics"]:
            power = metrics["energy_final_interval_power_watts"]
            utilization = metrics["energy_final_interval_utilization"]
            model = devices[metrics["device_id"]]["power_model_parameters"]
            expected_power = model["idle_watts"] + (
                model["busy_watts"] - model["idle_watts"]
            ) * utilization
            self.assertAlmostEqual(power, expected_power)

    def test_energy_scales_with_configured_power_models(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 25
        request["tasks"][0]["estimated_work_length"] = 1000
        doubled_power = copy.deepcopy(request)
        for device in doubled_power["devices"]:
            model = device["power_model_parameters"]
            model["busy_watts"] *= 2
            model["idle_watts"] *= 2

        baseline_process = run_adapter(request)
        doubled_process = run_adapter(doubled_power)
        self.assertEqual(baseline_process.returncode, 0, baseline_process.stderr)
        self.assertEqual(doubled_process.returncode, 0, doubled_process.stderr)
        baseline_result = json.loads(baseline_process.stdout)
        doubled_result = json.loads(doubled_process.stdout)

        assert_complete_energy(self, baseline_result, 25)
        assert_complete_energy(self, doubled_result, 25)
        self.assertAlmostEqual(
            doubled_result["metrics"]["simulated_energy_joules"],
            baseline_result["metrics"]["simulated_energy_joules"] * 2,
        )

    def test_energy_changes_with_simulated_utilization_and_placement(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 125
        request["tasks"][0]["estimated_work_length"] = 1_000_000_000
        cloud_request = copy.deepcopy(request)
        edge_request = copy.deepcopy(request)
        edge_request["placement_plan"][0]["selected_device_id"] = "edge-1"

        cloud_process = run_adapter(cloud_request)
        edge_process = run_adapter(edge_request)
        self.assertEqual(cloud_process.returncode, 0, cloud_process.stderr)
        self.assertEqual(edge_process.returncode, 0, edge_process.stderr)
        cloud_result = json.loads(cloud_process.stdout)
        edge_result = json.loads(edge_process.stdout)

        assert_complete_energy(self, cloud_result, 125)
        assert_complete_energy(self, edge_result, 125)
        cloud_nodes = {node["device_id"]: node for node in cloud_result["node_metrics"]}
        edge_nodes = {node["device_id"]: node for node in edge_result["node_metrics"]}
        self.assertGreater(
            cloud_nodes["cloud-1"]["energy_final_interval_utilization"],
            edge_nodes["cloud-1"]["energy_final_interval_utilization"],
        )
        self.assertGreater(
            edge_nodes["edge-1"]["energy_final_interval_utilization"],
            cloud_nodes["edge-1"]["energy_final_interval_utilization"],
        )
        self.assertNotEqual(
            cloud_result["metrics"]["simulated_energy_joules"],
            edge_result["metrics"]["simulated_energy_joules"],
        )

    def test_incomplete_task_still_has_complete_energy_window(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 50
        request["tasks"][0]["estimated_work_length"] = 1_000_000_000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["tasks"][0]["status"], "TIMED_OUT")
        assert_complete_energy(self, result, 50)

    def test_unreliable_final_interval_is_marked_incomplete(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 25
        request["tasks"][0]["estimated_work_length"] = 1000
        request["devices"][0]["power_model_parameters"] = {
            "busy_watts": 1e308,
            "idle_watts": 5e307,
        }

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        availability = result["metric_availability"]["simulated_energy_joules"]
        self.assertFalse(availability["available"])
        self.assertEqual(availability["status"], "INCOMPLETE")
        self.assertIsNone(result["metrics"]["simulated_energy_joules"])

    def test_early_timeout_finalizes_at_actual_simulation_end(self):
        request = load_example()
        request["simulation_timeout_seconds"] = 37
        request["tasks"][0]["estimated_work_length"] = 1_000_000_000

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["simulation"]["clock_end_seconds"], 37.0)
        self.assertEqual(result["tasks"][0]["status"], "TIMED_OUT")
        assert_complete_energy(self, result, 37)

    def test_energy_is_unavailable_when_all_tasks_are_rejected(self):
        request = load_example()
        request["tasks"][0]["cpu_requirement"] = 2

        process = run_adapter(request)
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        availability = result["metric_availability"]["simulated_energy_joules"]
        self.assertFalse(availability["available"])
        self.assertEqual(availability["status"], "UNAVAILABLE")
        self.assertIsNone(result["metrics"]["simulated_energy_joules"])


if __name__ == "__main__":
    unittest.main()
