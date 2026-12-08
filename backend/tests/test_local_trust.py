import tempfile
import unittest
from pathlib import Path

from app import create_app


class DashboardAccessTests(unittest.TestCase):
    worker_routes = {
        "/api/real/workers/worker-1/heartbeat": ("POST", {"resources": {}}),
        "/api/real/workers/worker-1/tasks/next": ("GET", None),
        "/api/real/workers/worker-1/tasks/task-1/start": ("POST", {"resources": {}}),
        "/api/real/workers/worker-1/tasks/task-1/result": ("POST", {}),
    }

    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(temporary_directory.name) / "fogflow.sqlite3"),
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": None,
                "MQTT_HOST": None,
                "PROMETHEUS_URL": None,
                "FOGFLOW_WORKER_REGISTRATION_TOKEN": "test-registration-token-0123456789",
            }
        )
        self.client = self.app.test_client()

    def test_dashboard_apis_and_mode_switch_require_no_operator_token(self):
        switched = self.client.put("/api/mode", json={"mode": "real"})
        self.assertEqual(switched.status_code, 200)
        for path in (
            "/api/real/sensors/measurements",
            "/api/real/tasks",
            "/api/real/scheduling/decisions",
            "/api/real/workers",
            "/api/real/executions",
            "/api/real/nodes",
            "/api/real/network/links",
            "/api/real/network/interfaces",
            "/api/real/benchmarks",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(
            self.client.put("/api/mode", json={"mode": "demo"}).status_code,
            200,
        )

    def test_worker_endpoints_keep_registration_and_per_worker_authentication(self):
        self.client.put("/api/mode", json={"mode": "real"})
        registration = self.client.post(
            "/api/real/workers/register",
            json={},
            headers={"X-FogFlow-Registration-Token": "wrong"},
        )
        self.assertEqual(registration.status_code, 401)
        for path, (method, body) in self.worker_routes.items():
            with self.subTest(path=path):
                response = self.client.open(path, method=method, json=body)
                self.assertEqual(response.status_code, 401, response.get_json())
                self.assertEqual(response.get_json()["error"]["source"], "worker_auth")

    def test_flask_bind_host_defaults_to_loopback(self):
        self.assertEqual(self.app.config["FOGFLOW_BIND_HOST"], "127.0.0.1")
        configured_app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.app.config["DATABASE"],
                "FOGFLOW_BIND_HOST": "0.0.0.0",
            }
        )
        self.assertEqual(configured_app.config["FOGFLOW_BIND_HOST"], "0.0.0.0")
