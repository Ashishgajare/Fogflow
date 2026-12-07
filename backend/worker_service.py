import hashlib
import hmac
import json
import math
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

from real_world import ProviderError


EXECUTION_STATES = {
    "QUEUED",
    "DISPATCHED",
    "RUNNING",
    "COMPLETED",
    "FAILED",
    "TIMED_OUT",
    "CANCELLED",
}
TERMINAL_STATES = {"COMPLETED", "FAILED", "TIMED_OUT", "CANCELLED"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class WorkerService:
    def __init__(
        self,
        database: Any,
        infrastructure: Any,
        *,
        registration_token: str | None,
        heartbeat_timeout_seconds: int = 45,
        execution_timeout_seconds: int = 120,
        retry_limit: int = 1,
        max_result_bytes: int = 32_768,
    ):
        self.database = database
        self.infrastructure = infrastructure
        self.registration_token = (
            registration_token.strip() if registration_token else None
        )
        self.heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self.execution_timeout_seconds = execution_timeout_seconds
        self.retry_limit = retry_limit
        self.max_result_bytes = max_result_bytes

    def register(
        self, supplied_registration_token: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if not self.registration_token or not hmac.compare_digest(
            supplied_registration_token, self.registration_token
        ):
            raise ProviderError(
                "worker_auth", "Worker registration authentication failed.", 401
            )
        required = {"worker_id", "node_id", "operating_system", "resources"}
        if set(payload) != required:
            raise ProviderError(
                "worker_registry",
                "Registration requires worker_id, node_id, operating_system, and resources.",
                400,
            )
        worker_id, node_id = payload["worker_id"], payload["node_id"]
        operating_system, resources = (
            payload["operating_system"],
            payload["resources"],
        )
        if (
            not isinstance(worker_id, str)
            or not worker_id
            or not worker_id.isascii()
            or len(worker_id) > 100
            or any(not (char.isalnum() or char in "._-") for char in worker_id)
        ):
            raise ProviderError("worker_registry", "worker_id is invalid.", 400)
        if not isinstance(node_id, str) or not node_id or len(node_id) > 100:
            raise ProviderError("worker_registry", "node_id is invalid.", 400)
        if not isinstance(operating_system, str) or operating_system not in {
            "Windows",
            "Linux",
        }:
            raise ProviderError(
                "worker_registry",
                "Only Windows and Linux workers are supported.",
                400,
            )
        validated_resources = self._validate_resources(resources)
        node = next(
            (
                item
                for item in self.infrastructure.list_nodes()["nodes"]
                if item["node_id"] == node_id
            ),
            None,
        )
        if node is None:
            raise ProviderError(
                "worker_registry",
                "Worker node must already be registered in the Real-World node registry.",
                409,
            )
        token = secrets.token_urlsafe(32)
        now = _utc_now()
        try:
            worker = self.database.register_real_worker(
                {
                    "worker_id": worker_id,
                    "node_id": node_id,
                    "operating_system": operating_system,
                    "resources": validated_resources,
                    "token_hash": self._token_hash(token),
                    "registered_at": now,
                    "heartbeat_at": now,
                }
            )
        except sqlite3.IntegrityError as exc:
            if self.database.get_real_worker(worker_id) is not None:
                raise ProviderError(
                    "worker_registry",
                    "Worker ID is already registered; use its existing credential or remove it first.",
                    409,
                ) from exc
            raise ProviderError(
                "worker_registry",
                "A worker is already registered for this Real-World node.",
                409,
            ) from exc
        return {"worker": worker, "worker_token": token}

    def authenticate(self, worker_id: str, bearer_token: str | None) -> dict[str, Any]:
        if not bearer_token:
            raise ProviderError("worker_auth", "Worker bearer token is required.", 401)
        worker = self.database.get_real_worker(worker_id)
        if worker is None:
            raise ProviderError("worker_auth", "Worker is not registered.", 401)
        expected = worker["token_hash"]
        actual = self._token_hash(bearer_token)
        if not hmac.compare_digest(expected, actual):
            raise ProviderError("worker_auth", "Worker authentication failed.", 401)
        return worker

    def heartbeat(
        self, worker_id: str, bearer_token: str | None, resources: dict[str, Any]
    ) -> dict[str, Any]:
        self.authenticate(worker_id, bearer_token)
        validated = self._validate_resources(resources)
        updated = self.database.update_real_worker_heartbeat(
            worker_id,
            validated,
            _utc_now(),
        )
        if not updated:
            raise ProviderError("worker_registry", "Worker registration disappeared.", 404)
        worker = self.database.get_real_worker(worker_id, include_secret=False)
        if worker is None:
            raise ProviderError(
                "worker_registry", "Worker registration disappeared.", 404
            )
        return worker

    def list_workers(self) -> dict[str, Any]:
        workers = self.database.list_real_workers()
        now = datetime.now(timezone.utc)
        output = []
        for worker in workers:
            heartbeat = datetime.fromisoformat(worker["heartbeat_at"])
            age = (now - heartbeat).total_seconds()
            status = (
                "ONLINE"
                if 0 <= age <= self.heartbeat_timeout_seconds
                else "OFFLINE"
            )
            output.append(
                {
                    **worker,
                    "status": status,
                    "heartbeat_age_seconds": max(age, 0),
                    "heartbeat_timeout_seconds": self.heartbeat_timeout_seconds,
                }
            )
        return {"source_mode": "real", "workers": output}

    def claim_task(
        self, worker_id: str, bearer_token: str | None
    ) -> dict[str, Any] | None:
        self.authenticate(worker_id, bearer_token)
        self.reap_expired_executions()
        execution = self.database.claim_real_execution(
            worker_id,
            self.execution_timeout_seconds,
            self.retry_limit,
            _utc_now(),
        )
        if execution is None:
            return None
        task = self.database.get_real_task(execution["task_id"])
        if task is None:
            self.database.finish_real_execution(
                execution["task_id"],
                worker_id,
                "FAILED",
                failure_reason="Associated Real-World task is missing.",
                completed_at=_utc_now(),
            )
            raise ProviderError(
                "worker_dispatch", "Associated Real-World task is missing.", 409
            )
        measurement = self.database.get_real_measurement(
            task["input_measurement_id"]
        )
        if measurement is None:
            self.database.finish_real_execution(
                execution["task_id"],
                worker_id,
                "FAILED",
                failure_reason="Associated real measurement is missing.",
                completed_at=_utc_now(),
            )
            raise ProviderError(
                "worker_dispatch", "Associated real measurement is missing.", 409
            )
        return {
            "execution": execution,
            "task": {
                "task_id": task["task_id"],
                "source_mode": "real",
                "handler": task["task_type"],
                "parameters": {
                    "parameter": measurement["parameter"],
                    "value": measurement["value"],
                    "unit": measurement["unit"],
                    "timestamp_utc": measurement["timestamp_utc"],
                    "station_id": measurement["station_id"],
                },
                "resource_requirements": task["resource_estimate"],
                "requirements_status": "estimated_uncalibrated",
                "timeout_seconds": execution["timeout_seconds"],
                "attempt_count": execution["attempt_count"],
            },
            "worker_id": worker_id,
        }

    def mark_running(
        self,
        worker_id: str,
        bearer_token: str | None,
        task_id: str,
        resources: dict[str, Any],
    ) -> dict[str, Any]:
        self.authenticate(worker_id, bearer_token)
        validated = self._validate_resources(resources)
        if not self.database.start_real_execution(
            task_id, worker_id, validated, _utc_now()
        ):
            raise ProviderError(
                "worker_dispatch",
                "Execution is not dispatched to this worker or has already started.",
                409,
            )
        return self.database.get_real_execution(task_id)

    def report_result(
        self,
        worker_id: str,
        bearer_token: str | None,
        task_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self.authenticate(worker_id, bearer_token)
        required = {"status", "result", "failure_reason", "resources"}
        if set(payload) != required:
            raise ProviderError(
                "worker_execution",
                "Execution report requires status, result, failure_reason, and resources.",
                400,
            )
        status = payload["status"]
        if status not in {"COMPLETED", "FAILED", "TIMED_OUT"}:
            raise ProviderError(
                "worker_execution",
                "Only COMPLETED, FAILED, or TIMED_OUT may be reported.",
                400,
            )
        result = payload["result"]
        failure_reason = payload["failure_reason"]
        if status == "COMPLETED" and failure_reason is not None:
            raise ProviderError(
                "worker_execution",
                "Completed execution cannot include a failure reason.",
                400,
            )
        if status != "COMPLETED" and (
            not isinstance(failure_reason, str)
            or not failure_reason
            or len(failure_reason) > 2_048
        ):
            raise ProviderError(
                "worker_execution",
                "Failed and timed out executions require a non-empty failure reason of at most 2048 characters.",
                400,
            )
        if result is not None and not isinstance(result, (dict, list, str, int, float, bool)):
            raise ProviderError("worker_execution", "result must be JSON serializable.", 400)
        try:
            serialized_result = json.dumps(result, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ProviderError(
                "worker_execution", "result must contain finite JSON values.", 400
            ) from exc
        if len(serialized_result.encode("utf-8")) > self.max_result_bytes:
            raise ProviderError(
                "worker_execution",
                "result exceeds the configured size limit.",
                413,
            )
        validated_resources = self._validate_resources(payload["resources"])
        updated = self.database.finish_real_execution(
            task_id,
            worker_id,
            status,
            result=result,
            failure_reason=failure_reason,
            resources=validated_resources,
            completed_at=_utc_now(),
            max_result_bytes=self.max_result_bytes,
        )
        if not updated:
            raise ProviderError(
                "worker_execution",
                "Execution cannot be completed by this worker in its current state.",
                409,
            )
        execution = self.database.get_real_execution(task_id)
        if status in {"FAILED", "TIMED_OUT"} and execution["attempt_count"] <= self.retry_limit:
            self.database.retry_real_execution(task_id, _utc_now())
            execution = self.database.get_real_execution(task_id)
        return execution

    def reap_expired_executions(self) -> int:
        now = _utc_now()
        offline_before = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp()
            - self.heartbeat_timeout_seconds,
            timezone.utc,
        ).isoformat()
        return self.database.reap_real_executions(
            now,
            offline_before,
            self.retry_limit,
        )

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _validate_resources(resources: Any) -> dict[str, Any]:
        fields = {
            "cpu_count",
            "cpu_percent",
            "memory_total_bytes",
            "memory_available_bytes",
            "sampled_at",
        }
        if not isinstance(resources, dict) or set(resources) != fields:
            raise ProviderError(
                "worker_resources",
                "Resource report must contain cpu_count, cpu_percent, memory_total_bytes, memory_available_bytes, and sampled_at.",
                400,
            )
        upper_bounds = {
            "cpu_count": 65_536,
            "cpu_percent": 100,
            "memory_total_bytes": 2**63 - 1,
            "memory_available_bytes": 2**63 - 1,
        }
        for field in (
            "cpu_count",
            "cpu_percent",
            "memory_total_bytes",
            "memory_available_bytes",
        ):
            value = resources[field]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or value < 0
                or value > upper_bounds[field]
                or not math.isfinite(value)
            ):
                raise ProviderError(
                    "worker_resources", f"{field} must be a non-negative number.", 400
                )
        if (
            not isinstance(resources["cpu_count"], int)
            or not isinstance(resources["memory_total_bytes"], int)
            or not isinstance(resources["memory_available_bytes"], int)
            or resources["cpu_count"] < 1
            or resources["memory_total_bytes"] < 1
            or resources["cpu_percent"] > 100
            or resources["memory_available_bytes"] > resources["memory_total_bytes"]
        ):
            raise ProviderError(
                "worker_resources", "Resource report values are out of range.", 400
            )
        if (
            not isinstance(resources["sampled_at"], str)
            or len(resources["sampled_at"]) > 64
        ):
            raise ProviderError(
                "worker_resources", "sampled_at must be a timestamp string.", 400
            )
        try:
            sampled_at = datetime.fromisoformat(
                resources["sampled_at"].replace("Z", "+00:00")
            )
            if sampled_at.utcoffset() is None:
                raise ValueError("Timezone is required.")
        except ValueError as exc:
            raise ProviderError(
                "worker_resources", "sampled_at must be an ISO 8601 timestamp.", 400
            ) from exc
        return resources
