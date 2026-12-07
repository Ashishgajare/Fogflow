import tempfile
import unittest
from pathlib import Path

from app import create_app


class LocalTrustTests(unittest.TestCase):
    admin_token = "test-admin-token-0123456789abcdef"
    worker_routes = {
        "/api/real/workers/register": ("POST", {}),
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
                "FOGFLOW_LOCAL_TRUST_MODE": True,
                "FOGFLOW_WORKER_ADMIN_TOKEN": None,
                "FOGFLOW_WORKER_REGISTRATION_TOKEN": "test-registration-token-0123456789",
            }
        )
        self.client = self.app.test_client()

    def switch_to_real(self, **kwargs):
        return self.client.put("/api/mode", json={"mode": "real"}, **kwargs)

    def test_direct_local_clients_can_switch_modes_and_use_dashboard(self):
        response = self.switch_to_real(base_url="http://127.0.0.1:5000")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get("/api/mode/status").json["local_trust_mode"])
        for path in (
            "nodes", "sensors/measurements", "tasks", "scheduling/decisions",
            "workers", "executions", "network/links", "network/interfaces",
            "benchmarks",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(f"/api/real/{path}").status_code, 200)

        self.assertEqual(
            self.client.post("/api/real/executions/missing/cancel").status_code, 409
        )
        self.assertEqual(self.client.put("/api/mode", json={"mode": "demo"}).status_code, 200)

    def test_remote_clients_are_blocked_across_the_dashboard_route_map(self):
        self.app.config["FOGFLOW_WORKER_ADMIN_TOKEN"] = self.admin_token
        protected_routes = set()
        for rule in self.app.url_map.iter_rules():
            if not rule.rule.startswith("/api/") or rule.rule == "/api/health":
                continue
            path = rule.rule
            for argument in rule.arguments:
                path = path.replace(f"<{argument}>", argument.replace("_id", "-1"))
            if path in self.worker_routes:
                continue
            for method in rule.methods - {"OPTIONS", "HEAD"}:
                with self.subTest(method=method, path=path):
                    response = self.client.open(
                        path,
                        method=method,
                        headers={"Authorization": f"Bearer {self.admin_token}"},
                        environ_overrides={"REMOTE_ADDR": "192.168.1.42"},
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json["error"]["source"], "local_trust")
                    protected_routes.add((method, path))
        self.assertIn(("POST", "/api/real/executions/task-1/cancel"), protected_routes)

    def test_rejects_nonlocal_host_origin_and_forwarding_headers(self):
        requests = (
            {"base_url": "http://fogflow.example"},
            {"headers": {"Origin": "https://outside.example"}},
            {"headers": {"Origin": "null"}},
            {"headers": {"X-Forwarded-For": "127.0.0.1"}},
            {"headers": {"Forwarded": "for=192.168.1.42"}},
            {"headers": {"X-Real-IP": "192.168.1.42"}},
        )
        for kwargs in requests:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.switch_to_real(**kwargs).status_code, 403)
        response = self.switch_to_real(headers={"Origin": "http://localhost:5173"})
        self.assertEqual(response.status_code, 200)

    def test_worker_protocol_still_requires_its_own_tokens(self):
        self.assertEqual(self.switch_to_real().status_code, 200)
        for path, (method, body) in self.worker_routes.items():
            with self.subTest(path=path):
                response = self.client.open(path, method=method, json=body)
                self.assertEqual(response.status_code, 401, response.json)
                self.assertEqual(response.json["error"]["source"], "worker_auth")

    def test_disabled_mode_keeps_production_admin_authentication(self):
        self.app.config.update(
            FOGFLOW_LOCAL_TRUST_MODE=False, FOGFLOW_WORKER_ADMIN_TOKEN=self.admin_token
        )
        self.assertFalse(self.client.get("/api/mode/status").json["local_trust_mode"])
        self.assertEqual(self.switch_to_real().status_code, 401)
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        remote = {"REMOTE_ADDR": "192.168.1.42"}
        self.assertEqual(
            self.switch_to_real(headers=headers, environ_overrides=remote).status_code, 200
        )
        self.assertEqual(self.client.get("/api/real/nodes").status_code, 401)
        self.assertEqual(
            self.client.get("/api/real/nodes", headers=headers, environ_overrides=remote).status_code,
            200,
        )

    def test_mode_switch_preserves_isolation(self):
        demo_nodes = self.client.get("/api/nodes").json
        self.assertTrue(demo_nodes["nodes"])
        self.assertEqual(self.client.get("/api/real/nodes").status_code, 409)
        self.assertEqual(self.switch_to_real().status_code, 200)
        self.assertEqual(self.client.get("/api/nodes").status_code, 409)
        self.assertEqual(self.client.get("/api/real/nodes").json["nodes"], [])
        self.assertEqual(self.client.put("/api/mode", json={"mode": "demo"}).status_code, 200)
        self.assertEqual(self.client.get("/api/nodes").json, demo_nodes)
