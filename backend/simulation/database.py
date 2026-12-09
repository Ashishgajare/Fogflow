import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator


class SimulationDatabase:
    def __init__(self, database_path: str):
        self.database_path = database_path
        if database_path != ":memory:":
            Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self.connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connection() as connection:
            if self.database_path != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS simulation_runs (
                    run_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    algorithm TEXT NOT NULL,
                    workload TEXT NOT NULL,
                    weights_json TEXT NOT NULL,
                    simulation_clock REAL NOT NULL DEFAULT 0,
                    started_at TEXT,
                    ended_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES simulation_runs(run_id),
                    status TEXT NOT NULL,
                    assigned_node_id TEXT,
                    arrival_clock REAL NOT NULL,
                    completion_clock REAL,
                    record_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS tasks_run_arrival
                    ON tasks(run_id, arrival_clock DESC);
                CREATE INDEX IF NOT EXISTS tasks_run_status
                    ON tasks(run_id, status);
                CREATE TABLE IF NOT EXISTS allocation_decisions (
                    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES simulation_runs(run_id),
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    algorithm TEXT NOT NULL,
                    selected_node_id TEXT,
                    explanation TEXT NOT NULL,
                    candidates_json TEXT NOT NULL,
                    decision_clock REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiment_results (
                    experiment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL UNIQUE REFERENCES simulation_runs(run_id),
                    algorithm TEXT NOT NULL,
                    workload TEXT NOT NULL,
                    task_count INTEGER NOT NULL,
                    completed_count INTEGER NOT NULL,
                    rejected_count INTEGER NOT NULL,
                    average_response_time_ms REAL,
                    results_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS benchmark_runs (
                    benchmark_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    workload TEXT NOT NULL,
                    configuration_json TEXT NOT NULL,
                    workload_json TEXT NOT NULL,
                    current_algorithm TEXT,
                    completed_experiments INTEGER NOT NULL DEFAULT 0,
                    progress_percent REAL NOT NULL DEFAULT 0,
                    simulated_seconds REAL NOT NULL DEFAULT 0,
                    elapsed_seconds REAL NOT NULL DEFAULT 0,
                    results_json TEXT NOT NULL DEFAULT '[]',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_settings (
                    setting_key TEXT PRIMARY KEY,
                    setting_value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS real_sensor_locations (
                    sensor_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    source_sensor_id TEXT NOT NULL,
                    station_id TEXT NOT NULL,
                    station_name TEXT NOT NULL,
                    region TEXT,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    updated_at TEXT NOT NULL,
                    UNIQUE (source, source_sensor_id)
                );
                CREATE TABLE IF NOT EXISTS real_sensor_measurements (
                    measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sensor_id TEXT NOT NULL REFERENCES real_sensor_locations(sensor_id),
                    source TEXT NOT NULL,
                    source_measurement_id TEXT NOT NULL,
                    parameter TEXT NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    source_timestamp TEXT NOT NULL,
                    ingested_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    UNIQUE (source, source_measurement_id)
                );
                CREATE INDEX IF NOT EXISTS real_measurements_timestamp
                    ON real_sensor_measurements(timestamp_utc DESC, measurement_id DESC);
                CREATE INDEX IF NOT EXISTS real_measurements_parameter
                    ON real_sensor_measurements(parameter, timestamp_utc DESC);
                CREATE TABLE IF NOT EXISTS real_tasks (
                    task_id TEXT PRIMARY KEY,
                    measurement_id INTEGER NOT NULL
                        REFERENCES real_sensor_measurements(measurement_id),
                    task_type TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    status TEXT NOT NULL,
                    task_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (measurement_id, task_type)
                );
                CREATE TABLE IF NOT EXISTS real_compute_nodes (
                    node_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    node_type TEXT NOT NULL CHECK (node_type IN ('physical', 'cloud')),
                    node_exporter_instance TEXT NOT NULL UNIQUE,
                    cadvisor_instance TEXT,
                    exporter_type TEXT NOT NULL DEFAULT 'node_exporter'
                        CHECK (exporter_type IN ('node_exporter', 'windows_exporter')),
                    metrics_provider TEXT NOT NULL DEFAULT 'prometheus',
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS real_compute_node_metrics (
                    node_id TEXT PRIMARY KEY
                        REFERENCES real_compute_nodes(node_id) ON DELETE CASCADE,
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
                    network_receive_bytes_per_second REAL,
                    network_transmit_bytes_per_second REAL,
                    container_cpu_cores REAL,
                    container_memory_bytes REAL,
                    container_count INTEGER,
                    sampled_at TEXT,
                    refreshed_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real')
                );
                CREATE TABLE IF NOT EXISTS real_network_measurements (
                    measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_node_id TEXT NOT NULL
                        REFERENCES real_compute_nodes(node_id) ON DELETE CASCADE,
                    destination_node_id TEXT NOT NULL
                        REFERENCES real_compute_nodes(node_id) ON DELETE CASCADE,
                    latency_ms REAL,
                    packet_loss_percent REAL,
                    bandwidth_mbps REAL,
                    timestamp_utc TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK (status IN ('LIVE', 'OFFLINE', 'UNKNOWN')),
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    CHECK (source_node_id != destination_node_id)
                );
                CREATE INDEX IF NOT EXISTS real_network_measurements_latest
                    ON real_network_measurements
                        (source_node_id, destination_node_id, timestamp_utc DESC);
                CREATE TABLE IF NOT EXISTS real_network_interface_samples (
                    node_id TEXT NOT NULL
                        REFERENCES real_compute_nodes(node_id) ON DELETE CASCADE,
                    interface TEXT NOT NULL,
                    bytes_received INTEGER NOT NULL,
                    bytes_sent INTEGER NOT NULL,
                    bytes_received_per_second REAL,
                    bytes_sent_per_second REAL,
                    sampled_at TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                    PRIMARY KEY (node_id, interface)
                );
                CREATE TABLE IF NOT EXISTS real_scheduling_decisions (
                    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL REFERENCES real_tasks(task_id)
                        ON DELETE CASCADE,
                    algorithm TEXT NOT NULL,
                    selected_node_id TEXT REFERENCES real_compute_nodes(node_id)
                        ON DELETE SET NULL,
                    status TEXT NOT NULL CHECK (status IN ('scheduled', 'rejected')),
                    explanation TEXT NOT NULL,
                    requirements_json TEXT NOT NULL,
                    input_metrics_json TEXT NOT NULL,
                    excluded_nodes_json TEXT NOT NULL,
                    candidates_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real')
                );
                CREATE INDEX IF NOT EXISTS real_scheduling_decisions_task
                    ON real_scheduling_decisions(task_id, decision_id DESC);
                CREATE TABLE IF NOT EXISTS real_workers (
                    worker_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL UNIQUE
                        REFERENCES real_compute_nodes(node_id) ON DELETE CASCADE,
                    operating_system TEXT NOT NULL
                        CHECK (operating_system IN ('Windows', 'Linux')),
                    token_hash TEXT NOT NULL,
                    resources_json TEXT NOT NULL,
                    registered_at TEXT NOT NULL,
                    heartbeat_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real')
                );
                CREATE TABLE IF NOT EXISTS real_task_executions (
                    task_id TEXT PRIMARY KEY REFERENCES real_tasks(task_id)
                        ON DELETE CASCADE,
                    decision_id INTEGER NOT NULL
                        REFERENCES real_scheduling_decisions(decision_id),
                    selected_node_id TEXT NOT NULL
                        REFERENCES real_compute_nodes(node_id) ON DELETE RESTRICT,
                    selected_worker_id TEXT NOT NULL
                        REFERENCES real_workers(worker_id) ON DELETE RESTRICT,
                    algorithm TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN
                        ('QUEUED', 'DISPATCHED', 'RUNNING', 'COMPLETED',
                         'FAILED', 'TIMED_OUT', 'CANCELLED')),
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    retry_limit INTEGER NOT NULL,
                    timeout_seconds INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    dispatched_at TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    duration_ms REAL,
                    result_json TEXT,
                    failure_reason TEXT,
                    resource_observations_json TEXT NOT NULL DEFAULT '[]',
                    provenance_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    source_mode TEXT NOT NULL CHECK (source_mode = 'real')
                );
                CREATE INDEX IF NOT EXISTS real_task_executions_status
                    ON real_task_executions(status, created_at DESC);
                INSERT OR IGNORE INTO app_settings (setting_key, setting_value)
                VALUES ('active_mode', 'demo');
                CREATE INDEX IF NOT EXISTS benchmark_runs_created
                    ON benchmark_runs(created_at DESC);
                """
            )
            SimulationDatabase._ensure_column(
                connection,
                "real_compute_nodes",
                "exporter_type",
                "TEXT NOT NULL DEFAULT 'node_exporter'",
            )
            SimulationDatabase._ensure_column(
                connection,
                "real_compute_nodes",
                "metrics_provider",
                "TEXT NOT NULL DEFAULT 'prometheus'",
            )
            SimulationDatabase._ensure_column(
                connection,
                "real_compute_node_metrics",
                "network_receive_bytes_per_second",
                "REAL",
            )
            SimulationDatabase._ensure_column(
                connection,
                "real_compute_node_metrics",
                "network_transmit_bytes_per_second",
                "REAL",
            )
            self._ensure_column(
                connection,
                "real_compute_node_metrics",
                "container_cpu_cores",
                "REAL",
            )
            self._ensure_column(
                connection,
                "real_compute_node_metrics",
                "container_memory_bytes",
                "REAL",
            )
            self._ensure_column(
                connection,
                "real_task_executions",
                "source_mode",
                "TEXT NOT NULL DEFAULT 'real' CHECK (source_mode = 'real')",
            )
            self._apply_migrations(connection)

    @staticmethod
    def _apply_migrations(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        migrations = (
            (
                1,
                "real-task-execution-provenance-and-query-indexes",
                (
                    "CREATE INDEX IF NOT EXISTS allocation_decisions_run "
                    "ON allocation_decisions(run_id)",
                    "CREATE INDEX IF NOT EXISTS allocation_decisions_task "
                    "ON allocation_decisions(task_id)",
                    "CREATE INDEX IF NOT EXISTS real_measurements_source_timestamp "
                    "ON real_sensor_measurements(source, timestamp_utc DESC, measurement_id DESC)",
                    "CREATE INDEX IF NOT EXISTS real_measurements_source_ingested "
                    "ON real_sensor_measurements(source, ingested_at DESC)",
                    "CREATE INDEX IF NOT EXISTS real_measurements_sensor "
                    "ON real_sensor_measurements(sensor_id)",
                    "CREATE INDEX IF NOT EXISTS real_tasks_created "
                    "ON real_tasks(created_at DESC, task_id DESC)",
                    "CREATE INDEX IF NOT EXISTS real_network_measurements_timestamp "
                    "ON real_network_measurements(timestamp_utc, measurement_id)",
                    "CREATE INDEX IF NOT EXISTS real_network_measurements_source_latest "
                    "ON real_network_measurements(source_mode, source_node_id, destination_node_id, (bandwidth_mbps IS NULL), timestamp_utc DESC, measurement_id DESC)",
                    "CREATE INDEX IF NOT EXISTS real_workers_heartbeat "
                    "ON real_workers(heartbeat_at DESC, worker_id)",
                    "CREATE INDEX IF NOT EXISTS real_workers_registered "
                    "ON real_workers(registered_at DESC, worker_id)",
                    "CREATE INDEX IF NOT EXISTS real_scheduling_decisions_node "
                    "ON real_scheduling_decisions(selected_node_id)",
                    "CREATE INDEX IF NOT EXISTS real_task_executions_created "
                    "ON real_task_executions(created_at DESC, task_id DESC)",
                    "CREATE INDEX IF NOT EXISTS real_task_executions_decision "
                    "ON real_task_executions(decision_id)",
                    "CREATE INDEX IF NOT EXISTS real_task_executions_node "
                    "ON real_task_executions(selected_node_id)",
                    "CREATE INDEX IF NOT EXISTS real_task_executions_worker "
                    "ON real_task_executions(selected_worker_id)",
                ),
            ),
            (
                2,
                "real-world-benchmark-observations",
                (
                    """
                    CREATE TABLE IF NOT EXISTS real_benchmark_experiments (
                        experiment_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'real'),
                        task_ids_json TEXT NOT NULL,
                        input_snapshot_json TEXT NOT NULL,
                        results_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """,
                    "CREATE INDEX IF NOT EXISTS real_benchmark_experiments_created "
                    "ON real_benchmark_experiments(created_at DESC, experiment_id DESC)",
                ),
            ),
            (
                3,
                "real-node-metrics-provider",
                (
                    "CREATE INDEX IF NOT EXISTS real_compute_nodes_provider "
                    "ON real_compute_nodes(source_mode, metrics_provider)",
                ),
            ),
            (
                4,
                "container-resource-telemetry-columns",
                (),
            ),
            (
                5,
                "real-network-interface-packet-counters",
                (
                    "ALTER TABLE real_network_interface_samples "
                    "ADD COLUMN packets_received INTEGER",
                    "ALTER TABLE real_network_interface_samples "
                    "ADD COLUMN packets_sent INTEGER",
                ),
            ),
            (
                6,
                "virtual-fog-lab-isolated-storage",
                (
                    """
                    CREATE TABLE IF NOT EXISTS virtual_fog_nodes (
                        node_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL UNIQUE,
                        hardware_profile TEXT NOT NULL,
                        config_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        experiment_type TEXT NOT NULL CHECK (
                            experiment_type = 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
                        ),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED')
                    )
                    """,
                    """
                    CREATE TABLE IF NOT EXISTS virtual_fog_tasks (
                        task_id TEXT PRIMARY KEY,
                        measurement_id INTEGER NOT NULL,
                        operation TEXT NOT NULL,
                        task_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        experiment_type TEXT NOT NULL CHECK (
                            experiment_type = 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
                        ),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED'),
                        UNIQUE (measurement_id, operation)
                    )
                    """,
                    """
                    CREATE TABLE IF NOT EXISTS virtual_fog_experiments (
                        experiment_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        experiment_type TEXT NOT NULL CHECK (
                            experiment_type = 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'
                        ),
                        status TEXT NOT NULL,
                        config_json TEXT NOT NULL,
                        source_observations_json TEXT NOT NULL,
                        results_json TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        ended_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED')
                    )
                    """,
                    "CREATE INDEX IF NOT EXISTS virtual_fog_experiments_created "
                    "ON virtual_fog_experiments(created_at DESC, experiment_id DESC)",
                    "CREATE INDEX IF NOT EXISTS virtual_fog_tasks_measurement "
                    "ON virtual_fog_tasks(measurement_id, operation)",
                ),
            ),
            (
                7,
                "virtual-fog-lab-metadata-compatibility",
                (),
            ),
            (
                8,
                "virtual-fog-reproducible-benchmark-suites",
                (
                    """
                    CREATE TABLE IF NOT EXISTS virtual_fog_benchmarks (
                        benchmark_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL CHECK (
                            status IN ('running', 'completed', 'partial', 'failed')
                        ),
                        configuration_json TEXT NOT NULL,
                        workload_json TEXT NOT NULL,
                        source_observations_json TEXT NOT NULL,
                        runs_json TEXT NOT NULL DEFAULT '[]',
                        summary_json TEXT NOT NULL DEFAULT '{}',
                        total_runs INTEGER NOT NULL,
                        completed_runs INTEGER NOT NULL DEFAULT 0,
                        progress_percent REAL NOT NULL DEFAULT 0,
                        current_engine TEXT,
                        current_algorithm TEXT,
                        current_repeat_index INTEGER,
                        error TEXT,
                        started_at TEXT NOT NULL,
                        ended_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED')
                    )
                    """,
                    "CREATE INDEX IF NOT EXISTS virtual_fog_benchmarks_created "
                    "ON virtual_fog_benchmarks(created_at DESC, benchmark_id DESC)",
                ),
            ),
            (
                9,
                "python-simulator-topology-snapshots",
                (
                    """
                    CREATE TABLE IF NOT EXISTS virtual_fog_topologies (
                        topology_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL UNIQUE,
                        topology_json TEXT NOT NULL,
                        layout_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        engine TEXT NOT NULL CHECK (engine = 'python'),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED')
                    )
                    """,
                    "CREATE INDEX IF NOT EXISTS virtual_fog_topologies_updated "
                    "ON virtual_fog_topologies(updated_at DESC, topology_id DESC)",
                ),
            ),
            (
                10,
                "ifogsim2-simulator-topology-snapshots",
                (
                    """
                    CREATE TABLE IF NOT EXISTS ifogsim2_topologies (
                        topology_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL UNIQUE,
                        topology_json TEXT NOT NULL,
                        layout_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL CHECK (source_mode = 'virtual'),
                        engine TEXT NOT NULL CHECK (engine = 'ifogsim2'),
                        provenance TEXT NOT NULL CHECK (provenance = 'SIMULATED')
                    )
                    """,
                    "CREATE INDEX IF NOT EXISTS ifogsim2_topologies_updated "
                    "ON ifogsim2_topologies(updated_at DESC, topology_id DESC)",
                ),
            ),
        )
        applied = {
            int(row["version"])
            for row in connection.execute(
                "SELECT version FROM schema_migrations"
            ).fetchall()
        }
        for version, name, statements in migrations:
            if version in applied:
                continue
            if version == 7:
                SimulationDatabase._ensure_column(
                    connection,
                    "virtual_fog_nodes",
                    "experiment_type",
                    "TEXT NOT NULL DEFAULT 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'",
                )
                SimulationDatabase._ensure_column(
                    connection,
                    "virtual_fog_nodes",
                    "provenance",
                    "TEXT NOT NULL DEFAULT 'SIMULATED'",
                )
                SimulationDatabase._ensure_column(
                    connection,
                    "virtual_fog_tasks",
                    "experiment_type",
                    "TEXT NOT NULL DEFAULT 'REAL_SENSOR_SIMULATED_INFRASTRUCTURE'",
                )
                SimulationDatabase._ensure_column(
                    connection,
                    "virtual_fog_tasks",
                    "provenance",
                    "TEXT NOT NULL DEFAULT 'SIMULATED'",
                )
            else:
                for statement in statements:
                    connection.execute(statement)
            connection.execute(
                """
                INSERT INTO schema_migrations (version, name, applied_at)
                VALUES (?, ?, ?)
                """,
                (version, name, datetime.now(timezone.utc).isoformat()),
            )

    @staticmethod
    def _ensure_column(
        connection: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        existing = {
            row["name"]
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def save_virtual_fog_nodes(
        self, nodes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            for node in nodes:
                connection.execute(
                    """
                    INSERT INTO virtual_fog_nodes
                        (node_id, name, hardware_profile, config_json,
                         created_at, source_mode, experiment_type, provenance)
                    VALUES (?, ?, ?, ?, ?, 'virtual', ?, 'SIMULATED')
                    """,
                    (
                        node["node_id"],
                        node["name"],
                        node["hardware_profile"],
                        json.dumps(node["config"]),
                        node["created_at"],
                        node["experiment_type"],
                    ),
                )
            rows = connection.execute(
                """
                SELECT node_id, name, hardware_profile, config_json, created_at,
                       source_mode, experiment_type, provenance
                FROM virtual_fog_nodes ORDER BY name
                """
            ).fetchall()
        return [
            {
                **dict(row),
                "config": json.loads(row["config_json"]),
            }
            for row in rows
        ]

    def list_virtual_fog_nodes(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT node_id, name, hardware_profile, config_json, created_at,
                       source_mode, experiment_type, provenance
                FROM virtual_fog_nodes ORDER BY name
                """
            ).fetchall()
        return [
            {
                **dict(row),
                "config": json.loads(row["config_json"]),
            }
            for row in rows
        ]

    def update_virtual_fog_nodes(
        self, nodes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            for node in nodes:
                cursor = connection.execute(
                    """
                    UPDATE virtual_fog_nodes
                    SET hardware_profile = ?, config_json = ?
                    WHERE node_id = ? AND source_mode = 'virtual'
                    """,
                    (
                        node["hardware_profile"],
                        json.dumps(node["config"]),
                        node["node_id"],
                    ),
                )
                if cursor.rowcount != 1:
                    raise ValueError(f"Virtual node {node['node_id']} was not found.")
        return self.list_virtual_fog_nodes()

    def clear_virtual_fog_nodes(self) -> int:
        with self.connection() as connection:
            cursor = connection.execute("DELETE FROM virtual_fog_nodes")
        return cursor.rowcount

    def save_virtual_fog_topology(
        self,
        topology_id: str,
        name: str,
        topology: dict[str, Any],
        layout: dict[str, Any],
        created_at: str,
        updated_at: str,
    ) -> dict[str, Any]:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO virtual_fog_topologies
                    (topology_id, name, topology_json, layout_json,
                     created_at, updated_at, source_mode, engine, provenance)
                VALUES (?, ?, ?, ?, ?, ?, 'virtual', 'python', 'SIMULATED')
                ON CONFLICT(topology_id) DO UPDATE SET
                    name = excluded.name,
                    topology_json = excluded.topology_json,
                    layout_json = excluded.layout_json,
                    updated_at = excluded.updated_at
                """,
                (
                    topology_id,
                    name,
                    json.dumps(topology, allow_nan=False),
                    json.dumps(layout, allow_nan=False),
                    created_at,
                    updated_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM virtual_fog_topologies WHERE topology_id = ?",
                (topology_id,),
            ).fetchone()
        return self._decode_virtual_fog_topology(dict(row))

    def list_virtual_fog_topologies(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM virtual_fog_topologies
                ORDER BY updated_at DESC, topology_id DESC
                """
            ).fetchall()
        return [
            self._decode_virtual_fog_topology(dict(row))
            for row in rows
        ]

    def get_virtual_fog_topology(
        self, topology_id: str
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM virtual_fog_topologies WHERE topology_id = ?",
                (topology_id,),
            ).fetchone()
        return (
            self._decode_virtual_fog_topology(dict(row))
            if row is not None
            else None
        )

    def delete_virtual_fog_topology(self, topology_id: str) -> bool:
        with self.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM virtual_fog_topologies WHERE topology_id = ?",
                (topology_id,),
            )
        return cursor.rowcount == 1

    def save_ifogsim2_topology(
        self,
        topology_id: str,
        name: str,
        topology: dict[str, Any],
        layout: dict[str, Any],
        created_at: str,
        updated_at: str,
    ) -> dict[str, Any]:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO ifogsim2_topologies
                    (topology_id, name, topology_json, layout_json,
                     created_at, updated_at, source_mode, engine, provenance)
                VALUES (?, ?, ?, ?, ?, ?, 'virtual', 'ifogsim2', 'SIMULATED')
                ON CONFLICT(topology_id) DO UPDATE SET
                    name = excluded.name,
                    topology_json = excluded.topology_json,
                    layout_json = excluded.layout_json,
                    updated_at = excluded.updated_at
                """,
                (
                    topology_id,
                    name,
                    json.dumps(topology, allow_nan=False),
                    json.dumps(layout, allow_nan=False),
                    created_at,
                    updated_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM ifogsim2_topologies WHERE topology_id = ?",
                (topology_id,),
            ).fetchone()
        return self._decode_ifogsim2_topology(dict(row))

    def list_ifogsim2_topologies(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM ifogsim2_topologies
                ORDER BY updated_at DESC, topology_id DESC
                """
            ).fetchall()
        return [self._decode_ifogsim2_topology(dict(row)) for row in rows]

    def get_ifogsim2_topology(self, topology_id: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM ifogsim2_topologies WHERE topology_id = ?",
                (topology_id,),
            ).fetchone()
        return (
            self._decode_ifogsim2_topology(dict(row))
            if row is not None
            else None
        )

    def delete_ifogsim2_topology(self, topology_id: str) -> bool:
        with self.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM ifogsim2_topologies WHERE topology_id = ?",
                (topology_id,),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _decode_ifogsim2_topology(topology: dict[str, Any]) -> dict[str, Any]:
        topology["topology"] = json.loads(topology.pop("topology_json"))
        topology["layout"] = json.loads(topology.pop("layout_json"))
        return topology

    def apply_virtual_fog_topology_nodes(
        self, nodes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            for node in nodes:
                connection.execute(
                    """
                    INSERT INTO virtual_fog_nodes
                        (node_id, name, hardware_profile, config_json,
                         created_at, source_mode, experiment_type, provenance)
                    VALUES (?, ?, ?, ?, ?, 'virtual',
                            'REAL_SENSOR_SIMULATED_INFRASTRUCTURE', 'SIMULATED')
                    ON CONFLICT(node_id) DO UPDATE SET
                        name = excluded.name,
                        hardware_profile = excluded.hardware_profile,
                        config_json = excluded.config_json
                    """,
                    (
                        node["node_id"],
                        node["name"],
                        node["hardware_profile"],
                        json.dumps(node["config"], allow_nan=False),
                        node["created_at"],
                    ),
                )
        return self.list_virtual_fog_nodes()

    @staticmethod
    def _decode_virtual_fog_topology(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "topology_id": row["topology_id"],
            "name": row["name"],
            "topology": json.loads(row["topology_json"]),
            "layout": json.loads(row["layout_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "source_mode": row["source_mode"],
            "engine": row["engine"],
            "provenance": row["provenance"],
        }

    def create_virtual_fog_task(
        self, task: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        with self.connection() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO virtual_fog_tasks
                    (task_id, measurement_id, operation, task_json,
                     created_at, source_mode, experiment_type, provenance)
                VALUES (?, ?, ?, ?, ?, 'virtual', ?, 'SIMULATED')
                """,
                (
                    task["task_id"],
                    task["measurement_id"],
                    task["operation"],
                    json.dumps(task),
                    task["created_at"],
                    task["experiment_type"],
                ),
            )
            row = connection.execute(
                """
                SELECT task_json FROM virtual_fog_tasks
                WHERE measurement_id = ? AND operation = ?
                """,
                (task["measurement_id"], task["operation"]),
            ).fetchone()
        if row is None:
            raise RuntimeError("Virtual task could not be read after persistence.")
        return json.loads(row["task_json"]), cursor.rowcount == 1

    def list_virtual_fog_tasks(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT task_json FROM virtual_fog_tasks
                ORDER BY created_at DESC, task_id DESC LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [json.loads(row["task_json"]) for row in rows]

    def clear_virtual_fog_tasks(self) -> int:
        with self.connection() as connection:
            cursor = connection.execute("DELETE FROM virtual_fog_tasks")
        return cursor.rowcount

    def get_virtual_fog_tasks(
        self, task_ids: list[str]
    ) -> list[dict[str, Any]]:
        if not task_ids:
            return []
        placeholders = ",".join("?" for _ in task_ids)
        with self.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT task_json FROM virtual_fog_tasks
                WHERE task_id IN ({placeholders})
                ORDER BY created_at, task_id
                """,
                task_ids,
            ).fetchall()
        return [json.loads(row["task_json"]) for row in rows]

    def save_virtual_fog_experiment(
        self, experiment: dict[str, Any]
    ) -> dict[str, Any]:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO virtual_fog_experiments
                    (experiment_id, name, experiment_type, status, config_json,
                     source_observations_json, results_json, started_at,
                     ended_at, created_at, source_mode, provenance)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'virtual', 'SIMULATED')
                """,
                (
                    experiment["experiment_id"],
                    experiment["name"],
                    experiment["experiment_type"],
                    experiment["status"],
                    json.dumps(experiment["configuration"]),
                    json.dumps(experiment["source_observations"]),
                    json.dumps(experiment["results"]),
                    experiment["started_at"],
                    experiment["ended_at"],
                    experiment["created_at"],
                ),
            )
        return experiment

    def create_virtual_fog_benchmark(
        self,
        benchmark_id: str,
        *,
        configuration: dict[str, Any],
        workload: list[dict[str, Any]],
        source_observations: list[dict[str, Any]],
        total_runs: int,
        started_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO virtual_fog_benchmarks
                    (benchmark_id, status, configuration_json, workload_json,
                     source_observations_json, total_runs, started_at,
                     created_at, updated_at, source_mode, provenance)
                VALUES (?, 'running', ?, ?, ?, ?, ?, ?, ?, 'virtual', 'SIMULATED')
                """,
                (
                    benchmark_id,
                    json.dumps(configuration, allow_nan=False),
                    json.dumps(workload, allow_nan=False),
                    json.dumps(source_observations, allow_nan=False),
                    total_runs,
                    started_at,
                    started_at,
                    started_at,
                ),
            )

    def update_virtual_fog_benchmark(
        self,
        benchmark_id: str,
        *,
        status: str,
        completed_runs: int,
        progress_percent: float,
        current_engine: str | None,
        current_algorithm: str | None,
        current_repeat_index: int | None,
        runs: list[dict[str, Any]],
        summary: dict[str, Any],
        error: str | None,
        ended_at: str | None,
        updated_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE virtual_fog_benchmarks
                SET status = ?, completed_runs = ?, progress_percent = ?,
                    current_engine = ?, current_algorithm = ?,
                    current_repeat_index = ?, runs_json = ?, summary_json = ?,
                    error = ?, ended_at = ?, updated_at = ?
                WHERE benchmark_id = ?
                """,
                (
                    status,
                    completed_runs,
                    progress_percent,
                    current_engine,
                    current_algorithm,
                    current_repeat_index,
                    json.dumps(runs, allow_nan=False),
                    json.dumps(summary, allow_nan=False),
                    error,
                    ended_at,
                    updated_at,
                    benchmark_id,
                ),
            )

    def get_virtual_fog_benchmark(
        self,
        benchmark_id: str,
        *,
        include_results: bool = False,
        include_workload: bool = False,
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM virtual_fog_benchmarks WHERE benchmark_id = ?",
                (benchmark_id,),
            ).fetchone()
        return (
            self._virtual_fog_benchmark_record(
                row,
                include_results=include_results,
                include_workload=include_workload,
            )
            if row is not None
            else None
        )

    def list_virtual_fog_benchmarks(
        self, *, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM virtual_fog_benchmarks
                ORDER BY created_at DESC, benchmark_id DESC LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [
            self._virtual_fog_benchmark_record(row)
            for row in rows
        ]

    def mark_interrupted_virtual_fog_benchmarks(self, updated_at: str) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE virtual_fog_benchmarks
                SET status = 'failed',
                    error = 'Benchmark worker was interrupted by a server restart.',
                    ended_at = ?, updated_at = ?, current_engine = NULL,
                    current_algorithm = NULL, current_repeat_index = NULL
                WHERE status = 'running'
                """,
                (updated_at, updated_at),
            )

    @staticmethod
    def _virtual_fog_benchmark_record(
        row: sqlite3.Row,
        *,
        include_results: bool = False,
        include_workload: bool = False,
    ) -> dict[str, Any]:
        record = {
            "benchmark_id": row["benchmark_id"],
            "status": row["status"],
            "configuration": json.loads(row["configuration_json"]),
            "summary": json.loads(row["summary_json"]),
            "total_runs": row["total_runs"],
            "completed_runs": row["completed_runs"],
            "progress_percent": row["progress_percent"],
            "current_engine": row["current_engine"],
            "current_algorithm": row["current_algorithm"],
            "current_repeat_index": row["current_repeat_index"],
            "error": row["error"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "source_mode": row["source_mode"],
            "provenance": row["provenance"],
        }
        if include_results:
            record["runs"] = json.loads(row["runs_json"])
            record["source_observations"] = json.loads(
                row["source_observations_json"]
            )
        if include_workload:
            record["canonical_workload"] = json.loads(row["workload_json"])
        return record

    def list_virtual_fog_experiments(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM virtual_fog_experiments
                ORDER BY created_at DESC, experiment_id DESC LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._decode_virtual_fog_experiment(dict(row)) for row in rows]

    def list_ifogsim2_experiments(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM virtual_fog_experiments
                WHERE json_extract(config_json, '$.engine') = 'ifogsim2'
                ORDER BY created_at DESC, experiment_id DESC LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._decode_virtual_fog_experiment(dict(row)) for row in rows]

    def get_virtual_fog_experiment(
        self, experiment_id: str
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM virtual_fog_experiments WHERE experiment_id = ?
                """,
                (experiment_id,),
            ).fetchone()
        return (
            self._decode_virtual_fog_experiment(dict(row))
            if row is not None
            else None
        )

    @staticmethod
    def _decode_virtual_fog_experiment(
        experiment: dict[str, Any]
    ) -> dict[str, Any]:
        experiment["configuration"] = json.loads(experiment.pop("config_json"))
        experiment["configuration"].setdefault("engine", "python")
        experiment["source_observations"] = json.loads(
            experiment.pop("source_observations_json")
        )
        experiment["results"] = json.loads(experiment.pop("results_json"))
        experiment["engine"] = experiment["configuration"].get("engine", "python")
        experiment["admission_model"] = experiment["configuration"].get(
            "admission_model"
        )
        experiment["topology"] = experiment["configuration"].get("topology")
        experiment["provenance_details"] = experiment["configuration"].get(
            "provenance_details"
        )
        experiment["errors"] = experiment["results"].get("errors", [])
        return experiment

    def get_setting(self, key: str) -> str:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT setting_value FROM app_settings WHERE setting_key = ?",
                (key,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Application setting {key!r} is not initialized.")
        return str(row["setting_value"])

    def set_setting(self, key: str, value: str) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO app_settings (setting_key, setting_value)
                VALUES (?, ?)
                ON CONFLICT(setting_key) DO UPDATE SET
                    setting_value = excluded.setting_value
                """,
                (key, value),
            )

    def save_real_measurements(self, measurements: list[dict[str, Any]]) -> int:
        inserted = 0
        with self.connection() as connection:
            for record in measurements:
                if record.get("source_mode") != "real":
                    raise ValueError("Real sensor records must use source_mode='real'.")
                if record.get("source") not in {"openaq", "mqtt"}:
                    raise ValueError("Unsupported real sensor source.")
                connection.execute(
                    """
                    INSERT INTO real_sensor_locations
                        (sensor_id, source, source_sensor_id, station_id,
                         station_name, region, latitude, longitude, source_mode,
                         updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'real', ?)
                    ON CONFLICT(sensor_id) DO UPDATE SET
                        station_name = excluded.station_name,
                        region = excluded.region,
                        latitude = excluded.latitude,
                        longitude = excluded.longitude,
                        updated_at = excluded.updated_at
                    """,
                    (
                        record["sensor_id"],
                        record["source"],
                        record["source_sensor_id"],
                        record["station_id"],
                        record["station_name"],
                        record.get("region"),
                        record["latitude"],
                        record["longitude"],
                        record["ingested_at"],
                    ),
                )
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO real_sensor_measurements
                        (sensor_id, source, source_measurement_id, parameter,
                         value, unit, timestamp_utc, source_timestamp, ingested_at,
                         source_mode)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'real')
                    """,
                    (
                        record["sensor_id"],
                        record["source"],
                        record["source_measurement_id"],
                        record["parameter"],
                        record["value"],
                        record["unit"],
                        record["timestamp_utc"],
                        record["source_timestamp"],
                        record["ingested_at"],
                    ),
                )
                inserted += cursor.rowcount
        return inserted

    def list_real_measurements(
        self,
        *,
        limit: int,
        offset: int,
        source: str | None = None,
        parameter: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        conditions = ["m.source_mode = 'real'"]
        values: list[Any] = []
        if source is not None:
            conditions.append("m.source = ?")
            values.append(source)
        if parameter is not None:
            conditions.append("m.parameter = ?")
            values.append(parameter)
        where = " AND ".join(conditions)
        with self.connection() as connection:
            total = int(
                connection.execute(
                    f"""
                    SELECT COUNT(*) FROM real_sensor_measurements m
                    WHERE {where}
                    """,
                    values,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT m.measurement_id, m.source, m.parameter, m.value, m.unit,
                       m.timestamp_utc, m.source_timestamp, m.ingested_at,
                       m.source_mode, s.sensor_id, s.source_sensor_id,
                       s.station_id, s.station_name, s.region, s.latitude,
                       s.longitude
                FROM real_sensor_measurements m
                JOIN real_sensor_locations s ON s.sensor_id = m.sensor_id
                WHERE {where}
                ORDER BY m.timestamp_utc DESC, m.measurement_id DESC
                LIMIT ? OFFSET ?
                """,
                [*values, limit, offset],
            ).fetchall()
        return [dict(row) for row in rows], total

    def get_real_measurement(self, measurement_id: int) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT m.measurement_id, m.source, m.parameter, m.value, m.unit,
                       m.timestamp_utc, m.source_timestamp, m.ingested_at,
                       m.source_mode, s.sensor_id, s.source_sensor_id,
                       s.station_id, s.station_name, s.region, s.latitude,
                       s.longitude
                FROM real_sensor_measurements m
                JOIN real_sensor_locations s ON s.sensor_id = m.sensor_id
                WHERE m.measurement_id = ? AND m.source_mode = 'real'
                """,
                (measurement_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def create_real_task(self, task: dict[str, Any]) -> dict[str, Any]:
        task_json = json.dumps(task)
        with self.connection() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO real_tasks
                    (task_id, measurement_id, task_type, source_mode, status,
                     task_json, created_at)
                VALUES (?, ?, ?, 'real', ?, ?, ?)
                """,
                (
                    task["task_id"],
                    task["input_measurement_id"],
                    task["task_type"],
                    task["status"],
                    task_json,
                    task["created_at"],
                ),
            )
            row = connection.execute(
                """
                SELECT task_json FROM real_tasks
                WHERE measurement_id = ? AND task_type = ?
                """,
                (task["input_measurement_id"], task["task_type"]),
            ).fetchone()
        if row is None:
            raise RuntimeError("Created real task could not be read back.")
        return json.loads(row["task_json"])

    def get_real_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT task_json FROM real_tasks
                WHERE task_id = ? AND source_mode = 'real'
                """,
                (task_id,),
            ).fetchone()
        return json.loads(row["task_json"]) if row is not None else None

    def list_real_tasks(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT t.task_json, t.status AS persisted_status,
                       m.parameter, m.value, m.unit, m.timestamp_utc,
                       s.sensor_id, s.station_id, s.station_name, s.latitude,
                       s.longitude, m.source AS measurement_source
                FROM real_tasks t
                JOIN real_sensor_measurements m
                    ON m.measurement_id = t.measurement_id
                JOIN real_sensor_locations s ON s.sensor_id = m.sensor_id
                WHERE t.source_mode = 'real'
                ORDER BY t.created_at DESC, t.task_id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        tasks = []
        for row in rows:
            task = json.loads(row["task_json"])
            task["status"] = row["persisted_status"]
            task["input_observation"] = {
                "parameter": row["parameter"],
                "value": row["value"],
                "unit": row["unit"],
                "timestamp_utc": row["timestamp_utc"],
                "sensor_id": row["sensor_id"],
                "station_id": row["station_id"],
                "station_name": row["station_name"],
                "latitude": row["latitude"],
                "longitude": row["longitude"],
                "source": row["measurement_source"],
            }
            tasks.append(task)
        return tasks

    def save_real_scheduling_decision(
        self, decision: dict[str, Any]
    ) -> dict[str, Any]:
        if decision.get("source_mode") != "real":
            raise ValueError("Scheduling decisions must use source_mode='real'.")
        with self.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO real_scheduling_decisions
                    (task_id, algorithm, selected_node_id, status, explanation,
                     requirements_json, input_metrics_json, excluded_nodes_json,
                     candidates_json, created_at, source_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'real')
                """,
                (
                    decision["task_id"],
                    decision["algorithm"],
                    decision["selected_node_id"],
                    decision["status"],
                    decision["explanation"],
                    json.dumps(decision["requirements"]),
                    json.dumps(decision["input_metrics"]),
                    json.dumps(decision["excluded_nodes"]),
                    json.dumps(decision["candidates"]),
                    decision["created_at"],
                ),
            )
            task_row = connection.execute(
                """
                SELECT task_json FROM real_tasks
                WHERE task_id = ? AND source_mode = 'real'
                """,
                (decision["task_id"],),
            ).fetchone()
            if task_row is None:
                raise KeyError("Real task disappeared before decision persistence.")
            task = json.loads(task_row["task_json"])
            task["status"] = decision["status"]
            task["scheduling_decision_id"] = cursor.lastrowid
            task["assigned_node_id"] = decision["selected_node_id"]
            connection.execute(
                """
                UPDATE real_tasks SET status = ?, task_json = ?
                WHERE task_id = ? AND source_mode = 'real'
                """,
                (decision["status"], json.dumps(task), decision["task_id"]),
            )
            row = connection.execute(
                """
                SELECT decision_id, task_id, algorithm, selected_node_id, status,
                       explanation, requirements_json, input_metrics_json,
                       excluded_nodes_json, candidates_json, created_at, source_mode
                FROM real_scheduling_decisions WHERE decision_id = ?
                """,
                (cursor.lastrowid,),
            ).fetchone()
        return self._decode_real_scheduling_decision(dict(row))

    def list_real_scheduling_decisions(
        self,
        *,
        limit: int = 100,
        task_id: str | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT decision_id, task_id, algorithm, selected_node_id, status,
                   explanation, requirements_json, input_metrics_json,
                   excluded_nodes_json, candidates_json, created_at, source_mode
            FROM real_scheduling_decisions
            WHERE source_mode = 'real'
        """
        values: list[Any] = []
        if task_id is not None:
            query += " AND task_id = ?"
            values.append(task_id)
        query += " ORDER BY decision_id DESC LIMIT ? OFFSET ?"
        values.extend((limit, offset))
        with self.connection() as connection:
            rows = connection.execute(query, values).fetchall()
        return [self._decode_real_scheduling_decision(dict(row)) for row in rows]

    @staticmethod
    def _decode_real_scheduling_decision(
        decision: dict[str, Any]
    ) -> dict[str, Any]:
        for field in (
            "requirements",
            "input_metrics",
            "excluded_nodes",
            "candidates",
        ):
            decision[field] = json.loads(decision.pop(f"{field}_json"))
        return decision

    def register_real_worker(self, worker: dict[str, Any]) -> dict[str, Any]:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO real_workers
                    (worker_id, node_id, operating_system, token_hash,
                     resources_json, registered_at, heartbeat_at, source_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'real')
                """,
                (
                    worker["worker_id"],
                    worker["node_id"],
                    worker["operating_system"],
                    worker["token_hash"],
                    json.dumps(worker["resources"]),
                    worker["registered_at"],
                    worker["heartbeat_at"],
                ),
            )
        return self.get_real_worker(worker["worker_id"], include_secret=False)

    def get_real_worker(
        self, worker_id: str, *, include_secret: bool = True
    ) -> dict[str, Any] | None:
        fields = "worker_id, node_id, operating_system, resources_json, registered_at, heartbeat_at"
        if include_secret:
            fields += ", token_hash"
        with self.connection() as connection:
            row = connection.execute(
                f"""
                SELECT {fields} FROM real_workers
                WHERE worker_id = ? AND source_mode = 'real'
                """,
                (worker_id,),
            ).fetchone()
        return self._decode_real_worker(dict(row)) if row is not None else None

    def list_real_workers(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT w.worker_id, w.node_id, n.name AS node_name,
                       w.operating_system, w.resources_json, w.registered_at,
                       w.heartbeat_at
                FROM real_workers w
                JOIN real_compute_nodes n ON n.node_id = w.node_id
                WHERE w.source_mode = 'real'
                ORDER BY w.registered_at DESC
                """
            ).fetchall()
        return [self._decode_real_worker(dict(row)) for row in rows]

    @staticmethod
    def _decode_real_worker(worker: dict[str, Any]) -> dict[str, Any]:
        worker["resources"] = json.loads(worker.pop("resources_json"))
        return worker

    def update_real_worker_heartbeat(
        self, worker_id: str, resources: dict[str, Any], heartbeat_at: str
    ) -> bool:
        with self.connection() as connection:
            cursor = connection.execute(
                """
                UPDATE real_workers
                SET resources_json = ?, heartbeat_at = ?
                WHERE worker_id = ? AND source_mode = 'real'
                """,
                (json.dumps(resources), heartbeat_at, worker_id),
            )
        return cursor.rowcount == 1

    def create_real_execution(self, execution: dict[str, Any]) -> dict[str, Any]:
        with self.connection() as connection:
            decision = connection.execute(
                """
                SELECT selected_node_id, algorithm, status
                FROM real_scheduling_decisions
                WHERE decision_id = ? AND task_id = ? AND source_mode = 'real'
                """,
                (execution["decision_id"], execution["task_id"]),
            ).fetchone()
            worker = connection.execute(
                """
                SELECT node_id FROM real_workers
                WHERE worker_id = ? AND source_mode = 'real'
                """,
                (execution["selected_worker_id"],),
            ).fetchone()
            if (
                decision is None
                or decision["status"] != "scheduled"
                or decision["selected_node_id"] != execution["selected_node_id"]
                or worker is None
                or worker["node_id"] != execution["selected_node_id"]
            ):
                raise ValueError(
                    "Execution worker must be registered on the scheduled node."
                )
            connection.execute(
                """
                INSERT INTO real_task_executions
                    (task_id, decision_id, selected_node_id, selected_worker_id,
                     algorithm, status, attempt_count, retry_limit,
                     timeout_seconds, created_at, provenance_json, updated_at,
                     source_mode)
                VALUES (?, ?, ?, ?, ?, 'QUEUED', 0, ?, ?, ?, ?, ?, 'real')
                """,
                (
                    execution["task_id"],
                    execution["decision_id"],
                    execution["selected_node_id"],
                    execution["selected_worker_id"],
                    decision["algorithm"],
                    execution["retry_limit"],
                    execution["timeout_seconds"],
                    execution["created_at"],
                    json.dumps(execution["provenance"]),
                    execution["created_at"],
                ),
            )
        result = self.get_real_execution(execution["task_id"])
        if result is None:
            raise RuntimeError("Created task execution could not be read back.")
        return result

    def get_real_execution(self, task_id: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM real_task_executions
                WHERE task_id = ? AND source_mode = 'real'
                """,
                (task_id,),
            ).fetchone()
        return self._decode_real_execution(dict(row)) if row is not None else None

    def list_real_executions(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT e.*, n.name AS selected_node_name,
                       w.operating_system AS worker_operating_system
                FROM real_task_executions e
                JOIN real_compute_nodes n ON n.node_id = e.selected_node_id
                JOIN real_workers w ON w.worker_id = e.selected_worker_id
                WHERE e.source_mode = 'real'
                ORDER BY e.created_at DESC, e.task_id DESC LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._decode_real_execution(dict(row)) for row in rows]

    @staticmethod
    def _decode_real_execution(execution: dict[str, Any]) -> dict[str, Any]:
        for field in ("result_json", "resource_observations_json", "provenance_json"):
            raw = execution.pop(field)
            output_field = {
                "result_json": "result",
                "resource_observations_json": "resource_observations",
                "provenance_json": "provenance",
            }[field]
            execution[output_field] = json.loads(raw) if raw is not None else None
        return execution

    def claim_real_execution(
        self,
        worker_id: str,
        timeout_seconds: int,
        retry_limit: int,
        claimed_at: str,
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT task_id FROM real_task_executions
                WHERE status = 'QUEUED' AND selected_worker_id = ?
                  AND attempt_count < ?
                ORDER BY created_at, task_id LIMIT 1
                """,
                (worker_id, retry_limit + 1),
            ).fetchone()
            if row is None:
                return None
            cursor = connection.execute(
                """
                UPDATE real_task_executions
                SET status = 'DISPATCHED', attempt_count = attempt_count + 1,
                    dispatched_at = ?, started_at = NULL, completed_at = NULL,
                    duration_ms = NULL, result_json = NULL, failure_reason = NULL,
                    timeout_seconds = ?, updated_at = ?
                WHERE task_id = ? AND status = 'QUEUED'
                """,
                (claimed_at, timeout_seconds, claimed_at, row["task_id"]),
            )
            if cursor.rowcount != 1:
                return None
            updated = connection.execute(
                "SELECT * FROM real_task_executions WHERE task_id = ?",
                (row["task_id"],),
            ).fetchone()
        return self._decode_real_execution(dict(updated))

    def start_real_execution(
        self,
        task_id: str,
        worker_id: str,
        resources: dict[str, Any],
        started_at: str,
    ) -> bool:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT resource_observations_json FROM real_task_executions
                WHERE task_id = ? AND selected_worker_id = ? AND status = 'DISPATCHED'
                """,
                (task_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            observations = json.loads(row["resource_observations_json"])
            observations.append(
                {"phase": "start", "observed_at": started_at, "resources": resources}
            )
            cursor = connection.execute(
                """
                UPDATE real_task_executions
                SET status = 'RUNNING', started_at = ?,
                    resource_observations_json = ?, updated_at = ?
                WHERE task_id = ? AND selected_worker_id = ? AND status = 'DISPATCHED'
                """,
                (
                    started_at,
                    json.dumps(observations),
                    started_at,
                    task_id,
                    worker_id,
                ),
            )
        return cursor.rowcount == 1

    def finish_real_execution(
        self,
        task_id: str,
        worker_id: str,
        status: str,
        *,
        result: Any = None,
        failure_reason: str | None = None,
        resources: dict[str, Any] | None = None,
        completed_at: str,
        max_result_bytes: int = 32_768,
    ) -> bool:
        if status not in {"COMPLETED", "FAILED", "TIMED_OUT"}:
            raise ValueError("Invalid worker execution terminal status.")
        result_json = json.dumps(result, allow_nan=False) if result is not None else None
        if result_json is not None and len(result_json.encode("utf-8")) > max_result_bytes:
            raise ValueError("Worker result exceeds the configured size limit.")
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT started_at, resource_observations_json
                FROM real_task_executions
                WHERE task_id = ? AND selected_worker_id = ? AND status = 'RUNNING'
                """,
                (task_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            observations = json.loads(row["resource_observations_json"])
            if resources is not None:
                observations.append(
                    {
                        "phase": "completion",
                        "observed_at": completed_at,
                        "resources": resources,
                    }
                )
            started_at = datetime.fromisoformat(row["started_at"])
            completed = datetime.fromisoformat(completed_at)
            duration_ms = max((completed - started_at).total_seconds() * 1000, 0)
            cursor = connection.execute(
                """
                UPDATE real_task_executions
                SET status = ?, completed_at = ?, duration_ms = ?,
                    result_json = ?, failure_reason = ?,
                    resource_observations_json = ?, updated_at = ?
                WHERE task_id = ? AND selected_worker_id = ? AND status = 'RUNNING'
                """,
                (
                    status,
                    completed_at,
                    duration_ms,
                    result_json,
                    failure_reason,
                    json.dumps(observations),
                    completed_at,
                    task_id,
                    worker_id,
                ),
            )
        return cursor.rowcount == 1

    def retry_real_execution(self, task_id: str, updated_at: str) -> bool:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT attempt_count, duration_ms, failure_reason,
                       resource_observations_json
                FROM real_task_executions
                WHERE task_id = ? AND status IN ('FAILED', 'TIMED_OUT')
                  AND attempt_count <= retry_limit
                """,
                (task_id,),
            ).fetchone()
            if row is None:
                return False
            observations = json.loads(row["resource_observations_json"])
            observations.append(
                {
                    "phase": "retry_scheduled",
                    "attempt": row["attempt_count"],
                    "duration_ms": row["duration_ms"],
                    "failure_reason": row["failure_reason"],
                    "observed_at": updated_at,
                }
            )
            cursor = connection.execute(
                """
                UPDATE real_task_executions
                SET status = 'QUEUED', dispatched_at = NULL, started_at = NULL,
                    completed_at = NULL, duration_ms = NULL, result_json = NULL,
                    failure_reason = NULL, resource_observations_json = ?,
                    updated_at = ?
                WHERE task_id = ? AND status IN ('FAILED', 'TIMED_OUT')
                  AND attempt_count <= retry_limit
                """,
                (json.dumps(observations), updated_at, task_id),
            )
        return cursor.rowcount == 1

    def reap_real_executions(
        self, now: str, offline_before: str, retry_limit: int
    ) -> int:
        reaped = 0
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT e.task_id, e.status, e.attempt_count, e.retry_limit,
                       e.timeout_seconds, e.dispatched_at, e.started_at,
                       e.resource_observations_json, e.timeout_seconds,
                       w.heartbeat_at
                FROM real_task_executions e
                JOIN real_workers w ON w.worker_id = e.selected_worker_id
                WHERE e.status IN ('DISPATCHED', 'RUNNING')
                """
            ).fetchall()
            for row in rows:
                reference = row["started_at"] if row["status"] == "RUNNING" else row["dispatched_at"]
                expired = (
                    row["heartbeat_at"] < offline_before
                    or (
                        reference is not None
                        and (
                            datetime.fromisoformat(now)
                            - datetime.fromisoformat(reference)
                        ).total_seconds()
                        > row["timeout_seconds"]
                    )
                )
                if not expired:
                    continue
                exhausted = row["attempt_count"] > min(row["retry_limit"], retry_limit)
                terminal_status = (
                    "TIMED_OUT" if row["status"] == "RUNNING" else "FAILED"
                )
                final_status = terminal_status if exhausted else "QUEUED"
                observations = json.loads(row["resource_observations_json"])
                observations.append(
                    {
                        "phase": "reaped",
                        "observed_at": now,
                        "attempt": row["attempt_count"],
                        "timeout_seconds": row["timeout_seconds"],
                        "previous_status": row["status"],
                        "reason": (
                            "worker heartbeat expired"
                            if row["heartbeat_at"] < offline_before
                            else "execution timeout exceeded"
                        ),
                    }
                )
                cursor = connection.execute(
                    """
                    UPDATE real_task_executions
                    SET status = ?, dispatched_at = NULL, started_at = NULL,
                        completed_at = CASE WHEN ? = 1 THEN ? ELSE NULL END,
                        failure_reason = ?, resource_observations_json = ?,
                        updated_at = ?
                    WHERE task_id = ? AND status = ?
                    """,
                    (
                        final_status,
                        int(exhausted),
                        now,
                        "Worker heartbeat expired or execution exceeded its timeout.",
                        json.dumps(observations),
                        now,
                        row["task_id"],
                        row["status"],
                    ),
                )
                reaped += cursor.rowcount
        return reaped

    def cancel_real_execution(self, task_id: str, updated_at: str) -> bool:
        with self.connection() as connection:
            cursor = connection.execute(
                """
                UPDATE real_task_executions
                SET status = 'CANCELLED', completed_at = ?, updated_at = ?,
                    failure_reason = 'Cancelled by an authenticated administrator.'
                WHERE task_id = ? AND status IN ('QUEUED', 'DISPATCHED')
                """,
                (updated_at, updated_at, task_id),
            )
        return cursor.rowcount == 1

    def latest_real_ingestion(self, source: str) -> str | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT MAX(ingested_at) AS latest_ingested_at
                FROM real_sensor_measurements
                WHERE source = ? AND source_mode = 'real'
                """,
                (source,),
            ).fetchone()
        return row["latest_ingested_at"] if row is not None else None

    def register_real_compute_node(self, node: dict[str, Any]) -> dict[str, Any]:
        now = node.get("updated_at")
        if not isinstance(now, str):
            raise ValueError("A real compute node requires an update timestamp.")
        with self.connection() as connection:
            existing = connection.execute(
                """
                SELECT node_exporter_instance, cadvisor_instance, exporter_type,
                       metrics_provider
                FROM real_compute_nodes WHERE node_id = ?
                """,
                (node["node_id"],),
            ).fetchone()
            if existing is not None and (
                existing["node_exporter_instance"]
                != node["node_exporter_instance"]
                or existing["cadvisor_instance"] != node.get("cadvisor_instance")
                or existing["exporter_type"] != node["exporter_type"]
                or existing["metrics_provider"] != node["metrics_provider"]
            ):
                connection.execute(
                    "DELETE FROM real_compute_node_metrics WHERE node_id = ?",
                    (node["node_id"],),
                )
            connection.execute(
                """
                INSERT INTO real_compute_nodes
                    (node_id, name, node_type, node_exporter_instance,
                     cadvisor_instance, exporter_type, metrics_provider,
                     source_mode, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'real', ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    name = excluded.name,
                    node_type = excluded.node_type,
                    node_exporter_instance = excluded.node_exporter_instance,
                    cadvisor_instance = excluded.cadvisor_instance,
                    exporter_type = excluded.exporter_type,
                    metrics_provider = excluded.metrics_provider,
                    updated_at = excluded.updated_at
                """,
                (
                    node["node_id"],
                    node["name"],
                    node["node_type"],
                    node["node_exporter_instance"],
                    node.get("cadvisor_instance"),
                    node["exporter_type"],
                    node["metrics_provider"],
                    node.get("created_at", now),
                    now,
                ),
            )
        return next(
            item
            for item in self.list_real_compute_nodes()
            if item["node_id"] == node["node_id"]
        )

    def remove_real_compute_node(self, node_id: str) -> bool:
        with self.connection() as connection:
            cursor = connection.execute(
                "DELETE FROM real_compute_nodes WHERE node_id = ?",
                (node_id,),
            )
        return cursor.rowcount > 0

    def list_real_compute_nodes(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT n.node_id, n.name, n.node_type, n.node_exporter_instance,
                       n.cadvisor_instance, n.exporter_type, n.metrics_provider,
                       n.source_mode,
                       n.created_at,
                       n.updated_at, m.node_available, m.cadvisor_available,
                       m.cpu_utilization_percent, m.cpu_cores,
                       m.memory_total_bytes, m.memory_available_bytes,
                       m.memory_used_bytes, m.memory_utilization_percent,
                       m.disk_total_bytes, m.disk_available_bytes,
                       m.disk_used_bytes, m.disk_utilization_percent,
                       m.network_receive_bytes_per_second,
                       m.network_transmit_bytes_per_second,
                       m.container_cpu_cores, m.container_memory_bytes,
                       m.container_count, m.sampled_at, m.refreshed_at
                FROM real_compute_nodes n
                LEFT JOIN real_compute_node_metrics m ON m.node_id = n.node_id
                WHERE n.source_mode = 'real'
                ORDER BY n.node_type, n.name COLLATE NOCASE, n.node_id
                """
            ).fetchall()
        nodes = [dict(row) for row in rows]
        for node in nodes:
            for key in ("node_available", "cadvisor_available"):
                if node[key] is not None:
                    node[key] = bool(node[key])
        return nodes

    def save_real_compute_node_metrics(
        self, metrics: list[dict[str, Any]]
    ) -> None:
        with self.connection() as connection:
            for record in metrics:
                if record.get("source_mode") != "real":
                    raise ValueError("Real node metrics must use source_mode='real'.")
                connection.execute(
                    """
                    INSERT INTO real_compute_node_metrics
                        (node_id, node_available, cadvisor_available,
                         cpu_utilization_percent, cpu_cores, memory_total_bytes,
                         memory_available_bytes, memory_used_bytes,
                         memory_utilization_percent, disk_total_bytes,
                         disk_available_bytes, disk_used_bytes,
                         disk_utilization_percent,
                         network_receive_bytes_per_second,
                         network_transmit_bytes_per_second, container_cpu_cores,
                         container_memory_bytes, container_count, sampled_at,
                         refreshed_at, source_mode)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'real')
                    ON CONFLICT(node_id) DO UPDATE SET
                        node_available = excluded.node_available,
                        cadvisor_available = excluded.cadvisor_available,
                        cpu_utilization_percent = excluded.cpu_utilization_percent,
                        cpu_cores = excluded.cpu_cores,
                        memory_total_bytes = excluded.memory_total_bytes,
                        memory_available_bytes = excluded.memory_available_bytes,
                        memory_used_bytes = excluded.memory_used_bytes,
                        memory_utilization_percent =
                            excluded.memory_utilization_percent,
                        disk_total_bytes = excluded.disk_total_bytes,
                        disk_available_bytes = excluded.disk_available_bytes,
                        disk_used_bytes = excluded.disk_used_bytes,
                        disk_utilization_percent = excluded.disk_utilization_percent,
                        network_receive_bytes_per_second =
                            excluded.network_receive_bytes_per_second,
                        network_transmit_bytes_per_second =
                            excluded.network_transmit_bytes_per_second,
                        container_cpu_cores = excluded.container_cpu_cores,
                        container_memory_bytes = excluded.container_memory_bytes,
                        container_count = excluded.container_count,
                        sampled_at = excluded.sampled_at,
                        refreshed_at = excluded.refreshed_at
                    """,
                    (
                        record["node_id"],
                        record["node_available"],
                        record["cadvisor_available"],
                        record["cpu_utilization_percent"],
                        record["cpu_cores"],
                        record["memory_total_bytes"],
                        record["memory_available_bytes"],
                        record["memory_used_bytes"],
                        record["memory_utilization_percent"],
                        record["disk_total_bytes"],
                        record["disk_available_bytes"],
                        record["disk_used_bytes"],
                        record["disk_utilization_percent"],
                        record["network_receive_bytes_per_second"],
                        record["network_transmit_bytes_per_second"],
                        record["container_cpu_cores"],
                        record["container_memory_bytes"],
                        record["container_count"],
                        record["sampled_at"],
                        record["refreshed_at"],
                    ),
                )

    def latest_real_compute_metrics_refresh(self) -> str | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT MAX(refreshed_at) AS latest_refresh
                FROM real_compute_node_metrics
                WHERE source_mode = 'real'
                """
            ).fetchone()
        return row["latest_refresh"] if row is not None else None

    def latest_real_compute_metrics_refresh_for_provider(
        self, metrics_provider: str
    ) -> str | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT MAX(m.refreshed_at) AS latest_refresh
                FROM real_compute_node_metrics m
                JOIN real_compute_nodes n ON n.node_id = m.node_id
                WHERE m.source_mode = 'real'
                  AND n.source_mode = 'real'
                  AND n.metrics_provider = ?
                """,
                (metrics_provider,),
            ).fetchone()
        return row["latest_refresh"] if row is not None else None

    def save_real_network_measurement(
        self, measurement: dict[str, Any]
    ) -> dict[str, Any]:
        if measurement.get("source_mode") != "real":
            raise ValueError("Network measurements must use source_mode='real'.")
        for field in ("latency_ms", "packet_loss_percent", "bandwidth_mbps"):
            value = measurement.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
            ):
                raise ValueError(f"{field} must be a number or null.")
        if measurement.get("status") not in {"LIVE", "OFFLINE", "UNKNOWN"}:
            raise ValueError("Network measurement status is invalid.")
        with self.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO real_network_measurements
                    (source_node_id, destination_node_id, latency_ms,
                     packet_loss_percent, bandwidth_mbps, timestamp_utc,
                     provenance, status, source_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'real')
                """,
                (
                    measurement["source_node_id"],
                    measurement["destination_node_id"],
                    measurement.get("latency_ms"),
                    measurement.get("packet_loss_percent"),
                    measurement.get("bandwidth_mbps"),
                    measurement["timestamp_utc"],
                    measurement["provenance"],
                    measurement["status"],
                ),
            )
            row = connection.execute(
                """
                SELECT measurement_id, source_node_id, destination_node_id,
                       latency_ms, packet_loss_percent, bandwidth_mbps,
                       timestamp_utc, provenance, status, source_mode
                FROM real_network_measurements WHERE measurement_id = ?
                """,
                (cursor.lastrowid,),
            ).fetchone()
        return dict(row)

    def list_real_network_measurements(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT measurement_id, source_node_id, destination_node_id,
                       latency_ms, packet_loss_percent, bandwidth_mbps,
                       timestamp_utc, provenance, status, source_mode
                FROM (
                    SELECT measurement_id, source_node_id, destination_node_id,
                           latency_ms, packet_loss_percent, bandwidth_mbps,
                           timestamp_utc, provenance, status, source_mode,
                           ROW_NUMBER() OVER (
                               PARTITION BY source_node_id, destination_node_id,
                                   bandwidth_mbps IS NULL
                               ORDER BY timestamp_utc DESC, measurement_id DESC
                           ) AS measurement_rank
                    FROM real_network_measurements
                    WHERE source_mode = 'real'
                )
                WHERE measurement_rank = 1
                ORDER BY timestamp_utc DESC, measurement_id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def save_real_network_interfaces(
        self, samples: list[dict[str, Any]]
    ) -> None:
        with self.connection() as connection:
            for sample in samples:
                if sample.get("source_mode") != "real":
                    raise ValueError("Network interface samples must use source_mode='real'.")
                connection.execute(
                    """
                    INSERT INTO real_network_interface_samples
                        (node_id, interface, bytes_received, bytes_sent,
                         packets_received, packets_sent,
                         bytes_received_per_second, bytes_sent_per_second,
                         sampled_at, provenance, source_mode)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'real')
                    ON CONFLICT(node_id, interface) DO UPDATE SET
                        bytes_received = excluded.bytes_received,
                        bytes_sent = excluded.bytes_sent,
                        packets_received = excluded.packets_received,
                        packets_sent = excluded.packets_sent,
                        bytes_received_per_second =
                            excluded.bytes_received_per_second,
                        bytes_sent_per_second = excluded.bytes_sent_per_second,
                        sampled_at = excluded.sampled_at,
                        provenance = excluded.provenance
                    """,
                    (
                        sample["node_id"],
                        sample["interface"],
                        sample["bytes_received"],
                        sample["bytes_sent"],
                        sample.get("packets_received"),
                        sample.get("packets_sent"),
                        sample["bytes_received_per_second"],
                        sample["bytes_sent_per_second"],
                        sample["sampled_at"],
                        sample["provenance"],
                    ),
                )

    def list_real_network_interfaces(
        self, node_id: str | None = None
    ) -> list[dict[str, Any]]:
        query = """
            SELECT s.node_id, n.name AS node_name, s.interface,
                   s.bytes_received, s.bytes_sent,
                   s.packets_received, s.packets_sent,
                   s.bytes_received_per_second, s.bytes_sent_per_second,
                   s.sampled_at, s.provenance, s.source_mode
            FROM real_network_interface_samples s
            JOIN real_compute_nodes n ON n.node_id = s.node_id
            WHERE s.source_mode = 'real' AND n.source_mode = 'real'
        """
        parameters: tuple[Any, ...] = ()
        if node_id is not None:
            query += " AND s.node_id = ?"
            parameters = (node_id,)
        query += " ORDER BY n.name COLLATE NOCASE, s.interface COLLATE NOCASE"
        with self.connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def cleanup_expired_telemetry(
        self,
        *,
        sensor_cutoff_utc: str | None,
        network_cutoff_utc: str | None,
        batch_size: int = 500,
    ) -> dict[str, int]:
        if not 1 <= batch_size <= 5000:
            raise ValueError("batch_size must be between 1 and 5000.")
        deleted = {"sensor_measurements": 0, "network_measurements": 0}
        while sensor_cutoff_utc is not None:
            with self.connection() as connection:
                rows = connection.execute(
                    """
                    SELECT m.measurement_id
                    FROM real_sensor_measurements m
                    WHERE m.source_mode = 'real'
                      AND m.timestamp_utc < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM real_tasks t
                          WHERE t.measurement_id = m.measurement_id
                      )
                    ORDER BY m.timestamp_utc, m.measurement_id
                    LIMIT ?
                    """,
                    (sensor_cutoff_utc, batch_size),
                ).fetchall()
                if not rows:
                    break
                ids = [int(row["measurement_id"]) for row in rows]
                placeholders = ",".join("?" for _ in ids)
                cursor = connection.execute(
                    f"""
                    DELETE FROM real_sensor_measurements
                    WHERE measurement_id IN ({placeholders})
                      AND source_mode = 'real'
                    """,
                    ids,
                )
                deleted["sensor_measurements"] += cursor.rowcount

        while network_cutoff_utc is not None:
            with self.connection() as connection:
                rows = connection.execute(
                    """
                    SELECT measurement_id
                    FROM real_network_measurements
                    WHERE source_mode = 'real' AND timestamp_utc < ?
                    ORDER BY timestamp_utc, measurement_id
                    LIMIT ?
                    """,
                    (network_cutoff_utc, batch_size),
                ).fetchall()
                if not rows:
                    break
                ids = [int(row["measurement_id"]) for row in rows]
                placeholders = ",".join("?" for _ in ids)
                cursor = connection.execute(
                    f"""
                    DELETE FROM real_network_measurements
                    WHERE measurement_id IN ({placeholders})
                      AND source_mode = 'real'
                    """,
                    ids,
                )
                deleted["network_measurements"] += cursor.rowcount
        return deleted

    def create_benchmark(
        self,
        benchmark_id: str,
        duration_seconds: int,
        workload: str,
        configuration: dict[str, Any],
        task_definitions: list[dict[str, Any]],
        created_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO benchmark_runs
                    (benchmark_id, status, duration_seconds, workload,
                     configuration_json, workload_json, created_at, updated_at)
                VALUES (?, 'running', ?, ?, ?, ?, ?, ?)
                """,
                (
                    benchmark_id,
                    duration_seconds,
                    workload,
                    json.dumps(configuration),
                    json.dumps(task_definitions),
                    created_at,
                    created_at,
                ),
            )

    def update_benchmark(
        self,
        benchmark_id: str,
        *,
        status: str,
        current_algorithm: str | None,
        completed_experiments: int,
        progress_percent: float,
        simulated_seconds: float,
        elapsed_seconds: float,
        results: list[dict[str, Any]],
        error: str | None,
        updated_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE benchmark_runs
                SET status = ?, current_algorithm = ?, completed_experiments = ?,
                    progress_percent = ?, simulated_seconds = ?, elapsed_seconds = ?,
                    results_json = ?, error = ?, updated_at = ?
                WHERE benchmark_id = ?
                """,
                (
                    status,
                    current_algorithm,
                    completed_experiments,
                    progress_percent,
                    simulated_seconds,
                    elapsed_seconds,
                    json.dumps(results),
                    error,
                    updated_at,
                    benchmark_id,
                ),
            )

    def get_benchmark(
        self,
        benchmark_id: str,
        *,
        include_workload: bool = False,
        include_results: bool = False,
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM benchmark_runs WHERE benchmark_id = ?",
                (benchmark_id,),
            ).fetchone()
        return (
            self._benchmark_record(
                row,
                include_workload=include_workload,
                include_results=include_results,
            )
            if row is not None
            else None
        )

    def list_benchmarks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM benchmark_runs
                ORDER BY created_at DESC, benchmark_id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._benchmark_record(row) for row in rows]

    def mark_interrupted_benchmarks(self, updated_at: str) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE benchmark_runs
                SET status = 'failed', current_algorithm = NULL,
                    error = 'Benchmark worker was interrupted by a server restart.',
                    updated_at = ?
                WHERE status = 'running'
                """,
                (updated_at,),
            )

    def create_real_benchmark_experiment(
        self,
        experiment_id: str,
        name: str,
        task_ids: list[str],
        input_snapshot: list[dict[str, Any]],
        results: list[dict[str, Any]],
        created_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO real_benchmark_experiments
                    (experiment_id, name, source_mode, task_ids_json,
                     input_snapshot_json, results_json, created_at)
                VALUES (?, ?, 'real', ?, ?, ?, ?)
                """,
                (
                    experiment_id,
                    name,
                    json.dumps(task_ids),
                    json.dumps(input_snapshot),
                    json.dumps(results),
                    created_at,
                ),
            )

    def list_real_benchmark_experiments(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT experiment_id, name, source_mode, task_ids_json,
                       results_json, created_at
                FROM real_benchmark_experiments
                WHERE source_mode = 'real'
                ORDER BY created_at DESC, experiment_id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "experiment_id": row["experiment_id"],
                "name": row["name"],
                "source_mode": row["source_mode"],
                "task_ids": json.loads(row["task_ids_json"]),
                "results": json.loads(row["results_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_real_benchmark_experiment(
        self, experiment_id: str
    ) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT experiment_id, name, source_mode, task_ids_json,
                       input_snapshot_json, results_json, created_at
                FROM real_benchmark_experiments
                WHERE experiment_id = ? AND source_mode = 'real'
                """,
                (experiment_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "experiment_id": row["experiment_id"],
            "name": row["name"],
            "source_mode": row["source_mode"],
            "task_ids": json.loads(row["task_ids_json"]),
            "input_snapshot": json.loads(row["input_snapshot_json"]),
            "results": json.loads(row["results_json"]),
            "created_at": row["created_at"],
        }

    def get_real_benchmark_execution_samples(
        self, task_ids: list[str]
    ) -> list[dict[str, Any]]:
        if not task_ids:
            return []
        placeholders = ",".join("?" for _ in task_ids)
        with self.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT e.task_id, e.decision_id, e.selected_node_id,
                       e.selected_worker_id, e.algorithm, e.status,
                       e.started_at, e.completed_at, e.duration_ms,
                       e.failure_reason, e.resource_observations_json,
                       e.provenance_json, e.source_mode,
                       d.input_metrics_json, d.requirements_json,
                       d.created_at AS decision_created_at,
                       t.task_json
                FROM real_task_executions e
                JOIN real_scheduling_decisions d
                    ON d.decision_id = e.decision_id
                   AND d.source_mode = 'real'
                JOIN real_tasks t
                    ON t.task_id = e.task_id AND t.source_mode = 'real'
                WHERE e.source_mode = 'real'
                  AND e.task_id IN ({placeholders})
                  AND e.status IN ('COMPLETED', 'FAILED', 'TIMED_OUT', 'CANCELLED')
                ORDER BY e.created_at, e.task_id
                """,
                task_ids,
            ).fetchall()
        samples: list[dict[str, Any]] = []
        for row in rows:
            sample = dict(row)
            sample["resource_observations"] = json.loads(
                sample.pop("resource_observations_json")
            )
            sample["provenance"] = json.loads(sample.pop("provenance_json"))
            sample["input_metrics"] = json.loads(sample.pop("input_metrics_json"))
            sample["requirements"] = json.loads(sample.pop("requirements_json"))
            sample["task"] = json.loads(sample.pop("task_json"))
            samples.append(sample)
        return samples

    @staticmethod
    def _benchmark_record(
        row: sqlite3.Row,
        *,
        include_workload: bool = False,
        include_results: bool = False,
    ) -> dict[str, Any]:
        record = {
            "benchmark_id": row["benchmark_id"],
            "status": row["status"],
            "duration_seconds": row["duration_seconds"],
            "workload": row["workload"],
            "configuration": json.loads(row["configuration_json"]),
            "current_algorithm": row["current_algorithm"],
            "completed_experiments": row["completed_experiments"],
            "progress_percent": row["progress_percent"],
            "simulated_seconds": row["simulated_seconds"],
            "elapsed_seconds": row["elapsed_seconds"],
            "result_count": len(json.loads(row["results_json"])),
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_workload:
            record["workload_tasks"] = json.loads(row["workload_json"])
        if include_results:
            record["results"] = json.loads(row["results_json"])
        return record

    def create_run(
        self,
        run_id: str,
        algorithm: str,
        workload: str,
        weights: dict[str, float],
        created_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO simulation_runs
                    (run_id, state, algorithm, workload, weights_json, created_at)
                VALUES (?, 'idle', ?, ?, ?, ?)
                """,
                (run_id, algorithm, workload, json.dumps(weights), created_at),
            )

    def update_run(
        self,
        run_id: str,
        state: str,
        algorithm: str,
        workload: str,
        weights: dict[str, float],
        simulation_clock: float,
        started_at: str | None,
        ended_at: str | None = None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE simulation_runs
                SET state = ?, algorithm = ?, workload = ?, weights_json = ?,
                    simulation_clock = ?, started_at = ?, ended_at = ?
                WHERE run_id = ?
                """,
                (
                    state,
                    algorithm,
                    workload,
                    json.dumps(weights),
                    simulation_clock,
                    started_at,
                    ended_at,
                    run_id,
                ),
            )

    def save_task(
        self,
        run_id: str,
        record: dict[str, Any],
        arrival_clock: float,
        completion_clock: float | None = None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO tasks
                    (task_id, run_id, status, assigned_node_id, arrival_clock,
                     completion_clock, record_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    assigned_node_id = excluded.assigned_node_id,
                    completion_clock = excluded.completion_clock,
                    record_json = excluded.record_json
                """,
                (
                    record["task_id"],
                    run_id,
                    record["status"],
                    record["assigned_node_id"],
                    arrival_clock,
                    completion_clock,
                    json.dumps(record),
                ),
            )

    def save_decision(
        self,
        run_id: str,
        task_id: str,
        algorithm: str,
        selected_node_id: str | None,
        explanation: str,
        candidates: list[dict[str, Any]],
        decision_clock: float,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO allocation_decisions
                    (run_id, task_id, algorithm, selected_node_id, explanation,
                     candidates_json, decision_clock)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    task_id,
                    algorithm,
                    selected_node_id,
                    explanation,
                    json.dumps(candidates),
                    decision_clock,
                ),
            )

    def save_simulation_batch(
        self,
        run_id: str,
        tasks: list[tuple[dict[str, Any], float, float | None]],
        decisions: list[dict[str, Any]],
    ) -> None:
        with self.connection() as connection:
            connection.executemany(
                """
                INSERT INTO tasks
                    (task_id, run_id, status, assigned_node_id, arrival_clock,
                     completion_clock, record_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    assigned_node_id = excluded.assigned_node_id,
                    completion_clock = excluded.completion_clock,
                    record_json = excluded.record_json
                """,
                [
                    (
                        record["task_id"],
                        run_id,
                        record["status"],
                        record["assigned_node_id"],
                        arrival_clock,
                        completion_clock,
                        json.dumps(record),
                    )
                    for record, arrival_clock, completion_clock in tasks
                ],
            )
            connection.executemany(
                """
                INSERT INTO allocation_decisions
                    (run_id, task_id, algorithm, selected_node_id, explanation,
                     candidates_json, decision_clock)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        run_id,
                        decision["task_id"],
                        decision["algorithm"],
                        decision["selected_node_id"],
                        decision["explanation"],
                        json.dumps(decision["candidates"]),
                        decision["decision_clock"],
                    )
                    for decision in decisions
                ],
            )

    def list_tasks(
        self,
        run_id: str,
        limit: int,
        offset: int,
        status: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        condition = "run_id = ?"
        parameters: list[Any] = [run_id]
        if status is not None:
            condition += " AND status = ?"
            parameters.append(status)
        with self.connection() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) FROM tasks WHERE {condition}", parameters
            ).fetchone()[0]
            rows = connection.execute(
                f"""
                SELECT record_json FROM tasks WHERE {condition}
                ORDER BY arrival_clock DESC, task_id DESC LIMIT ? OFFSET ?
                """,
                [*parameters, limit, offset],
            ).fetchall()
        return [json.loads(row["record_json"]) for row in rows], int(total)

    def finish_experiment(
        self,
        run_id: str,
        algorithm: str,
        workload: str,
        tasks: list[dict[str, Any]],
        created_at: str,
    ) -> None:
        completed = [task for task in tasks if task["status"] == "completed"]
        failed_count = sum(task["status"] == "failed" for task in tasks)
        rejected_count = sum(task["status"] == "rejected" for task in tasks)
        response_times = [
            task["actual_response_time_ms"]
            for task in completed
            if task.get("actual_response_time_ms") is not None
        ]
        average_response = (
            sum(response_times) / len(response_times) if response_times else None
        )
        result = {
            "task_count": len(tasks),
            "completed_count": len(completed),
            "failed_count": failed_count,
            "rejected_count": rejected_count,
            "average_response_time_ms": average_response,
        }
        with self.connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO experiment_results
                    (run_id, algorithm, workload, task_count, completed_count,
                     rejected_count, average_response_time_ms, results_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    algorithm,
                    workload,
                    len(tasks),
                    len(completed),
                    rejected_count,
                    average_response,
                    json.dumps(result),
                    created_at,
                ),
            )
