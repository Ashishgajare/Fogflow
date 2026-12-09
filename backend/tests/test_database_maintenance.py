import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from manage_database import backup_database, main as manage_database
from simulation.database import SimulationDatabase


class DatabaseMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "fogflow.sqlite3"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_additive_migration_preserves_legacy_execution_and_is_idempotent(self):
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.execute(
                """
                CREATE TABLE real_task_executions (
                    task_id TEXT PRIMARY KEY,
                    decision_id INTEGER,
                    selected_node_id TEXT,
                    selected_worker_id TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO real_task_executions (task_id, status, created_at)
                VALUES ('legacy-task', 'COMPLETED', '2025-01-01T00:00:00+00:00')
                """
            )
            connection.commit()

        database = SimulationDatabase(str(self.database_path))
        with database.connection() as connection:
            record = connection.execute(
                """
                SELECT task_id, status, source_mode
                FROM real_task_executions WHERE task_id = 'legacy-task'
                """
            ).fetchone()
            migration_count = connection.execute(
                "SELECT COUNT(*) FROM schema_migrations"
            ).fetchone()[0]
            indexes = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA index_list(real_task_executions)"
                ).fetchall()
            }
            task_plan = " ".join(
                row["detail"]
                for row in connection.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT task_id FROM real_tasks
                    WHERE source_mode = 'real'
                    ORDER BY created_at DESC, task_id DESC LIMIT 10
                    """
                ).fetchall()
            )

        self.assertEqual(tuple(record), ("legacy-task", "COMPLETED", "real"))
        self.assertEqual(migration_count, 10)
        self.assertIn("real_task_executions_created", indexes)
        self.assertIn("real_tasks_created", task_plan)

        database.initialize()
        with database.connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM schema_migrations"
                ).fetchone()[0],
                10,
            )
            self.assertIsNotNone(
                connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name = 'real_benchmark_experiments'
                    """
                ).fetchone()
            )
            self.assertIsNotNone(
                connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name = 'virtual_fog_experiments'
                    """
                ).fetchone()
            )
            self.assertIsNotNone(
                connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name = 'virtual_fog_topologies'
                    """
                ).fetchone()
            )
            self.assertIsNotNone(
                connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name = 'ifogsim2_topologies'
                    """
                ).fetchone()
            )

    def test_virtual_fog_metadata_migration_preserves_legacy_rows(self):
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                INSERT INTO schema_migrations VALUES
                    (6, 'virtual-fog-lab-isolated-storage',
                     '2025-01-01T00:00:00+00:00');
                CREATE TABLE virtual_fog_nodes (
                    node_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    hardware_profile TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL
                );
                CREATE TABLE virtual_fog_tasks (
                    task_id TEXT PRIMARY KEY,
                    measurement_id INTEGER NOT NULL,
                    operation TEXT NOT NULL,
                    task_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL,
                    UNIQUE (measurement_id, operation)
                );
                INSERT INTO virtual_fog_nodes VALUES
                    ('vnode-legacy', 'VFOG-EDGE-001', 'heterogeneous',
                     '{"cpu_cores":2}', '2025-01-01T00:00:00+00:00', 'virtual');
                INSERT INTO virtual_fog_tasks VALUES
                    ('vtask-legacy', 42, 'anomaly_analysis',
                     '{"task_id":"vtask-legacy"}',
                     '2025-01-01T00:00:00+00:00', 'virtual');
                """
            )
            connection.commit()

        database = SimulationDatabase(str(self.database_path))
        node = database.list_virtual_fog_nodes()[0]
        task = database.list_virtual_fog_tasks()[0]
        self.assertEqual(node["node_id"], "vnode-legacy")
        self.assertEqual(node["experiment_type"], "REAL_SENSOR_SIMULATED_INFRASTRUCTURE")
        self.assertEqual(node["provenance"], "SIMULATED")
        self.assertEqual(task, {"task_id": "vtask-legacy"})
        with database.connection() as connection:
            task_metadata = connection.execute(
                """
                SELECT experiment_type, provenance
                FROM virtual_fog_tasks WHERE task_id = 'vtask-legacy'
                """
            ).fetchone()
            migration_count = connection.execute(
                "SELECT COUNT(*) FROM schema_migrations"
            ).fetchone()[0]
        self.assertEqual(
            tuple(task_metadata),
            ("REAL_SENSOR_SIMULATED_INFRASTRUCTURE", "SIMULATED"),
        )
        self.assertEqual(migration_count, 10)

    def test_legacy_infrastructure_metrics_gain_missing_columns_without_data_loss(self):
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                INSERT INTO schema_migrations VALUES
                    (1, 'legacy-one', '2025-01-01T00:00:00+00:00'),
                    (2, 'legacy-two', '2025-01-01T00:00:00+00:00'),
                    (3, 'real-node-metrics-provider', '2025-01-01T00:00:00+00:00');
                CREATE TABLE real_compute_nodes (
                    node_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    node_type TEXT NOT NULL,
                    node_exporter_instance TEXT NOT NULL,
                    cadvisor_instance TEXT,
                    source_mode TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    exporter_type TEXT NOT NULL DEFAULT 'node_exporter',
                    metrics_provider TEXT NOT NULL DEFAULT 'prometheus'
                );
                CREATE TABLE real_compute_node_metrics (
                    node_id TEXT PRIMARY KEY,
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
                    container_count INTEGER,
                    sampled_at TEXT,
                    refreshed_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL,
                    network_receive_bytes_per_second REAL,
                    network_transmit_bytes_per_second REAL
                );
                INSERT INTO real_compute_nodes
                    (node_id, name, node_type, node_exporter_instance,
                     source_mode, created_at, updated_at)
                VALUES
                    ('legacy-node', 'Legacy node', 'physical', 'legacy:9100',
                     'real', '2025-01-01T00:00:00+00:00',
                     '2025-01-01T00:00:00+00:00');
                INSERT INTO real_compute_node_metrics
                    (node_id, cpu_utilization_percent, container_count,
                     refreshed_at, source_mode)
                VALUES ('legacy-node', 17.5, 2,
                        '2025-01-01T00:00:00+00:00', 'real');
                """
            )
            connection.commit()

        database = SimulationDatabase(str(self.database_path))
        node = database.list_real_compute_nodes()[0]
        self.assertEqual(node["cpu_utilization_percent"], 17.5)
        self.assertEqual(node["container_count"], 2)
        self.assertIsNone(node["container_cpu_cores"])
        self.assertIsNone(node["container_memory_bytes"])

        database.initialize()
        with database.connection() as connection:
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(real_compute_node_metrics)"
                ).fetchall()
            }
            self.assertIn("container_cpu_cores", columns)
            self.assertIn("container_memory_bytes", columns)
            self.assertEqual(
                connection.execute(
                    "SELECT cpu_utilization_percent FROM real_compute_node_metrics"
                ).fetchone()[0],
                17.5,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM schema_migrations"
                ).fetchone()[0],
                10,
            )
            self.assertIsNotNone(
                connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name = 'virtual_fog_nodes'
                    """
                ).fetchone()
            )


class DatabaseRetentionAndBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "fogflow.sqlite3"
        self.database = SimulationDatabase(str(self.database_path))
        self._seed_history_and_telemetry()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _seed_history_and_telemetry(self):
        old_time = "2020-01-01T00:00:00+00:00"
        current_time = "2026-12-01T00:00:00+00:00"
        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT INTO simulation_runs
                    (run_id, state, algorithm, workload, weights_json, created_at)
                VALUES ('demo-run', 'completed', 'least_loaded', 'normal', '{}', ?)
                """,
                (old_time,),
            )
            connection.execute(
                """
                INSERT INTO tasks
                    (task_id, run_id, status, arrival_clock, record_json)
                VALUES ('demo-task', 'demo-run', 'completed', 1, ?)
                """,
                (json.dumps({"task_id": "demo-task"}),),
            )
            connection.execute(
                """
                INSERT INTO allocation_decisions
                    (run_id, task_id, algorithm, explanation, candidates_json,
                     decision_clock)
                VALUES ('demo-run', 'demo-task', 'least_loaded',
                        'demo decision', '[]', 1)
                """
            )
            for node_id in ("source", "destination"):
                connection.execute(
                    """
                    INSERT INTO real_compute_nodes
                        (node_id, name, node_type, node_exporter_instance,
                         exporter_type, source_mode, created_at, updated_at)
                    VALUES (?, ?, 'physical', ?, 'node_exporter', 'real', ?, ?)
                    """,
                    (
                        node_id,
                        node_id,
                        f"{node_id}:9100",
                        old_time,
                        old_time,
                    ),
                )
            connection.execute(
                """
                INSERT INTO real_workers
                    (worker_id, node_id, operating_system, token_hash,
                     resources_json, registered_at, heartbeat_at, source_mode)
                VALUES ('worker-1', 'destination', 'Linux', 'hash', '{}', ?, ?, 'real')
                """,
                (current_time, current_time),
            )
            connection.execute(
                """
                INSERT INTO real_sensor_locations
                    (sensor_id, source, source_sensor_id, station_id,
                     station_name, latitude, longitude, source_mode, updated_at)
                VALUES ('sensor-1', 'openaq', 'source-sensor-1', 'station-1',
                        'Station 1', 1, 2, 'real', ?)
                """,
                (old_time,),
            )
            for source_id, timestamp in (
                ("referenced-reading", old_time),
                ("expired-reading", old_time),
                ("current-reading", current_time),
            ):
                connection.execute(
                    """
                    INSERT INTO real_sensor_measurements
                        (sensor_id, source, source_measurement_id, parameter,
                         value, unit, timestamp_utc, source_timestamp, ingested_at,
                         source_mode)
                    VALUES ('sensor-1', 'openaq', ?, 'pm25', 1, 'ug/m3', ?, ?, ?, 'real')
                    """,
                    (source_id, timestamp, timestamp, timestamp),
                )
            connection.execute(
                """
                INSERT INTO real_tasks
                    (task_id, measurement_id, task_type, source_mode, status,
                     task_json, created_at)
                VALUES ('task-1', 1, 'analysis', 'real', 'scheduled', ?, ?)
                """,
                (
                    json.dumps({"task_id": "task-1", "source_mode": "real"}),
                    old_time,
                ),
            )
            connection.execute(
                """
                INSERT INTO real_scheduling_decisions
                    (task_id, algorithm, selected_node_id, status, explanation,
                     requirements_json, input_metrics_json, excluded_nodes_json,
                     candidates_json, created_at, source_mode)
                VALUES ('task-1', 'least_loaded', 'destination', 'scheduled',
                        'seeded history', '{}', '[]', '{}', '[]', ?, 'real')
                """,
                (old_time,),
            )
            connection.execute(
                """
                INSERT INTO real_task_executions
                    (task_id, decision_id, selected_node_id, selected_worker_id,
                     algorithm, status, attempt_count, retry_limit, timeout_seconds,
                     created_at, completed_at, duration_ms, result_json,
                     resource_observations_json, provenance_json, updated_at,
                     source_mode)
                VALUES ('task-1', 1, 'destination', 'worker-1', 'least_loaded',
                        'COMPLETED', 1, 0, 30, ?, ?, 1, '{}', '[]', '{}', ?, 'real')
                """,
                (old_time, old_time, old_time),
            )
            for timestamp in (old_time, current_time):
                connection.execute(
                    """
                    INSERT INTO real_network_measurements
                        (source_node_id, destination_node_id, latency_ms,
                         packet_loss_percent, bandwidth_mbps, timestamp_utc,
                         provenance, status, source_mode)
                    VALUES ('source', 'destination', 1, 0, NULL, ?,
                            'test', 'LIVE', 'real')
                    """,
                    (timestamp,),
                )

    def test_cleanup_deletes_expired_telemetry_only_and_preserves_history(self):
        deleted = self.database.cleanup_expired_telemetry(
            sensor_cutoff_utc="2024-01-01T00:00:00+00:00",
            network_cutoff_utc="2024-01-01T00:00:00+00:00",
            batch_size=1,
        )

        self.assertEqual(
            deleted, {"sensor_measurements": 1, "network_measurements": 1}
        )
        with self.database.connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_sensor_measurements"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_tasks WHERE task_id = 'task-1'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_scheduling_decisions"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_task_executions"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM tasks WHERE run_id = 'demo-run'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM allocation_decisions WHERE run_id = 'demo-run'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(), []
            )

    def test_backup_can_restore_all_modes_and_history(self):
        backup_path = Path(self.temp_dir.name) / "backup.sqlite3"
        restored_path = Path(self.temp_dir.name) / "restored.sqlite3"
        backup_database(self.database_path, backup_path)

        with closing(sqlite3.connect(backup_path)) as backup, closing(
            sqlite3.connect(restored_path)
        ) as restored:
            backup.backup(restored)
        restored_database = SimulationDatabase(str(restored_path))
        with restored_database.connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_task_executions"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )

    def test_cleanup_command_backs_up_before_deleting_and_preserves_task_history(self):
        output = io.StringIO()
        with patch("sys.stdout", output):
            exit_code = manage_database(
                [
                    "--database",
                    str(self.database_path),
                    "cleanup",
                    "--sensor-days",
                    "365",
                    "--network-days",
                    "365",
                    "--batch-size",
                    "1",
                ]
            )

        report = json.loads(output.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertTrue(Path(report["backup"]).is_file())
        self.assertEqual(
            report["deleted"],
            {"sensor_measurements": 1, "network_measurements": 1},
        )
        with self.database.connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_tasks WHERE task_id = 'task-1'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM real_task_executions"
                ).fetchone()[0],
                1,
            )


if __name__ == "__main__":
    unittest.main()
