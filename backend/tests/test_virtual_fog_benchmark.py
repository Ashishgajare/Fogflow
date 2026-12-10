import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from real_world import ProviderError
from simulation.ifogsim2_engine import IFogSim2ExecutionError
from simulation.scheduler import ALGORITHMS


class VirtualFogBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temporary.name) / "benchmark.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "PROMETHEUS_URL": None,
                "OPENAQ_API_KEY": None,
            }
        )
        self.client = self.app.test_client()
        self.database = self.app.extensions["fogflow_database"]
        self.lab = self.app.extensions["fogflow_virtual_fog_lab"]
        self.manager = self.app.extensions["fogflow_virtual_fog_benchmarks"]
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
                    "timestamp_utc": (
                        now - timedelta(minutes=index)
                    ).isoformat(),
                    "source_timestamp": (
                        now - timedelta(minutes=index)
                    ).isoformat(),
                    "ingested_at": now.isoformat(),
                    "source_mode": "real",
                }
                for index in range(1, 4)
            ]
        )
        self.nodes = self.lab.generate_nodes(
            3, "heterogeneous", "low", availability_percent=100
        )["nodes"]
        self.tasks = self.lab.generate_tasks(
            count=3,
            operations=[
                "air_quality_classification",
                "anomaly_analysis",
                "trend_analysis",
            ],
        )["tasks"]

    def tearDown(self):
        self.temporary.cleanup()

    def _request(self, **overrides):
        return {
            "engines": ["python"],
            "algorithms": ["least_loaded"],
            "repetitions": 1,
            "random_seed": 12345,
            "selected_node_ids": [
                node["node_id"] for node in self.nodes
            ],
            "selected_task_ids": [
                task["task_id"] for task in self.tasks
            ],
            "device_count": 1,
            "task_count": 1,
            "workload_profile": "selected_mix",
            "requirements": {},
            "concurrent_tasks": 1,
            **overrides,
        }

    def _wait(self, benchmark_id):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            benchmark = self.manager.get(benchmark_id)
            if benchmark["status"] != "running":
                return benchmark
            time.sleep(0.02)
        self.fail(f"Benchmark {benchmark_id} did not finish.")

    def test_all_algorithms_reuse_canonical_workload_and_reset_state(self):
        request = self._request(
            algorithms=sorted(ALGORITHMS),
            repetitions=2,
            device_count=1,
            task_count=2,
        )
        first = self.manager._prepare(request)
        second = self.manager._prepare(request)
        self.assertEqual(
            first[0]["workload_fingerprint"],
            second[0]["workload_fingerprint"],
        )
        self.assertEqual(
            [task["task_id"] for task in first[2]],
            [task["task_id"] for task in second[2]],
        )
        self.assertEqual(
            first[0]["device_configuration_fingerprint"],
            second[0]["device_configuration_fingerprint"],
        )
        self.assertEqual(
            first[0]["device_configuration_snapshot"],
            first[1],
        )
        self.assertTrue(all(item["source"] == "openaq" for item in first[3]))
        self.assertTrue(
            all(item["measurement_id"] for item in first[3])
        )

        started = self.manager.start(request)
        benchmark = self._wait(started["benchmark_id"])
        detailed = self.manager.get_results(started["benchmark_id"])
        runs = detailed["runs"]
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(len(runs), len(ALGORITHMS) * 2)
        self.assertEqual(
            {run["algorithm"] for run in runs},
            ALGORITHMS,
        )
        self.assertTrue(
            all(
                run["workload_fingerprint"]
                == benchmark["configuration"]["workload_fingerprint"]
                for run in runs
            )
        )
        self.assertEqual(
            {run["scheduler_seed"] for run in runs if run["repeat_index"] == 1},
            {12346},
        )
        self.assertEqual(len(benchmark["summary"]["identical_placement_plans"]), 2)
        self.assertEqual(
            {run["status"] for run in runs},
            {"completed"},
        )
        self.assertEqual(len(detailed["canonical_workload"]), 2)
        for algorithm in ALGORITHMS:
            repetitions = [
                run
                for run in runs
                if run["algorithm"] == algorithm
            ]
            self.assertEqual(len(repetitions), 2)
            initial_resources = [
                run["task_outcomes"][0]["eligibility_decisions"][
                    run["task_outcomes"][0]["assigned_node_id"]
                ]["available_resources_before"]
                for run in repetitions
            ]
            self.assertEqual(initial_resources[0], initial_resources[1])

        summary_csv = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/summary.csv"
        )
        runs_csv = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/runs.csv"
        )
        self.assertEqual(summary_csv.status_code, 200)
        self.assertIn("ci95_low", summary_csv.get_data(as_text=True))
        self.assertIn("admission_model", summary_csv.get_data(as_text=True))
        self.assertEqual(runs_csv.status_code, 200)
        self.assertIn("average_processing_duration_ms", runs_csv.get_data(as_text=True))
        self.assertIn("task_outcomes", runs_csv.get_data(as_text=True))
        one_run = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}"
            f"/runs/{runs[0]['run_id']}"
        )
        self.assertEqual(one_run.status_code, 200)
        self.assertEqual(one_run.get_json()["run"]["run_id"], runs[0]["run_id"])
        detailed_response = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/results"
        )
        self.assertEqual(detailed_response.status_code, 200)
        history = self.client.get("/api/virtual-fog/benchmarks")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(
            history.get_json()["benchmarks"][0]["benchmark_id"],
            started["benchmark_id"],
        )

    def test_synthetic_scale_profiles_are_seeded_and_contain_no_observations(self):
        request = self._request(
            workload_mode="synthetic",
            synthetic_profile="industrial_iot",
            infeasible_task_percentage=15,
            scale_profiles=[
                {"name": "small", "task_count": 10, "device_count": 2},
                {"name": "medium", "task_count": 250, "device_count": 5},
                {"name": "large", "task_count": 500, "device_count": 50},
            ],
        )
        request.pop("selected_task_ids")
        first = self.manager._prepare(request)
        second = self.manager._prepare(request)
        self.assertEqual(len(first[1]), 50)
        self.assertEqual(len(first[2]), 500)
        self.assertEqual(first[2], second[2])
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[3], [])
        self.assertEqual(first[0]["infeasible_task_percentage"], 15)
        self.assertEqual(
            sum(
                task["synthetic_workload"]["target_infeasible"]
                for task in first[2]
            ),
            75,
        )
        self.assertGreaterEqual(
            sum(
                task["synthetic_workload"]["feasibility_classification"]
                == "INFEASIBLE"
                for task in first[2]
            ),
            75,
        )
        self.assertTrue(
            all(
                task["provenance"] == "SYNTHETIC"
                and task["synthetic_workload"]["label"] == "SYNTHETIC"
                and task["synthetic_workload"]["sensor_observation_included"]
                is False
                and "source_observation" not in task
                for task in first[2]
            )
        )
        self.assertEqual(
            [profile["task_count"] for profile in first[0]["scale_profiles"]],
            [10, 250, 500],
        )
        self.assertEqual(
            [profile["device_count"] for profile in first[0]["scale_profiles"]],
            [2, 5, 50],
        )
        self.assertEqual(
            len(self.database.list_virtual_fog_nodes()),
            3,
            "Scale-out device copies must remain benchmark-local.",
        )

    def test_all_algorithms_share_same_seeded_synthetic_task_requirements(self):
        request = self._request(
            algorithms=sorted(ALGORITHMS),
            workload_mode="synthetic",
            synthetic_profile="balanced",
            infeasible_task_percentage=15,
            scale_profiles=[
                {"name": "matched-synthetic", "task_count": 20, "device_count": 3}
            ],
        )
        request.pop("selected_task_ids")
        started = self.manager.start(request)
        benchmark = self._wait(started["benchmark_id"])
        detailed = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(
            benchmark["configuration"]["infeasible_task_percentage"], 15
        )
        self.assertEqual(len(detailed["canonical_workload"]), 20)
        runs = detailed["runs"]
        self.assertEqual({run["algorithm"] for run in runs}, ALGORITHMS)
        self.assertEqual(
            {run["workload_fingerprint"] for run in runs},
            {benchmark["configuration"]["workload_fingerprint"]},
        )
        requirements_by_algorithm = {
            run["algorithm"]: [
                outcome["resource_requirements"]
                for outcome in run["task_outcomes"]
            ]
            for run in runs
        }
        expected_requirements = next(iter(requirements_by_algorithm.values()))
        self.assertTrue(
            all(
                requirements == expected_requirements
                for requirements in requirements_by_algorithm.values()
            )
        )
        self.assertTrue(
            all(run["rejected_task_count"] >= 3 for run in runs)
        )
        summary_export = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/summary.csv"
        )
        run_export = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/runs.csv"
        )
        self.assertEqual(summary_export.status_code, 200)
        self.assertIn("rejection_reason_counts", summary_export.get_data(as_text=True))
        self.assertIn("failure_rate_percent", summary_export.get_data(as_text=True))
        self.assertEqual(run_export.status_code, 200)
        self.assertIn("rejection_reason", run_export.get_data(as_text=True))
        self.assertIn("Insufficient", run_export.get_data(as_text=True))

    def test_synthetic_ifogsim2_runs_above_previous_task_limit(self):
        try:
            self.lab.ifogsim2_runner.verify_ready()
        except IFogSim2ExecutionError as exc:
            self.skipTest(str(exc))

        request = self._request(
            engines=["ifogsim2"],
            workload_mode="synthetic",
            synthetic_profile="balanced",
            scale_profiles=[
                {"name": "above-previous-limit", "task_count": 101, "device_count": 2}
            ],
        )
        request.pop("selected_task_ids")
        started = self.manager.start(request)
        benchmark = self._wait(started["benchmark_id"])
        detailed = self.manager.get_results(started["benchmark_id"])
        ifog_run = next(
            run for run in detailed["runs"] if run["engine"] == "ifogsim2"
        )
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(ifog_run["status"], "completed", ifog_run.get("error"))
        self.assertEqual(ifog_run["task_count"], 101)
        self.assertEqual(ifog_run["engine"], "ifogsim2")
        self.assertEqual(
            benchmark["configuration"]["workload_mode"], "synthetic"
        )
        self.assertEqual(detailed["source_observations"], [])

    def test_actual_ifogsim2_synthetic_benchmark_when_adapter_available(self):
        try:
            self.lab.ifogsim2_runner.verify_ready()
        except IFogSim2ExecutionError as exc:
            self.skipTest(str(exc))

        request = self._request(
            engines=["ifogsim2"],
            workload_mode="synthetic",
            synthetic_profile="balanced",
            scale_profiles=[
                {"name": "synthetic-smoke", "task_count": 1, "device_count": 1}
            ],
        )
        request.pop("selected_task_ids")
        started = self.manager.start(request)
        benchmark = self._wait(started["benchmark_id"])
        detailed = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(len(detailed["runs"]), 1)
        run = detailed["runs"][0]
        self.assertEqual(run["engine"], "ifogsim2")
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["native_result"]["workload_mode"], "synthetic")
        self.assertEqual(run["accepted_task_count"], 1)
        self.assertEqual(run["acceptance_rate_percent"], 100)
        self.assertEqual(run["rejection_rate_percent"], 0)
        self.assertEqual(detailed["source_observations"], [])
        task = run["native_result"]["tasks"][0]
        self.assertIsNone(task["input_observation"])
        self.assertEqual(task["synthetic_workload"]["label"], "SYNTHETIC")

    def test_http_endpoint_starts_and_polls_a_suite(self):
        response = self.client.post(
            "/api/virtual-fog/benchmarks",
            json=self._request(),
        )
        self.assertEqual(response.status_code, 202)
        benchmark_id = response.get_json()["benchmark"]["benchmark_id"]
        benchmark = self._wait(benchmark_id)
        status_response = self.client.get(
            f"/api/virtual-fog/benchmarks/{benchmark_id}"
        )
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(
            status_response.get_json()["benchmark"]["status"],
            "completed",
        )

    def test_profile_filter_missing_metrics_and_reproducible_confidence_stats(self):
        first = self.manager._prepare(
            self._request(
                selected_task_ids=[
                    task["task_id"] for task in self.tasks
                ],
                workload_profile="air_quality_classification",
                task_count=1,
            )
        )
        self.assertEqual(
            [task["operation"] for task in first[2]],
            ["air_quality_classification"],
        )
        self.assertEqual(
            self.manager._summarize(
                [
                    {
                        "engine": "python",
                        "algorithm": "least_loaded",
                        "repeat_index": 1,
                        "status": "completed",
                        "task_count": 1,
                        "accepted_task_count": 1,
                        "rejected_task_count": 0,
                        "completed_task_count": 1,
                        "failed_task_count": 0,
                        "devices_used_count": 1,
                        "placement_distribution": {"node-1": 1},
                        "scheduling_decision_count": 1,
                        "average_processing_duration_ms": 10.0,
                    },
                    {
                        "engine": "python",
                        "algorithm": "least_loaded",
                        "repeat_index": 2,
                        "status": "completed",
                        "task_count": 1,
                        "accepted_task_count": 1,
                        "rejected_task_count": 0,
                        "completed_task_count": 1,
                        "failed_task_count": 0,
                        "devices_used_count": 1,
                        "placement_distribution": {"node-1": 1},
                        "scheduling_decision_count": 1,
                        "average_processing_duration_ms": 20.0,
                    },
                ],
                {
                    "engines": ["python"],
                    "algorithms": ["least_loaded"],
                    "repetitions": 2,
                },
            )["algorithm_engine_summaries"][0]["statistics"][
                "average_processing_duration_ms"
            ],
            {
                "sample_count": 2,
                "mean": 15.0,
                "median": 15.0,
                "minimum": 10.0,
                "maximum": 20.0,
                "standard_deviation": 7.071068,
                "confidence_interval_95": [-48.53, 78.53],
                "unit": "ms",
            },
        )
        self.assertEqual(
            first[3][0]["source"],
            "openaq",
        )

    def test_failed_run_is_not_counted_as_zero_success(self):
        with patch.object(
            self.lab,
            "run_experiment",
            side_effect=RuntimeError("controlled runner failure"),
        ):
            started = self.manager.start(self._request())
            benchmark = self._wait(started["benchmark_id"])
        result = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "failed")
        self.assertEqual(result["runs"][0]["status"], "failed")
        summary = result["summary"]["algorithm_engine_summaries"][0]
        self.assertEqual(summary["failed_run_count"], 1)
        self.assertIsNone(summary["accepted_task_count"])
        self.assertEqual(
            summary["statistics"]["average_processing_duration_ms"][
                "sample_count"
            ],
            0,
        )
        self.assertIsNone(
            summary["statistics"]["average_processing_duration_ms"]["mean"]
        )
        self.assertIn("controlled runner failure", result["runs"][0]["error"])

    def test_adaptive_run_records_policy_selection_and_unavailable_prediction(self):
        started = self.manager.start(
            self._request(
                include_adaptive=True,
                adaptive_objective="latency",
                task_count=2,
                device_count=2,
            )
        )
        benchmark = self._wait(started["benchmark_id"])
        result = self.manager.get_results(started["benchmark_id"])
        adaptive_run = next(
            run for run in result["runs"] if run["algorithm"] == "adaptive"
        )

        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(len(result["runs"]), 2)
        self.assertEqual(adaptive_run["scheduling_mode"], "adaptive")
        self.assertIn(adaptive_run["selected_algorithm"], ALGORITHMS)
        self.assertEqual(adaptive_run["adaptive_objective"], "latency")
        self.assertEqual(
            adaptive_run["adaptive_selection"]["selected_algorithm"],
            adaptive_run["selected_algorithm"],
        )
        self.assertEqual(
            adaptive_run["adaptive_selection"]["prediction"]["status"],
            "UNAVAILABLE",
        )
        self.assertEqual(
            adaptive_run["adaptive_selection"]["prediction"]["provenance"],
            "NO_HISTORICAL_RESOURCE_SERIES",
        )
        adaptive_group = next(
            group
            for group in result["summary"]["algorithm_engine_summaries"]
            if group["algorithm"] == "adaptive"
        )
        self.assertEqual(adaptive_group["adaptive_objective"], "latency")

    def test_fault_benchmark_keeps_baseline_and_injected_runs_separate(self):
        started = self.manager.start(
            self._request(
                algorithms=["round_robin"],
                task_count=3,
                device_count=3,
                fault_injections=[
                    {
                        "before_task_id": self.tasks[1]["task_id"],
                        "node_id": self.nodes[0]["node_id"],
                        "available": False,
                    }
                ],
            )
        )
        benchmark = self._wait(started["benchmark_id"])
        result = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(
            {run["fault_scenario"] for run in result["runs"]},
            {"baseline", "fault_injected"},
        )
        self.assertEqual(len(result["runs"]), 2)
        baseline = next(
            run for run in result["runs"] if run["fault_scenario"] == "baseline"
        )
        injected = next(
            run
            for run in result["runs"]
            if run["fault_scenario"] == "fault_injected"
        )
        self.assertEqual(baseline["fault_history"], [])
        self.assertEqual(len(injected["fault_history"]), 1)
        self.assertEqual(
            injected["fault_history"][0]["event"], "NODE_UNAVAILABLE"
        )
        self.assertEqual(
            injected["fault_history"][0]["provenance"],
            "CONTROLLED_SIMULATION_FAULT_INJECTION",
        )
        self.assertEqual(
            {group["fault_scenario"] for group in result["summary"]["algorithm_engine_summaries"]},
            {"baseline", "fault_injected"},
        )
        self.assertEqual(result["summary"]["run_counts"]["configured"], 2)
        runs_csv = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/runs.csv"
        ).get_data(as_text=True)
        self.assertIn("fault_history", runs_csv)
        self.assertIn("CONTROLLED_SIMULATION_FAULT_INJECTION", runs_csv)

    def test_fault_comparison_is_rejected_for_ifogsim2_or_multiple_profiles(self):
        transition = {
            "before_task_id": self.tasks[1]["task_id"],
            "node_id": self.nodes[0]["node_id"],
            "available": False,
        }
        with self.assertRaises(ProviderError):
            self.manager._prepare(
                self._request(
                    engines=["ifogsim2"],
                    task_count=3,
                    device_count=3,
                    fault_injections=[transition],
                )
            )
        with self.assertRaises(ProviderError):
            self.manager._prepare(
                self._request(
                    scale_profiles=[
                        {"name": "one", "task_count": 2, "device_count": 2},
                        {"name": "two", "task_count": 3, "device_count": 3},
                    ],
                    fault_injections=[transition],
                )
            )

    def test_ifogsim2_failure_never_falls_back_to_python(self):
        with patch.object(
            self.lab,
            "run_experiment",
            side_effect=RuntimeError("Java adapter unavailable"),
        ):
            started = self.manager.start(
                self._request(engines=["ifogsim2"])
            )
            benchmark = self._wait(started["benchmark_id"])
        result = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "failed")
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(result["runs"][0]["engine"], "ifogsim2")
        self.assertEqual(result["runs"][0]["status"], "failed")
        self.assertEqual(result["summary"]["run_counts"]["failed"], 1)

    def test_matched_python_and_ifogsim2_run_same_plan_inputs(self):
        runner = self.lab.ifogsim2_runner
        try:
            runner.verify_ready()
        except Exception as exc:
            self.skipTest(f"iFogSim2 adapter is unavailable: {exc}")
        started = self.manager.start(
            self._request(
                engines=["python", "ifogsim2"],
                algorithms=sorted(ALGORITHMS),
                repetitions=1,
                device_count=1,
                task_count=1,
            )
        )
        benchmark = self._wait(started["benchmark_id"])
        result = self.manager.get_results(started["benchmark_id"])
        self.assertEqual(benchmark["status"], "completed")
        self.assertEqual(len(result["runs"]), len(ALGORITHMS) * 2)
        self.assertEqual(
            len(result["summary"]["matched_engine_comparisons"]),
            len(ALGORITHMS),
        )
        self.assertTrue(
            all(
                item["same_placement_plan"] is True
                for item in result["summary"]["matched_engine_comparisons"]
            )
        )
        self.assertEqual(
            {run["algorithm"] for run in result["runs"]},
            ALGORITHMS,
        )
        self.assertTrue(
            all(
                run["workload_fingerprint"]
                == benchmark["configuration"]["workload_fingerprint"]
                for run in result["runs"]
            )
        )
        ifog_runs = [
            run for run in result["runs"] if run["engine"] == "ifogsim2"
        ]
        self.assertTrue(all(run.get("native_result") for run in ifog_runs))
        self.assertTrue(all(run["task_count"] == 1 for run in ifog_runs))
        for run in ifog_runs:
            metrics = run["simulated_metrics"]
            availability = run["metric_availability"]
            self.assertIn("simulated_makespan_ms", metrics)
            self.assertIn("simulated_energy_joules", metrics)
            self.assertIn("network_usage_byte_seconds", metrics)
            self.assertIn(
                availability["simulated_energy_joules"]["status"],
                {"COMPLETE", "INCOMPLETE", "UNAVAILABLE"},
            )
            self.assertIn(
                availability["network_usage_byte_seconds"]["status"],
                {"AVAILABLE", "UNAVAILABLE"},
            )
        self.assertTrue(
            all(
                (run.get("provenance_details") or {}).get("topology_source")
                == "MODELED_SIMULATED_TOPOLOGY"
                for run in ifog_runs
            )
        )
        runs_csv = self.client.get(
            f"/api/virtual-fog/benchmarks/{started['benchmark_id']}/runs.csv"
        )
        self.assertEqual(runs_csv.status_code, 200)
        runs_csv_text = runs_csv.get_data(as_text=True)
        self.assertIn("topology_source", runs_csv_text)
        self.assertIn("MODELED_SIMULATED_TOPOLOGY", runs_csv_text)

    def test_invalid_engine_selection_is_rejected(self):
        with self.assertRaises(ProviderError):
            self.manager.start(self._request(engines=["unknown"]))
        with self.assertRaises(ProviderError):
            self.manager.start(self._request(requirements=[]))


if __name__ == "__main__":
    unittest.main()
