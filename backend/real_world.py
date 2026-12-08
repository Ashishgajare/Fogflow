import hashlib
import json
import logging
import math
import socket
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from simulation.database import SimulationDatabase


class ProviderError(Exception):
    def __init__(self, source: str, message: str, status_code: int = 502):
        super().__init__(message)
        self.source = source
        self.status_code = status_code


class OpenAQClient:
    def __init__(
        self,
        api_key: str | None,
        *,
        base_url: str = "https://api.openaq.org/v3",
        timeout_seconds: float = 10.0,
        retries: int = 2,
        opener: Any = urllib.request.urlopen,
        sleep: Any = time.sleep,
    ):
        self.api_key = api_key.strip() if api_key else None
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.retries = retries
        self.opener = opener
        self.sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def fetch_measurements(
        self,
        *,
        latitude: float,
        longitude: float,
        radius_meters: int = 25_000,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        _, measurements = self.fetch_locations_and_measurements(
            latitude=latitude,
            longitude=longitude,
            radius_meters=radius_meters,
            page_size=page_size,
        )
        return measurements

    def fetch_locations_and_measurements(
        self,
        *,
        latitude: float,
        longitude: float,
        radius_meters: int = 25_000,
        page_size: int = 100,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        stations, measurements, failed, unprocessed = (
            self.fetch_locations_and_measurements_detailed(
                latitude=latitude,
                longitude=longitude,
                radius_meters=radius_meters,
                page_size=page_size,
            )
        )
        if failed or unprocessed:
            first_failure = failed[0] if failed else None
            raise ProviderError(
                "openaq",
                (
                    first_failure["message"]
                    if first_failure
                    else "OpenAQ did not process all stations because of a rate limit."
                ),
                first_failure["status_code"] if first_failure else 429,
            )
        return stations, measurements

    def fetch_locations_and_measurements_detailed(
        self,
        *,
        latitude: float,
        longitude: float,
        radius_meters: int = 25_000,
        page_size: int = 100,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[str],
    ]:
        if not self.configured:
            raise ProviderError(
                "openaq",
                "OpenAQ is not configured. Set the OPENAQ_API_KEY environment variable.",
                503,
            )
        if not math.isfinite(latitude) or not -90 <= latitude <= 90:
            raise ProviderError("openaq", "OPENAQ_LATITUDE is invalid.", 503)
        if not math.isfinite(longitude) or not -180 <= longitude <= 180:
            raise ProviderError("openaq", "OPENAQ_LONGITUDE is invalid.", 503)
        if not 1 <= radius_meters <= 100_000:
            raise ProviderError(
                "openaq", "OpenAQ radius must be between 1 and 100000 meters.", 400
            )
        if not 1 <= page_size <= 1000:
            raise ProviderError("openaq", "OpenAQ page size is invalid.", 400)

        locations: list[dict[str, Any]] = []
        page = 1
        while True:
            payload = self._get(
                "/locations",
                {
                    "coordinates": f"{latitude},{longitude}",
                    "radius": radius_meters,
                    "limit": page_size,
                    "page": page,
                },
            )
            result_page = self._results(payload, "locations")
            locations.extend(result_page)
            if len(result_page) < page_size:
                break
            page += 1
            if page > 100:
                raise ProviderError(
                    "openaq", "OpenAQ location pagination exceeded 100 pages."
                )

        stations: list[dict[str, Any]] = []
        valid_locations: list[tuple[dict[str, Any], float, float]] = []
        measurements: list[dict[str, Any]] = []
        failed_station_requests: list[dict[str, Any]] = []
        unprocessed_station_ids: list[str] = []
        for location in locations:
            if not isinstance(location, dict):
                continue
            location_id = location.get("id")
            location_name = location.get("name")
            coordinates = location.get("coordinates")
            if (
                isinstance(location_id, bool)
                or not isinstance(location_id, (int, str))
                or not str(location_id).strip()
                or not isinstance(location_name, str)
                or not location_name.strip()
                or not isinstance(coordinates, dict)
            ):
                continue
            station_latitude = self._coordinate(coordinates.get("latitude"), -90, 90)
            station_longitude = self._coordinate(
                coordinates.get("longitude"), -180, 180
            )
            if station_latitude is None or station_longitude is None:
                continue

            valid_locations.append((location, station_latitude, station_longitude))
            stations.append(
                {
                    "station_id": str(location_id),
                    "station_name": location_name,
                    "region": location.get("locality"),
                    "latitude": station_latitude,
                    "longitude": station_longitude,
                }
            )
        for location_index, (location, station_latitude, station_longitude) in enumerate(
            valid_locations
        ):
            location_id = location["id"]
            location_name = location["name"]
            try:
                sensors = self._get_all_results(
                    f"/locations/{location_id}/sensors", "location sensors"
                )
            except ProviderError as exc:
                if exc.status_code in {401, 403}:
                    raise
                failed_station_requests.append(
                    self._station_request_failure(
                        location_id, location_name, "sensors", exc
                    )
                )
                if exc.status_code == 429:
                    unprocessed_station_ids.extend(
                        str(remaining["id"])
                        for remaining, _, _ in valid_locations[location_index + 1 :]
                    )
                    break
                continue
            sensors_by_id = {
                str(sensor["id"]): sensor
                for sensor in sensors
                if isinstance(sensor, dict)
                and sensor.get("id") is not None
                and not isinstance(sensor.get("id"), bool)
            }
            if not sensors_by_id:
                continue
            try:
                latest = self._get_all_results(
                    f"/locations/{location_id}/latest", "latest measurements"
                )
            except ProviderError as exc:
                if exc.status_code in {401, 403}:
                    raise
                failed_station_requests.append(
                    self._station_request_failure(
                        location_id, location_name, "latest", exc
                    )
                )
                if exc.status_code == 429:
                    unprocessed_station_ids.extend(
                        str(remaining["id"])
                        for remaining, _, _ in valid_locations[location_index + 1 :]
                    )
                    break
                continue
            for observation in latest:
                if not isinstance(observation, dict):
                    continue
                sensor_id = observation.get("sensorsId", observation.get("sensorId"))
                if sensor_id is None:
                    continue
                sensor = sensors_by_id.get(str(sensor_id))
                if sensor is None:
                    continue
                normalized = self._normalize_observation(
                    location,
                    sensor,
                    observation,
                    station_latitude,
                    station_longitude,
                )
                if normalized is not None:
                    measurements.append(normalized)
        return (
            stations,
            measurements,
            failed_station_requests,
            unprocessed_station_ids,
        )

    @staticmethod
    def _station_request_failure(
        station_id: Any,
        station_name: Any,
        endpoint: str,
        error: ProviderError,
    ) -> dict[str, Any]:
        return {
            "station_id": str(station_id),
            "station_name": station_name,
            "endpoint": endpoint,
            "status_code": error.status_code,
            "message": str(error),
        }

    def _get_all_results(self, path: str, label: str) -> list[Any]:
        values: list[Any] = []
        page = 1
        while True:
            payload = self._get(path, {"limit": 1000, "page": page})
            result_page = self._results(payload, label)
            values.extend(result_page)
            if len(result_page) < 1000:
                return values
            page += 1
            if page > 100:
                raise ProviderError(
                    "openaq", f"OpenAQ {label} pagination exceeded 100 pages."
                )

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = urllib.parse.urlencode(params or {})
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{query}"
        request = urllib.request.Request(
            url,
            headers={
                "X-API-Key": self.api_key or "",
                "Accept": "application/json",
                "User-Agent": "FogFlow/Phase2",
            },
            method="GET",
        )
        for attempt in range(self.retries + 1):
            try:
                with self.opener(request, timeout=self.timeout_seconds) as response:
                    status = getattr(response, "status", 200)
                    if status >= 400:
                        body = self._read_error_body(response)
                        if (status == 429 or status >= 500) and attempt < self.retries:
                            self.sleep(self._retry_delay(response, attempt))
                            continue
                        raise ProviderError(
                            "openaq",
                            self._http_error_message(status, body),
                            status,
                        )
                    try:
                        payload = json.loads(response.read().decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise ProviderError(
                            "openaq", "OpenAQ returned invalid JSON."
                        ) from exc
                    if not isinstance(payload, dict):
                        raise ProviderError(
                            "openaq", "OpenAQ returned an invalid response object."
                        )
                    self._wait_for_rate_limit_reset(response)
                    return payload
            except urllib.error.HTTPError as exc:
                status = exc.code
                retry_delay = self._retry_delay(exc, attempt)
                body = self._read_error_body(exc)
                exc.close()
                if (status == 429 or status >= 500) and attempt < self.retries:
                    self.sleep(retry_delay)
                    continue
                raise ProviderError(
                    "openaq", self._http_error_message(status, body), status
                ) from exc
            except (TimeoutError, socket.timeout) as exc:
                if attempt < self.retries:
                    self.sleep(self._retry_delay(None, attempt))
                    continue
                raise ProviderError(
                    "openaq", "OpenAQ request timed out after retries.", 504
                ) from exc
            except urllib.error.URLError as exc:
                if attempt < self.retries:
                    self.sleep(self._retry_delay(None, attempt))
                    continue
                if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                    raise ProviderError(
                        "openaq", "OpenAQ request timed out after retries.", 504
                    ) from exc
                raise ProviderError(
                    "openaq", f"OpenAQ connection failed: {exc.reason}.", 502
                ) from exc
        raise ProviderError("openaq", "OpenAQ request failed without a response.")

    def _read_error_body(self, response: Any) -> str:
        try:
            body = response.read().decode("utf-8", "replace").strip()
        except (AttributeError, OSError):
            return ""
        if self.api_key:
            body = body.replace(self.api_key, "[redacted]")
        return body[:1000]

    def _http_error_message(self, status: int, body: str) -> str:
        detail = f": {body}" if body else ""
        if status in {401, 403}:
            return (
                f"OpenAQ authentication/authorization failed (HTTP {status}); "
                f"verify the API key and account access{detail}"
            )
        if status == 429:
            return f"OpenAQ rate limit exceeded (HTTP 429){detail}"
        return f"OpenAQ returned HTTP {status}{detail}"

    def _retry_delay(self, response: Any, attempt: int) -> float:
        headers = response.headers if response else {}
        retry_after = headers.get("Retry-After")
        if retry_after is None:
            retry_after = headers.get("X-RateLimit-Reset")
        try:
            delay = float(retry_after)
        except (TypeError, ValueError):
            delay = 0.25 * (2**attempt)
        return min(max(delay, 0.0), 3600.0)

    def _wait_for_rate_limit_reset(self, response: Any) -> None:
        headers = getattr(response, "headers", {})
        try:
            remaining = int(headers.get("X-RateLimit-Remaining"))
            reset_seconds = float(headers.get("X-RateLimit-Reset"))
        except (TypeError, ValueError):
            return
        if remaining <= 0 and reset_seconds > 0:
            self.sleep(min(reset_seconds, 3600.0))

    @staticmethod
    def _results(payload: dict[str, Any], label: str) -> list[Any]:
        results = payload.get("results")
        if not isinstance(results, list):
            raise ProviderError("openaq", f"OpenAQ {label} response has no results list.")
        return results

    @staticmethod
    def _coordinate(value: Any, minimum: float, maximum: float) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value) or not minimum <= value <= maximum:
            return None
        return float(value)

    @classmethod
    def _normalize_observation(
        cls,
        location: dict[str, Any],
        sensor: dict[str, Any],
        observation: dict[str, Any],
        latitude: float,
        longitude: float,
    ) -> dict[str, Any] | None:
        value = observation.get("value")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return None
        parameter = sensor.get("parameter")
        if not isinstance(parameter, dict):
            parameter = {}
        parameter_name = parameter.get("name") or parameter.get("displayName")
        unit = parameter.get("units")
        sensor_id = sensor.get("id")
        if (
            not isinstance(parameter_name, str)
            or not parameter_name.strip()
            or not isinstance(unit, str)
            or not unit.strip()
            or sensor_id is None
        ):
            return None
        datetime_value = observation.get("datetime")
        if not isinstance(datetime_value, dict):
            return None
        source_timestamp = datetime_value.get("utc")
        if not isinstance(source_timestamp, str):
            return None
        try:
            parsed_timestamp = datetime.fromisoformat(
                source_timestamp.replace("Z", "+00:00")
            )
        except ValueError:
            return None
        if parsed_timestamp.tzinfo is None:
            return None
        timestamp_utc = parsed_timestamp.astimezone(timezone.utc).isoformat()
        station_id = str(location["id"])
        source_sensor_id = str(sensor_id)
        location_name = str(location["name"])
        identity = {
            "source": "openaq",
            "station_id": station_id,
            "sensor_id": source_sensor_id,
            "parameter": parameter_name,
            "source_timestamp": source_timestamp,
            "value": value,
            "unit": unit,
        }
        source_measurement_id = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return {
            "sensor_id": f"openaq:{station_id}:{source_sensor_id}",
            "source": "openaq",
            "source_sensor_id": source_sensor_id,
            "station_id": station_id,
            "station_name": location_name,
            "region": location.get("locality"),
            "latitude": latitude,
            "longitude": longitude,
            "parameter": parameter_name,
            "value": value,
            "unit": unit,
            "timestamp_utc": timestamp_utc,
            "source_timestamp": source_timestamp,
            "source_measurement_id": source_measurement_id,
            "source_mode": "real",
            "ingested_at": datetime.now(timezone.utc).isoformat(),
        }


class SensorTaskFactory:
    PROFILES = {
        "air_quality_classification": {
            "cpu_cores": 0.1,
            "memory_mb": 64,
            "estimated_execution_ms": 50,
        },
        "anomaly_analysis": {
            "cpu_cores": 0.2,
            "memory_mb": 128,
            "estimated_execution_ms": 100,
        },
        "trend_analysis": {
            "cpu_cores": 0.2,
            "memory_mb": 128,
            "estimated_execution_ms": 150,
        },
    }

    @classmethod
    def create(cls, measurement: dict[str, Any], operation: str) -> dict[str, Any]:
        profile = cls.PROFILES.get(operation)
        if profile is None:
            raise ProviderError(
                "task_factory",
                "operation must be air_quality_classification, anomaly_analysis, or trend_analysis.",
                400,
            )
        task_id = f"real-task-{measurement['measurement_id']}-{operation}"
        return {
            "task_id": task_id,
            "source_sensor_id": measurement["sensor_id"],
            "source_mode": "real",
            "source": measurement["source"],
            "task_type": operation,
            "input_measurement_id": measurement["measurement_id"],
            "input_reference": {
                "station_id": measurement["station_id"],
                "parameter": measurement["parameter"],
                "value": measurement["value"],
                "unit": measurement["unit"],
                "timestamp_utc": measurement["timestamp_utc"],
            },
            "resource_estimate": {
                **profile,
                "method": "unprofiled-operation-default-v1",
                "calibration_status": "not_calibrated",
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "created",
        }


class MqttIngestionAdapter:
    def __init__(
        self,
        database: SimulationDatabase,
        *,
        host: str | None,
        port: int = 1883,
        topic: str = "fogflow/sensors/+/measurements",
        logger: logging.Logger | None = None,
        client_factory: Any = None,
    ):
        self.database = database
        self.host = host.strip() if host else None
        self.port = port
        self.topic = topic
        self.logger = logger or logging.getLogger(__name__)
        self.client_factory = client_factory
        self.client: Any = None
        self.connection_status = "not_configured"
        self.last_error: str | None = None

    def start(self) -> None:
        if not self.host:
            return
        client_factory = self.client_factory
        if client_factory is None:
            try:
                import paho.mqtt.client as mqtt
            except ImportError as exc:
                self.connection_status = "error"
                self.last_error = "Install paho-mqtt to enable MQTT ingestion."
                self.logger.error("%s", self.last_error)
                return
            client_factory = lambda: mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2
            )
        self.client = client_factory()
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.connection_status = "connecting"
        try:
            self.client.connect(self.host, self.port, keepalive=60)
            self.client.subscribe(self.topic)
            self.client.loop_start()
        except (OSError, ValueError) as exc:
            self.connection_status = "error"
            self.last_error = f"MQTT connection failed: {exc}"
            self.logger.exception("MQTT ingestion connection failed.")

    def stop(self) -> None:
        if self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()
            self.client = None
        if self.host:
            self.connection_status = "disconnected"

    def _on_connect(
        self,
        client: Any,
        _userdata: Any,
        _flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        if int(reason_code) == 0:
            self.connection_status = "connected"
            self.last_error = None
            client.subscribe(self.topic)
        else:
            self.connection_status = "error"
            self.last_error = f"MQTT broker rejected the connection: {reason_code}."
            self.logger.error(self.last_error)

    def _on_disconnect(
        self,
        _client: Any,
        _userdata: Any,
        _disconnect_flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        self.connection_status = "disconnected"
        if int(reason_code) != 0:
            self.last_error = f"MQTT disconnected unexpectedly: {reason_code}."
            self.logger.warning(self.last_error)

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        try:
            payload = json.loads(message.payload.decode("utf-8"))
            normalized = self.validate_payload(payload)
            self.database.save_real_measurements([normalized])
            self.last_error = None
        except (UnicodeDecodeError, json.JSONDecodeError, ProviderError) as exc:
            self.last_error = str(exc)
            self.logger.warning("Rejected MQTT sensor message: %s", exc)
        except sqlite3.DatabaseError as exc:
            self.last_error = f"MQTT reading could not be stored: {exc}"
            self.logger.exception("MQTT sensor reading could not be stored.")

    @staticmethod
    def validate_payload(payload: Any) -> dict[str, Any]:
        required = {
            "sensor_id",
            "station_id",
            "station_name",
            "latitude",
            "longitude",
            "parameter",
            "value",
            "unit",
            "timestamp",
        }
        if not isinstance(payload, dict) or set(payload) - (
            required | {"region", "message_id"}
        ) or required - set(payload):
            raise ProviderError(
                "mqtt",
                "MQTT payload must contain sensor_id, station_id, station_name, coordinates, parameter, value, unit, and timestamp.",
                400,
            )
        if payload.get("region") is not None and not isinstance(payload["region"], str):
            raise ProviderError("mqtt", "MQTT region must be a string.", 400)
        if payload.get("message_id") is not None and not isinstance(
            payload["message_id"], str
        ):
            raise ProviderError("mqtt", "MQTT message_id must be a string.", 400)
        for key in ("sensor_id", "station_id", "station_name", "parameter", "unit", "timestamp"):
            if not isinstance(payload[key], str) or not payload[key].strip():
                raise ProviderError("mqtt", f"MQTT field {key} must be a non-empty string.", 400)
        latitude = OpenAQClient._coordinate(payload["latitude"], -90, 90)
        longitude = OpenAQClient._coordinate(payload["longitude"], -180, 180)
        value = payload["value"]
        if latitude is None or longitude is None:
            raise ProviderError("mqtt", "MQTT coordinates are invalid.", 400)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ProviderError("mqtt", "MQTT measurement value must be finite numeric data.", 400)
        timestamp = payload["timestamp"]
        try:
            parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ProviderError("mqtt", "MQTT timestamp must be ISO 8601.", 400) from exc
        if parsed_timestamp.tzinfo is None:
            raise ProviderError("mqtt", "MQTT timestamp must include a timezone.", 400)
        timestamp_utc = parsed_timestamp.astimezone(timezone.utc).isoformat()
        source_measurement_id = payload.get("message_id")
        if isinstance(source_measurement_id, str) and source_measurement_id.strip():
            source_measurement_id = f"{payload['sensor_id']}:{source_measurement_id}"
        else:
            identity = {key: payload[key] for key in sorted(required)}
            source_measurement_id = hashlib.sha256(
                json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
        return {
            "sensor_id": f"mqtt:{payload['sensor_id']}",
            "source": "mqtt",
            "source_sensor_id": payload["sensor_id"],
            "station_id": payload["station_id"],
            "station_name": payload["station_name"],
            "region": payload.get("region"),
            "latitude": latitude,
            "longitude": longitude,
            "parameter": payload["parameter"],
            "value": value,
            "unit": payload["unit"],
            "timestamp_utc": timestamp_utc,
            "source_timestamp": payload["timestamp"],
            "source_measurement_id": source_measurement_id,
            "source_mode": "real",
            "ingested_at": datetime.now(timezone.utc).isoformat(),
        }


class RealWorldDataProvider:
    def __init__(
        self,
        database: SimulationDatabase,
        *,
        openaq_client: OpenAQClient,
        latitude: float | None,
        longitude: float | None,
        radius_meters: int,
        mqtt: MqttIngestionAdapter,
        infrastructure: Any,
        network_monitor: Any,
        scheduler: Any,
        logger: logging.Logger | None = None,
    ):
        self.database = database
        self.openaq_client = openaq_client
        self.latitude = latitude
        self.longitude = longitude
        self.radius_meters = radius_meters
        self.mqtt = mqtt
        self.infrastructure = infrastructure
        self.network_monitor = network_monitor
        self.scheduler = scheduler
        self.logger = logger or logging.getLogger(__name__)
        refresh_state = self._load_openaq_refresh_state()
        self.openaq_status = (
            "connected"
            if refresh_state["refreshed_at"] is not None
            and openaq_client.configured
            and latitude is not None
            and longitude is not None
            else "configured"
            if openaq_client.configured
            and latitude is not None
            and longitude is not None
            else "not_configured"
        )
        self.openaq_error: str | None = None
        self.last_successful_openaq_refresh_at: str | None = refresh_state[
            "refreshed_at"
        ]
        self.last_openaq_station_count: int | None = refresh_state["station_count"]
        self.last_openaq_measurement_count: int | None = refresh_state[
            "measurement_count"
        ]

    def _load_openaq_refresh_state(self) -> dict[str, Any]:
        try:
            raw_state = self.database.get_setting("openaq_refresh_state")
        except KeyError:
            return {
                "refreshed_at": None,
                "station_count": None,
                "measurement_count": None,
            }
        try:
            state = json.loads(raw_state)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Stored OpenAQ refresh state is invalid JSON.") from exc
        if not isinstance(state, dict):
            raise RuntimeError("Stored OpenAQ refresh state must be an object.")
        refreshed_at = state.get("refreshed_at")
        station_count = state.get("station_count")
        measurement_count = state.get("measurement_count")
        if refreshed_at is not None and not isinstance(refreshed_at, str):
            raise RuntimeError("Stored OpenAQ refresh timestamp is invalid.")
        if any(
            value is not None
            and (isinstance(value, bool) or not isinstance(value, int) or value < 0)
            for value in (station_count, measurement_count)
        ):
            raise RuntimeError("Stored OpenAQ refresh counts are invalid.")
        return {
            "refreshed_at": refreshed_at,
            "station_count": station_count,
            "measurement_count": measurement_count,
        }

    def start(self) -> None:
        self.mqtt.start()

    def refresh_openaq(self) -> dict[str, Any]:
        if not self.openaq_client.configured:
            self.openaq_status = "not_configured"
            raise ProviderError(
                "openaq",
                "OpenAQ is not configured. Set the OPENAQ_API_KEY environment variable.",
                503,
            )
        if self.latitude is None or self.longitude is None:
            self.openaq_status = "not_configured"
            raise ProviderError(
                "openaq",
                "Set OPENAQ_LATITUDE and OPENAQ_LONGITUDE to select a real monitoring-station area.",
                503,
            )
        try:
            (
                stations,
                measurements,
                failed_station_requests,
                unprocessed_station_ids,
            ) = self.openaq_client.fetch_locations_and_measurements_detailed(
                latitude=self.latitude,
                longitude=self.longitude,
                radius_meters=self.radius_meters,
            )
            inserted = self.database.save_real_measurements(measurements)
            complete = not failed_station_requests and not unprocessed_station_ids
            refreshed_at = (
                datetime.now(timezone.utc).isoformat() if complete else None
            )
            if complete:
                self.database.set_setting(
                    "openaq_refresh_state",
                    json.dumps(
                        {
                            "refreshed_at": refreshed_at,
                            "station_count": len(stations),
                            "measurement_count": len(measurements),
                        },
                        sort_keys=True,
                    ),
                )
                self.openaq_status = "connected"
                self.openaq_error = None
                self.last_successful_openaq_refresh_at = refreshed_at
                self.last_openaq_station_count = len(stations)
                self.last_openaq_measurement_count = len(measurements)
            else:
                self.openaq_status = "partial"
                self.openaq_error = (
                    f"OpenAQ refresh was partial: {len(failed_station_requests)} "
                    f"station requests failed; {len(unprocessed_station_ids)} "
                    "stations were not processed. See the latest refresh details."
                )
            return {
                "source": "openaq",
                "status": "complete" if complete else "partial",
                "stations": stations,
                "station_count": len(stations),
                "fetched": len(measurements),
                "inserted": inserted,
                "duplicate_count": len(measurements) - inserted,
                "refreshed_at": refreshed_at,
                "failed_station_requests": failed_station_requests,
                "unprocessed_station_ids": unprocessed_station_ids,
            }
        except ProviderError as exc:
            self.openaq_status = "error"
            self.openaq_error = str(exc)
            self.logger.warning("OpenAQ refresh failed: %s", exc)
            raise

    def list_measurements(
        self,
        *,
        limit: int,
        offset: int,
        source: str | None = None,
        parameter: str | None = None,
    ) -> dict[str, Any]:
        measurements, total = self.database.list_real_measurements(
            limit=limit,
            offset=offset,
            source=source,
            parameter=parameter,
        )
        return {
            "source_mode": "real",
            "measurements": measurements,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def create_task(self, measurement_id: int, operation: str) -> dict[str, Any]:
        measurement = self.database.get_real_measurement(measurement_id)
        if measurement is None:
            raise ProviderError("task_factory", "Real measurement not found.", 404)
        task = SensorTaskFactory.create(measurement, operation)
        return self.database.create_real_task(task)

    def status(self) -> dict[str, Any]:
        latest = self.database.latest_real_ingestion("openaq")
        openaq_state = self.openaq_status
        infrastructure_status = self.infrastructure.status()
        return {
            "provider": "real_world",
            "status": "active",
            "integrations": {
                "openaq": openaq_state,
                "mqtt": self.mqtt.connection_status,
                **infrastructure_status["integrations"],
                "network_monitor": (
                    "configured"
                    if self.network_monitor.configured
                    else "not_configured"
                ),
                "blackbox_exporter": "not_configured",
                "docker_workers": "not_configured",
            },
            "components": {
                "node_registry": "real",
                "workload_generator": "real_measurements",
                "telemetry": "prometheus_and_real_measurements",
                "scheduler": "network_aware_existing_algorithms",
                "execution_adapter": "not_configured",
            },
            "errors": {
                source: message
                for source, message in {
                    "openaq": self.openaq_error,
                    "mqtt": self.mqtt.last_error,
                    **infrastructure_status["errors"],
                }.items()
                if message is not None
            },
            "last_ingested_at": latest,
            "openaq_search_center": (
                {
                    "latitude": self.latitude,
                    "longitude": self.longitude,
                    "radius_meters": self.radius_meters,
                }
                if self.latitude is not None and self.longitude is not None
                else None
            ),
            "openaq_last_successful_refresh_at": self.last_successful_openaq_refresh_at,
            "openaq_last_station_count": self.last_openaq_station_count,
            "openaq_last_measurement_count": self.last_openaq_measurement_count,
            "last_metrics_refresh_at": infrastructure_status[
                "last_metrics_refresh_at"
            ],
        }


def create_real_world_provider(
    database: SimulationDatabase,
    *,
    config: dict[str, Any],
    infrastructure: Any,
    network_monitor: Any,
    scheduler: Any,
    logger: logging.Logger | None = None,
) -> RealWorldDataProvider:
    return RealWorldDataProvider(
        database,
        openaq_client=OpenAQClient(
            config.get("OPENAQ_API_KEY"),
            base_url=config.get("OPENAQ_BASE_URL", "https://api.openaq.org/v3"),
            timeout_seconds=config.get("OPENAQ_TIMEOUT_SECONDS", 10.0),
        ),
        latitude=config.get("OPENAQ_LATITUDE"),
        longitude=config.get("OPENAQ_LONGITUDE"),
        radius_meters=config.get("OPENAQ_RADIUS_METERS", 25_000),
        mqtt=MqttIngestionAdapter(
            database,
            host=config.get("MQTT_HOST"),
            port=config.get("MQTT_PORT", 1883),
            topic=config.get("MQTT_SENSOR_TOPIC", "fogflow/sensors/+/measurements"),
            logger=logger,
        ),
        infrastructure=infrastructure,
        network_monitor=network_monitor,
        scheduler=scheduler,
        logger=logger,
    )
