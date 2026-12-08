import math
import os
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
import sys

from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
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
from simulation.ifogsim2_engine import IFogSim2ExecutionError, IFogSim2Runner
from simulation.routes import api
from simulation.virtual_fog_benchmark import VirtualFogBenchmarkManager
from simulation.virtual_fog_lab import VirtualFogLab
from worker_service import WorkerService


load_dotenv(Path(__file__).with_name(".env"), override=False)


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
        FOGFLOW_BIND_HOST=os.environ.get("FOGFLOW_BIND_HOST", "127.0.0.1"),
        FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS", 45
        ),
        FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS", 120
        ),
        FOGFLOW_WORKER_RETRY_LIMIT=_environment_integer(
            "FOGFLOW_WORKER_RETRY_LIMIT", 1
        ),
        FOGFLOW_IFOGSIM2_JAVA_EXECUTABLE=os.environ.get(
            "FOGFLOW_IFOGSIM2_JAVA_EXECUTABLE", "java"
        ),
        FOGFLOW_IFOGSIM2_PROCESS_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_IFOGSIM2_PROCESS_TIMEOUT_SECONDS", 120
        ),
        FOGFLOW_IFOGSIM2_SIMULATION_TIMEOUT_SECONDS=_environment_integer(
            "FOGFLOW_IFOGSIM2_SIMULATION_TIMEOUT_SECONDS", 2_000
        ),
        FOGFLOW_IFOGSIM2_MIPS_PER_CORE=_environment_integer(
            "FOGFLOW_IFOGSIM2_MIPS_PER_CORE", 1_000
        ),
        FOGFLOW_IFOGSIM2_BUSY_WATTS_PER_CORE=_environment_float(
            "FOGFLOW_IFOGSIM2_BUSY_WATTS_PER_CORE", 10.0
        ),
        FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE=_environment_float(
            "FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE", 2.0
        ),
        FOGFLOW_IFOGSIM2_PROCESSING_RATE=_environment_float(
            "FOGFLOW_IFOGSIM2_PROCESSING_RATE", 0.0
        ),
        FOGFLOW_CORS_ORIGINS=os.environ.get(
            "FOGFLOW_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ),
        FOGFLOW_REQUEST_LOGGING=_environment_boolean(
            "FOGFLOW_REQUEST_LOGGING", True
        ),
    )
    if test_config:
        app.config.update(test_config)
    if (
        app.config["FOGFLOW_WORKER_HEARTBEAT_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_WORKER_EXECUTION_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_WORKER_RETRY_LIMIT"] < 0
        or app.config["FOGFLOW_IFOGSIM2_PROCESS_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_IFOGSIM2_SIMULATION_TIMEOUT_SECONDS"] < 1
        or app.config["FOGFLOW_IFOGSIM2_MIPS_PER_CORE"] < 1
        or not isinstance(app.config["FOGFLOW_IFOGSIM2_JAVA_EXECUTABLE"], str)
        or not app.config["FOGFLOW_IFOGSIM2_JAVA_EXECUTABLE"].strip()
        or not math.isfinite(app.config["FOGFLOW_IFOGSIM2_BUSY_WATTS_PER_CORE"])
        or not math.isfinite(app.config["FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE"])
        or not math.isfinite(app.config["FOGFLOW_IFOGSIM2_PROCESSING_RATE"])
        or app.config["FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE"] <= 0
        or app.config["FOGFLOW_IFOGSIM2_BUSY_WATTS_PER_CORE"]
        < app.config["FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE"]
        or app.config["FOGFLOW_IFOGSIM2_PROCESSING_RATE"] < 0
    ):
        raise RuntimeError(
            "Worker and iFogSim2 timeouts/conversion values must be valid; busy power must be at least idle power."
        )
    for token_key in ("FOGFLOW_WORKER_REGISTRATION_TOKEN",):
        token_value = app.config.get(token_key)
        if token_value and len(token_value) < 32:
            raise RuntimeError(f"{token_key} must contain at least 32 characters.")

    cors_origins = [
        origin.strip()
        for origin in str(app.config["FOGFLOW_CORS_ORIGINS"]).split(",")
        if origin.strip()
    ]
    CORS(app, resources={r"/api/*": {"origins": cors_origins}})

    database = SimulationDatabase(app.config["DATABASE"])
    ifogsim2_runner = IFogSim2Runner(
        repository_root=Path(app.root_path).parent,
        java_executable=app.config["FOGFLOW_IFOGSIM2_JAVA_EXECUTABLE"],
        process_timeout_seconds=app.config[
            "FOGFLOW_IFOGSIM2_PROCESS_TIMEOUT_SECONDS"
        ],
        simulation_timeout_seconds=app.config[
            "FOGFLOW_IFOGSIM2_SIMULATION_TIMEOUT_SECONDS"
        ],
        mips_per_core=app.config["FOGFLOW_IFOGSIM2_MIPS_PER_CORE"],
        busy_watts_per_core=app.config[
            "FOGFLOW_IFOGSIM2_BUSY_WATTS_PER_CORE"
        ],
        idle_watts_per_core=app.config[
            "FOGFLOW_IFOGSIM2_IDLE_WATTS_PER_CORE"
        ],
        processing_rate=app.config["FOGFLOW_IFOGSIM2_PROCESSING_RATE"],
        logger=app.logger,
    )
    virtual_fog_lab = VirtualFogLab(database, ifogsim2_runner)
    virtual_fog_benchmarks = VirtualFogBenchmarkManager(
        database,
        virtual_fog_lab,
        logger=app.logger,
    )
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
    app.extensions["fogflow_virtual_fog_lab"] = virtual_fog_lab
    app.extensions["fogflow_virtual_fog_benchmarks"] = virtual_fog_benchmarks
    app.extensions["fogflow_ifogsim2_runner"] = ifogsim2_runner
    app.extensions["fogflow_engine"] = engine
    app.extensions["fogflow_benchmarks"] = benchmarks
    app.extensions["fogflow_infrastructure"] = infrastructure
    app.extensions["fogflow_network_monitor"] = network_monitor
    app.extensions["fogflow_real_scheduler"] = real_scheduler
    app.extensions["fogflow_worker_service"] = worker_service
    app.extensions["fogflow_mode_manager"] = mode_manager

    @app.before_request
    def begin_request_trace():
        g.request_started_at = time.perf_counter()
        g.request_id = (
            request.headers.get("X-Request-ID", "").strip()
            or uuid.uuid4().hex
        )[:128]

    @app.after_request
    def add_release_headers(response):
        response.headers["X-Request-ID"] = g.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if app.config["FOGFLOW_REQUEST_LOGGING"]:
            duration_ms = (
                time.perf_counter()
                - getattr(g, "request_started_at", time.perf_counter())
            ) * 1000
            app.logger.info(
                json.dumps(
                    {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "severity": "INFO",
                        "component": "backend",
                        "request_id": g.request_id,
                        "method": request.method,
                        "path": request.path,
                        "status": response.status_code,
                        "duration_ms": round(duration_ms, 3),
                    },
                    sort_keys=True,
                )
            )
        return response

    app.register_blueprint(api, url_prefix="/api")

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    @app.get("/api/status")
    def status():
        database_status = "ok"
        try:
            with database.connection() as connection:
                quick_check = connection.execute("PRAGMA quick_check").fetchone()
            if quick_check is None or str(quick_check[0]).lower() != "ok":
                database_status = "error"
        except Exception:
            database_status = "error"

        java_status = "not_configured"
        try:
            if ifogsim2_runner.verify_ready():
                java_status = "available"
        except IFogSim2ExecutionError as exc:
            java_status = exc.code.lower()
        except Exception:
            java_status = "unavailable"

        workers = database.list_real_workers()
        virtual_benchmarks = database.list_virtual_fog_benchmarks(
            limit=100, offset=0
        )
        running_virtual_benchmarks = sum(
            item["status"] == "running"
            for item in virtual_benchmarks
        )
        demo_benchmark_status = "available"
        demo_running = sum(
            item["status"] == "running"
            for item in benchmarks.list()
        )

        mode_status = mode_manager.status()
        opaq_status = (
            "configured"
            if app.config.get("OPENAQ_API_KEY")
            else "not_configured"
        )
        components = {
            "database": {"status": database_status},
            "openaq": {"status": opaq_status},
            "java_ifogsim2": {"status": java_status},
            "workers": {
                "status": "online"
                if any(worker.get("status") == "ONLINE" for worker in workers)
                else "no_online_workers",
                "registered_count": len(workers),
            },
            "benchmarks": {
                "active_virtual": running_virtual_benchmarks,
                "active_demo": demo_running,
            },
            "virtual_simulation": {
                "status": "available",
                "python_default": True,
            },
            "mode": {
                "status": mode_status["status"],
                "mode": mode_status["mode"],
            },
        }
        overall = "ok" if database_status == "ok" else "degraded"
        return jsonify(
            status=overall,
            components=components,
        ), 200 if overall == "ok" else 503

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


def _environment_boolean(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if not value:
        return default
    normalized = value.strip().lower()
    if normalized not in {"0", "1", "false", "true", "no", "yes"}:
        raise RuntimeError(f"{name} must be true or false.")
    return normalized in {"1", "true", "yes"}


app = create_app()


if __name__ == "__main__":
    app.run(
        host=app.config["FOGFLOW_BIND_HOST"],
        port=_environment_integer("FOGFLOW_PORT", 5000),
        debug=False,
    )
