import argparse
from contextlib import closing
import json
import ipaddress
import math
import multiprocessing
import os
import platform
import queue
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from task_handlers import TaskHandlerError, execute_allowed_task


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resource_snapshot() -> dict[str, Any]:
    cpu_count = psutil.cpu_count(logical=True)
    if cpu_count is None or cpu_count < 1:
        raise RuntimeError("psutil could not determine the logical CPU count.")
    memory = psutil.virtual_memory()
    return {
        "cpu_count": cpu_count,
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "memory_total_bytes": memory.total,
        "memory_available_bytes": memory.available,
        "sampled_at": _utc_now(),
    }


def _handler_process(output: Any, handler: str, parameters: dict[str, Any]) -> None:
    try:
        output.put((True, execute_allowed_task(handler, parameters)))
    except TaskHandlerError as exc:
        output.put((False, str(exc)))


class WorkerLedger:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS task_ledger (
                        task_id TEXT NOT NULL,
                        attempt_number INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        result_json TEXT,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (task_id, attempt_number)
                    )
                    """
                )

    def begin(
        self, task_id: str, attempt_number: int
    ) -> tuple[str, Any, bool]:
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            with connection:
                row = connection.execute(
                    """
                    SELECT status, result_json FROM task_ledger
                    WHERE task_id = ? AND attempt_number = ?
                    """,
                    (task_id, attempt_number),
                ).fetchone()
                if row is None:
                    prior_success = connection.execute(
                        """
                        SELECT result_json FROM task_ledger
                        WHERE task_id = ? AND status = 'COMPLETED'
                        ORDER BY attempt_number DESC LIMIT 1
                        """,
                        (task_id,),
                    ).fetchone()
                    if prior_success is not None:
                        return "COMPLETED", json.loads(prior_success[0]), False
                    prior_running = connection.execute(
                        """
                        SELECT 1 FROM task_ledger
                        WHERE task_id = ? AND status = 'RUNNING' LIMIT 1
                        """,
                        (task_id,),
                    ).fetchone()
                    if prior_running is not None:
                        return "INTERRUPTED", None, False
                    connection.execute(
                        """
                        INSERT INTO task_ledger
                            (task_id, attempt_number, status, updated_at)
                        VALUES (?, ?, 'RUNNING', ?)
                        """,
                        (task_id, attempt_number, _utc_now()),
                    )
                    return "RUNNING", None, True
        if row is None:
            raise RuntimeError("Could not read the worker idempotency ledger.")
        return (
            row[0],
            json.loads(row[1]) if row[1] else None,
            False,
        )

    def complete(self, task_id: str, attempt_number: int, result: Any) -> None:
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            with connection:
                connection.execute(
                    """
                    UPDATE task_ledger SET status = 'COMPLETED', result_json = ?,
                        updated_at = ? WHERE task_id = ? AND attempt_number = ?
                        AND status = 'RUNNING'
                    """,
                    (
                        json.dumps(result, allow_nan=False),
                        _utc_now(),
                        task_id,
                        attempt_number,
                    ),
                )

    def fail(
        self, task_id: str, attempt_number: int, status: str, reason: str
    ) -> None:
        if status not in {"FAILED", "TIMED_OUT"}:
            raise ValueError("Invalid local worker terminal state.")
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            with connection:
                connection.execute(
                    """
                    UPDATE task_ledger SET status = ?, result_json = ?,
                        updated_at = ? WHERE task_id = ? AND attempt_number = ?
                        AND status = 'RUNNING'
                    """,
                    (
                        status,
                        json.dumps({"failure_reason": reason}),
                        _utc_now(),
                        task_id,
                        attempt_number,
                    ),
                )


class WorkerClient:
    def __init__(
        self,
        api_url: str,
        worker_id: str,
        node_id: str,
        token_file: str,
        ledger_file: str,
        registration_token: str | None,
        poll_interval_seconds: float,
        request_timeout_seconds: float,
        heartbeat_interval_seconds: float = 15,
        stop_file: str | None = None,
    ):
        self.api_url = api_url.rstrip("/")
        parsed_url = urllib.parse.urlsplit(self.api_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise ValueError("Worker API URL must be an absolute HTTP(S) URL.")
        if parsed_url.scheme == "http":
            try:
                loopback = ipaddress.ip_address(parsed_url.hostname).is_loopback
            except ValueError:
                loopback = parsed_url.hostname.lower() == "localhost"
            if not loopback:
                raise ValueError(
                    "Worker credentials require HTTPS except for loopback testing."
                )
        self.worker_id = worker_id
        self.node_id = node_id
        self.token_file = Path(token_file)
        self.ledger = WorkerLedger(ledger_file)
        self.registration_token = registration_token
        self.poll_interval_seconds = poll_interval_seconds
        self.request_timeout_seconds = request_timeout_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.stop_file = Path(stop_file) if stop_file else None
        self.stop_event = threading.Event()
        self.token: str | None = None

    def run(self) -> None:
        previous_handlers = {
            signum: signal.getsignal(signum)
            for signum in (signal.SIGINT, signal.SIGTERM)
        }
        for signum in previous_handlers:
            signal.signal(signum, self._request_stop)
        stop_heartbeats = self.stop_event
        heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(stop_heartbeats,),
            daemon=True,
        )
        try:
            self._load_or_register()
            print(f"Worker {self.worker_id} registered for node {self.node_id}.")
            self._heartbeat()
            heartbeat_thread.start()
            while not self._stop_requested():
                try:
                    response = self._request(
                        "GET", f"/api/real/workers/{self.worker_id}/tasks/next"
                    )
                    if self._stop_requested():
                        break
                    if response.get("task") is None:
                        self.stop_event.wait(self.poll_interval_seconds)
                        continue
                    self._execute(response["task"])
                except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
                    print(f"Worker request/execution error: {exc}", file=sys.stderr)
                    self.stop_event.wait(self.poll_interval_seconds)
        finally:
            self.stop_event.set()
            if heartbeat_thread.is_alive():
                heartbeat_thread.join(timeout=self.request_timeout_seconds + 1)
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)
            print(f"Worker {self.worker_id} stopped.")

    def _request_stop(self, *_signal_args: Any) -> None:
        self.stop_event.set()

    def _stop_requested(self) -> bool:
        if self.stop_file is not None and self.stop_file.exists():
            self.stop_event.set()
        return self.stop_event.is_set()

    def _heartbeat_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.wait(self.heartbeat_interval_seconds):
            try:
                self._heartbeat()
            except (urllib.error.URLError, RuntimeError) as exc:
                print(f"Worker heartbeat error: {exc}", file=sys.stderr)

    def _load_or_register(self) -> None:
        if platform.system() not in {"Windows", "Linux"}:
            raise RuntimeError("FogFlow workers support only Windows and Linux.")
        if self.token_file.exists():
            token = self.token_file.read_text(encoding="utf-8").strip()
            if not token:
                raise RuntimeError(f"Worker token file is empty: {self.token_file}")
            self.token = token
            return
        if not self.registration_token:
            raise RuntimeError(
                "Worker token is missing. Set FOGFLOW_WORKER_REGISTRATION_TOKEN "
                "for first-time registration or provide an existing token file."
            )
        response = self._request(
            "POST",
            "/api/real/workers/register",
            {
                "worker_id": self.worker_id,
                "node_id": self.node_id,
                "operating_system": (
                    "Windows" if platform.system() == "Windows" else "Linux"
                ),
                "resources": _resource_snapshot(),
            },
            registration_token=self.registration_token,
        )
        self.token = response["worker_token"]
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(self.token + "\n", encoding="utf-8")
        if platform.system() != "Windows":
            self.token_file.chmod(0o600)
        self.registration_token = None

    def _heartbeat(self) -> None:
        self._request(
            "POST",
            f"/api/real/workers/{self.worker_id}/heartbeat",
            {"resources": _resource_snapshot()},
        )

    def _execute(self, task: dict[str, Any]) -> None:
        task_id = task["task_id"]
        attempt_number = task["attempt_count"]
        started = self._request(
            "POST",
            f"/api/real/workers/{self.worker_id}/tasks/{task_id}/start",
            {"resources": _resource_snapshot()},
        )
        if started.get("execution", {}).get("status") != "RUNNING":
            raise RuntimeError("Backend did not accept the task start transition.")
        ledger_state, cached_result, is_new = self.ledger.begin(
            task_id, attempt_number
        )
        if ledger_state == "COMPLETED":
            self._report(task_id, "COMPLETED", cached_result, None)
            return
        if not is_new:
            if ledger_state in {"FAILED", "TIMED_OUT"}:
                failure_reason = (
                    cached_result.get("failure_reason")
                    if isinstance(cached_result, dict)
                    else None
                )
                self._report(
                    task_id,
                    ledger_state,
                    None,
                    failure_reason or "Worker ledger contains a failed attempt.",
                )
                return
            self._report(
                task_id,
                "FAILED",
                None,
                "A prior attempt is indeterminate; duplicate execution was prevented.",
            )
            return
        output = multiprocessing.get_context("spawn").Queue()
        process = multiprocessing.get_context("spawn").Process(
            target=_handler_process,
            args=(output, task["handler"], task["parameters"]),
        )
        process.start()
        process.join(timeout=task["timeout_seconds"])
        if process.is_alive():
            process.terminate()
            process.join()
            timeout_reason = f"Task exceeded its {task['timeout_seconds']} second timeout."
            self.ledger.fail(
                task_id, attempt_number, "TIMED_OUT", timeout_reason
            )
            self._report(
                task_id,
                "TIMED_OUT",
                None,
                timeout_reason,
            )
            return
        try:
            succeeded, result = output.get_nowait()
        except queue.Empty:
            failure_reason = "Allowlisted handler exited without returning a result."
            self.ledger.fail(task_id, attempt_number, "FAILED", failure_reason)
            self._report(
                task_id,
                "FAILED",
                None,
                failure_reason,
            )
            return
        if not succeeded:
            self.ledger.fail(task_id, attempt_number, "FAILED", str(result))
            self._report(task_id, "FAILED", None, str(result))
            return
        self.ledger.complete(task_id, attempt_number, result)
        self._report(task_id, "COMPLETED", result, None)

    def _report(
        self,
        task_id: str,
        status: str,
        result: Any,
        failure_reason: str | None,
    ) -> None:
        self._request(
            "POST",
            f"/api/real/workers/{self.worker_id}/tasks/{task_id}/result",
            {
                "status": status,
                "result": result,
                "failure_reason": failure_reason,
                "resources": _resource_snapshot(),
            },
        )

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        registration_token: str | None = None,
    ) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        token = self.token
        if registration_token is not None:
            headers["X-FogFlow-Registration-Token"] = registration_token
        elif token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            self.api_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.request_timeout_seconds
            ) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Backend returned HTTP {exc.code}: {body[:1000]}"
            ) from exc
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Backend returned invalid JSON.") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("Backend returned an unexpected response.")
        return parsed


def main() -> None:
    parser = argparse.ArgumentParser(description="FogFlow native worker")
    parser.add_argument("--api-url", default=os.environ.get("FOGFLOW_API_URL"))
    parser.add_argument("--node-id", default=os.environ.get("FOGFLOW_NODE_ID"))
    parser.add_argument(
        "--worker-id",
        default=os.environ.get("FOGFLOW_WORKER_ID"),
    )
    parser.add_argument(
        "--token-file",
        default=os.environ.get(
            "FOGFLOW_WORKER_TOKEN_FILE",
            str(Path.home() / ".fogflow" / "worker-token"),
        ),
    )
    parser.add_argument(
        "--ledger-file",
        default=os.environ.get(
            "FOGFLOW_WORKER_LEDGER_FILE",
            str(Path.home() / ".fogflow" / "worker-ledger.sqlite3"),
        ),
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=float(os.environ.get("FOGFLOW_WORKER_POLL_INTERVAL", "3")),
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=float(os.environ.get("FOGFLOW_WORKER_REQUEST_TIMEOUT", "15")),
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=float(os.environ.get("FOGFLOW_WORKER_HEARTBEAT_INTERVAL", "15")),
    )
    args = parser.parse_args()
    if not args.api_url or not args.node_id or not args.worker_id:
        parser.error(
            "--api-url, --node-id, and --worker-id (or corresponding env vars) are required."
        )
    if (
        not math.isfinite(args.poll_interval)
        or not math.isfinite(args.request_timeout)
        or not math.isfinite(args.heartbeat_interval)
        or args.poll_interval < 1
        or args.request_timeout <= 0
        or args.heartbeat_interval < 1
    ):
        parser.error("poll interval must be >= 1 and request timeout must be positive.")
    client = WorkerClient(
        args.api_url,
        args.worker_id,
        args.node_id,
        args.token_file,
        args.ledger_file,
        os.environ.get("FOGFLOW_WORKER_REGISTRATION_TOKEN"),
        args.poll_interval,
        args.request_timeout,
        args.heartbeat_interval,
        os.environ.get("FOGFLOW_WORKER_STOP_FILE"),
    )
    client.run()


if __name__ == "__main__":
    main()
