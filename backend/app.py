import math
import os
from pathlib import Path
import sys

from flask import Flask, jsonify
from flask_cors import CORS

from infrastructure import (
    PrometheusClient,
    RealInfrastructureProvider,
    WindowsPsutilMetricsProvider,
)
from mode_manager import (
    DemoDataProvider,
    ModeManager,
)
from network_monitor import RealNetworkMonitor
from real_scheduling import RealWorldScheduler
from real_world import create_real_world_provider
from simulation.benchmark import BenchmarkManager
from simulation.database import SimulationDatabase
from simulation.engine import SimulationEngine
from simulation.routes import api
from worker_service import WorkerService


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get(
            "FOGFLOW_DATABASE",
            str(Path(app.root_path) / "instance" / "fogflow.sqlite3"),
        ),
        BACKGROUND_SIMULATION=True,
        ADAPTIVE_WEIGHTS={
            "response_time": 0.4,
            "utilization": 0.35,
            "completion_time": 0.25,
        },
        NODE_CONFIGS=None,
        OPENAQ_API_KEY=os.environ.get("OPENAQ_API_KEY"),
        OPENAQ_BASE_URL=os.environ.get(
            "OPENAQ_BASE_URL", "https://api.openaq.org/v3"
        ),
        OPENAQ_TIMEOUT_SECONDS=_environment_float("OPENAQ_TIMEOUT_SECONDS", 10.0),
        OPENAQ_LATITUDE=_environment_coordinate("OPENAQ_LATITUDE", -90, 90),
        OPENAQ_LONGITUDE=_environment_coordinate("OPENAQ_LONGITUDE", -180, 180),
        OPENAQ_RADIUS_METERS=_environment_integer(
            "OPENAQ_RADIUS_METERS", 25_000
        ),
        MQTT_HOST=os.environ.get("MQTT_HOST"),
        MQTT_PORT=_environment_integer("MQTT_PORT", 1883),
        MQTT_SENSOR_TOPIC=os.environ.get(
            "MQTT_SENSOR_TOPIC", "fogflow/sensors/+/measurements"
        ),
        PROMETHEUS_URL=os.environ.get("PROMETHEUS_URL"),
        PROMETHEUS_BEARER_TOKEN=os.environ.get("PROMETHEUS_BEARER_TOKEN"),
        PROMETHEUS_TIMEOUT_SECONDS=_environment_float(
            "PROMETHEUS_TIMEOUT_SECONDS", 10.0
        ),
        PROMETHEUS_NODE_EXPORTER_JOB=os.environ.get(
            "PROMETHEUS_NODE_EXPORTER_JOB", "node_exporter"
        ),
        PROMETHEUS_WINDOWS_EXPORTER_JOB=os.environ.get(
            "PROMETHEUS_WINDOWS_EXPORTER_JOB", "windows_exporter"
        ),
        PROMETHEUS_CADVISOR_JOB=os.environ.get(
            "PROMETHEUS_CADVISOR_JOB", "cadvisor"
        ),
        PROMETHEUS_FRESHNESS_SECONDS=_environment_integer(
            "PROMETHEUS_FRESHNESS_SECONDS", 120
        ),
        NETWORK_PROBE_SOURCE_NODE_ID=os.environ.get(
            "NETWORK_PROBE_SOURCE_NODE_ID"
        ),
        NETWORK_FRESHNESS_SECONDS=_environment_integer(
            "NETWORK_FRESHNESS_SECONDS", 120
        ),
        IPERF3_PATH=os.environ.get("IPERF3_PATH", "iperf3"),
        FOGFLOW_WORKER_REGISTRATION_TOKEN=os.environ.get(
            "FOGFLOW_WORKER_REGISTRATION_TOKEN"
        ),
        FOGFLOW_WORKER_ADMIN_TOKEN=os.environ.get("FOGFLOW_WORKER_ADMIN_TOKEN"),
        FOGFLOW_LOCAL_TRUST_MODE=(
            os.environ.get("FOGFLOW_LOCAL_TRUST_MODE", "").strip().lower() == "true"
        ),
        FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS", 45
        ),
        FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS", 120
        ),
        FOGFLOW_WORKER_RETRY_LIMIT=_environment_integer(
            "FOGFLOW_WORKER_RETRY_LIMIT", 1
        ),
    )
    if test_config:
        app.config.update(test_config)
    if (
        app.config["FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_WORKER_RETRY_LIMIT"] < 0
    ):
        raise RuntimeError(
            "Worker heartbeat/execution timeouts must be positive and retry limit non-negative."
        )
    for token_key in (
        "FOGFLOW_WORKER_REGISTRATION_TOKEN",
        "FOGFLOW_WORKER_ADMIN_TOKEN",
    ):
        token_value = app.config.get(token_key)
        if token_value and len(token_value) < 32:
            raise RuntimeError(f"{token_key} must contain at least 32 characters.")

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": [
                    "http://localhost:5173",
                    "http://127.0.0.1:5173",
                ]
            }
        },
    )

    database = SimulationDatabase(app.config["DATABASE"])
    benchmarks = BenchmarkManager(
        database=database,
        node_configs=app.config["NODE_CONFIGS"],
        weights=app.config["ADAPTIVE_WEIGHTS"],
        logger=app.logger,
    )
    engine = SimulationEngine(
        database=database,
        node_configs=app.config["NODE_CONFIGS"],
        adaptive_weights=app.config["ADAPTIVE_WEIGHTS"],
        background_simulation=app.config["BACKGROUND_SIMULATION"],
    )
    local_psutil_provider = (
        WindowsPsutilMetricsProvider(
            database,
            freshness_threshold_seconds=app.config.get(
                "PROMETHEUS_FRESHNESS_SECONDS", 120
            ),
        )
        if sys.platform == "win32"
        else None
    )
    infrastructure = RealInfrastructureProvider(
        database,
        PrometheusClient(
            app.config.get("PROMETHEUS_URL"),
            bearer_token=app.config.get("PROMETHEUS_BEARER_TOKEN"),
            timeout_seconds=app.config.get("PROMETHEUS_TIMEOUT_SECONDS", 10.0),
        ),
        node_exporter_job=app.config.get(
            "PROMETHEUS_NODE_EXPORTER_JOB", "node_exporter"
        ),
        windows_exporter_job=app.config.get(
            "PROMETHEUS_WINDOWS_EXPORTER_JOB", "windows_exporter"
        ),
        cadvisor_job=app.config.get("PROMETHEUS_CADVISOR_JOB", "cadvisor"),
        freshness_threshold_seconds=app.config.get(
            "PROMETHEUS_FRESHNESS_SECONDS", 120
        ),
        local_psutil_provider=local_psutil_provider,
        logger=app.logger,
    )
    network_probe_source_node_id = app.config.get("NETWORK_PROBE_SOURCE_NODE_ID")
    if not network_probe_source_node_id and local_psutil_provider is not None:
        local_nodes = [
            node
            for node in database.list_real_compute_nodes()
            if node["metrics_provider"] == "windows_psutil"
        ]
        if local_nodes:
            network_probe_source_node_id = local_nodes[0]["node_id"]
    network_monitor = RealNetworkMonitor(
        database,
        infrastructure,
        source_node_id=network_probe_source_node_id,
        freshness_threshold_seconds=app.config.get(
            "NETWORK_FRESHNESS_SECONDS", 120
        ),
        iperf3_path=app.config.get("IPERF3_PATH", "iperf3"),
        logger=app.logger,
    )
    real_scheduler = RealWorldScheduler(
        database,
        infrastructure,
        network_monitor,
        worker_heartbeat_timeout_seconds=app.config[
            "FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS"
        ],
    )
    real_provider = create_real_world_provider(
        database,
        config=app.config,
        infrastructure=infrastructure,
        network_monitor=network_monitor,
        scheduler=real_scheduler,
        logger=app.logger,
    )
    real_provider.start()
    mode_manager = ModeManager(
        database,
        demo_provider=DemoDataProvider(engine, benchmarks),
        real_provider=real_provider,
    )
    worker_service = WorkerService(
        database,
        infrastructure,
        registration_token=app.config.get("FOGFLOW_WORKER_REGISTRATION_TOKEN"),
        heartbeat_timeout_seconds=app.config[
            "FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS"
        ],
        execution_timeout_seconds=app.config[
            "FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS"
        ],
        retry_limit=app.config["FOGFLOW_WORKER_RETRY_LIMIT"],
    )
    app.extensions["fogflow_database"] = database
    app.extensions["fogflow_engine"] = engine
    app.extensions["fogflow_benchmarks"] = benchmarks
    app.extensions["fogflow_infrastructure"] = infrastructure
    app.extensions["fogflow_network_monitor"] = network_monitor
    app.extensions["fogflow_real_scheduler"] = real_scheduler
    app.extensions["fogflow_worker_service"] = worker_service
    app.extensions["fogflow_mode_manager"] = mode_manager

    app.register_blueprint(api, url_prefix="/api")

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    return app


def _environment_coordinate(
    name: str, minimum: float, maximum: float
) -> float | None:
    value = os.environ.get(name)
    if not value:
        return None
    try:
        coordinate = float(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number.") from exc
    if not math.isfinite(coordinate) or not minimum <= coordinate <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return coordinate


def _environment_integer(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc


def _environment_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = float(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number.") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise RuntimeError(f"{name} must be a positive finite number.")
    return parsed


app = create_app()


if __name__ == "__main__":
    app.run(
        host=(
            "127.0.0.1"
            if app.config["FOGFLOW_LOCAL_TRUST_MODE"]
            else os.environ.get("FOGFLOW_BIND_HOST", "127.0.0.1")
        ),
        port=_environment_integer("FOGFLOW_PORT", 5000),
        debug=False,
    )
