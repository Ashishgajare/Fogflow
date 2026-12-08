import json
import tempfile
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from app import create_app
from mode_manager import OperatingMode
from real_world import (
    MqttIngestionAdapter,
    OpenAQClient,
    ProviderError,
)
from simulation.database import SimulationDatabase


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self.payload = json.dumps(payload).encode("utf-8")
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return self.payload


class OpenAQClientTests(unittest.TestCase):
    def setUp(self):
        self.location = {
            "id": 123,
            "name": "Returned station",
            "locality": "Returned locality",
            "coordinates": {"latitude": 19.1, "longitude": 72.9},
        }
        self.sensor = {
            "id": 456,
            "parameter": {"name": "pm25", "units": "µg/m³"},
        }
        self.latest = {
            "sensorsId": 456,
            "value": 12.75,
            "datetime": {"utc": "2026-12-07T10:00:00Z"},
        }

    def _client(self, opener):
        return OpenAQClient(
            "test-key",
            base_url="https://openaq.test/v3",
            retries=0,
            opener=opener,
            sleep=Mock(),
        )

    def test_fetch_uses_v3_key_and_normalizes_provider_values(self):
        responses = [
            FakeResponse({"results": [self.location]}),
            FakeResponse({"results": [self.sensor]}),
            FakeResponse({"results": [self.latest]}),
        ]
        requests = []

        def opener(request, timeout):
            requests.append((request, timeout))
            return responses.pop(0)

        measurements = self._client(opener).fetch_measurements(
            latitude=19.0, longitude=72.8
        )

        self.assertEqual(len(measurements), 1)
        measurement = measurements[0]
        self.assertEqual(measurement["station_id"], "123")
        self.assertEqual(measurement["station_name"], "Returned station")
        self.assertEqual(measurement["latitude"], 19.1)
        self.assertEqual(measurement["longitude"], 72.9)
        self.assertEqual(measurement["parameter"], "pm25")
        self.assertEqual(measurement["value"], 12.75)
        self.assertEqual(measurement["unit"], "µg/m³")
        self.assertEqual(measurement["source_timestamp"], "2026-12-07T10:00:00Z")
        self.assertEqual(measurement["timestamp_utc"], "2026-12-07T10:00:00+00:00")
        self.assertEqual(measurement["source_mode"], "real")
        self.assertTrue(all(timeout == 10.0 for _, timeout in requests))
        self.assertTrue(
            all(request.get_header("X-api-key") == "test-key" for request, _ in requests)
        )
        self.assertIn("coordinates=19.0%2C72.8", requests[0][0].full_url)

    def test_fetch_returns_stations_even_when_no_recent_readings_exist(self):
        responses = [
            FakeResponse({"results": [self.location]}),
            FakeResponse({"results": [self.sensor]}),
            FakeResponse({"results": []}),
        ]

        def opener(_request, timeout):
            self.assertEqual(timeout, 10.0)
            return responses.pop(0)

        stations, measurements = self._client(
            opener
        ).fetch_locations_and_measurements(latitude=19.0, longitude=72.8)

        self.assertEqual(stations, [{
            "station_id": "123",
            "station_name": "Returned station",
            "region": "Returned locality",
            "latitude": 19.1,
            "longitude": 72.9,
        }])
        self.assertEqual(measurements, [])

    def test_locations_without_sensors_skip_latest_request(self):
        responses = [
            FakeResponse({"meta": {"found": 1}, "results": [self.location]}),
            FakeResponse({"meta": {"found": 0}, "results": []}),
        ]
        requests = []

        def opener(request, timeout):
            requests.append(request.full_url)
            return responses.pop(0)

        stations, measurements, failures, unprocessed = (
            self._client(opener).fetch_locations_and_measurements_detailed(
                latitude=19.0, longitude=72.8
            )
        )

        self.assertEqual(len(stations), 1)
        self.assertEqual(measurements, [])
        self.assertEqual(failures, [])
        self.assertEqual(unprocessed, [])
        self.assertTrue(requests[0].startswith("https://openaq.test/v3/locations?"))
        self.assertEqual(
            requests[1],
            "https://openaq.test/v3/locations/123/sensors?limit=1000&page=1",
        )
        self.assertEqual(len(requests), 2)

    def test_station_failure_preserves_other_locations_measurements(self):
        third_location = {
            **self.location,
            "id": 789,
            "name": "Station without sensors",
        }
        responses = [
            FakeResponse(
                {"meta": {"found": 3}, "results": [self.location, {
                    **self.location,
                    "id": 124,
                    "name": "Unavailable station",
                }, third_location]}
            ),
            FakeResponse({"results": [self.sensor]}),
            FakeResponse({"results": [self.latest]}),
            urllib.error.HTTPError(
                "https://openaq.test/v3/locations/124/sensors",
                503,
                "upstream unavailable",
                {"Content-Type": "application/json"},
                BytesIO(b'{"detail":"station sensors unavailable"}'),
            ),
            FakeResponse({"results": []}),
        ]
        requests = []

        def opener(request, timeout):
            requests.append(request.full_url)
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        stations, measurements, failures, unprocessed = (
            self._client(opener).fetch_locations_and_measurements_detailed(
                latitude=19.0, longitude=72.8
            )
        )

        self.assertEqual(len(stations), 3)
        self.assertEqual(len(measurements), 1)
        self.assertEqual(failures, [{
            "station_id": "124",
            "station_name": "Unavailable station",
            "endpoint": "sensors",
            "status_code": 503,
            "message": "OpenAQ returned HTTP 503: {\"detail\":\"station sensors unavailable\"}",
        }])
        self.assertEqual(unprocessed, [])
        self.assertFalse(any("/locations/789/latest" in url for url in requests))

    def test_latest_failure_preserves_station_and_other_measurements(self):
        second_location = {
            **self.location,
            "id": 124,
            "name": "Station with unavailable latest",
        }
        third_location = {
            **self.location,
            "id": 789,
            "name": "Station deferred after rate limit",
        }
        responses = [
            FakeResponse({"results": [self.location, second_location, third_location]}),
            FakeResponse({"results": [self.sensor]}),
            FakeResponse({"results": [self.latest]}),
            FakeResponse({"results": [self.sensor]}),
            urllib.error.HTTPError(
                "https://openaq.test/v3/locations/124/latest",
                429,
                "rate limited",
                {"Retry-After": "0"},
                BytesIO(b'{"detail":"Too many requests"}'),
            ),
        ]
        requests = []

        def opener(request, timeout):
            requests.append(request.full_url)
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        stations, measurements, failures, unprocessed = (
            self._client(opener).fetch_locations_and_measurements_detailed(
                latitude=19.0, longitude=72.8
            )
        )

        self.assertEqual(len(stations), 3)
        self.assertEqual(len(measurements), 1)
        self.assertEqual(failures[0]["station_id"], "124")
        self.assertEqual(failures[0]["endpoint"], "latest")
        self.assertEqual(failures[0]["status_code"], 429)
        self.assertIn("Too many requests", failures[0]["message"])
        self.assertEqual(unprocessed, ["789"])
        self.assertTrue(any("/locations/124/latest" in url for url in requests))
        self.assertFalse(any("/locations/789/sensors" in url for url in requests))

    def test_returned_pollutants_keep_sensor_values_and_units(self):
        parameters = ("pm25", "pm10", "no2", "so2", "co", "o3")
        for parameter_name in parameters:
            with self.subTest(parameter=parameter_name):
                sensor = {
                    **self.sensor,
                    "parameter": {
                        "name": parameter_name,
                        "units": "µg/m³",
                    },
                }
                normalized = OpenAQClient._normalize_observation(
                    self.location,
                    sensor,
                    self.latest,
                    19.1,
                    72.9,
                )
                self.assertIsNotNone(normalized)
                self.assertEqual(normalized["parameter"], parameter_name)
                self.assertEqual(normalized["value"], self.latest["value"])
                self.assertEqual(normalized["unit"], "µg/m³")
                self.assertEqual(normalized["source_sensor_id"], "456")

    def test_provider_measurement_without_valid_fields_is_not_normalized(self):
        response = {
            **self.latest,
            "value": float("nan"),
        }
        normalized = OpenAQClient._normalize_observation(
            self.location,
            self.sensor,
            response,
            19.1,
            72.9,
        )
        self.assertIsNone(normalized)
        self.assertIsNone(
            OpenAQClient._coordinate(float("inf"), -90, 90)
        )

    def test_missing_key_and_invalid_area_are_explicit_errors(self):
        with self.assertRaisesRegex(ProviderError, "OPENAQ_API_KEY"):
            OpenAQClient(None).fetch_measurements(latitude=19, longitude=72)
        with self.assertRaisesRegex(ProviderError, "OPENAQ_LATITUDE"):
            OpenAQClient("key").fetch_measurements(latitude=100, longitude=72)

    def test_rate_limit_retries_and_authentication_failures_are_reported(self):
        responses = [
            urllib.error.HTTPError(
                "https://openaq.test/v3/locations",
                429,
                "rate limited",
                {"Retry-After": "0"},
                None,
            ),
            FakeResponse({"results": []}),
        ]
        sleep = Mock()

        def retrying_opener(request, timeout):
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        retrying = OpenAQClient(
            "key",
            opener=retrying_opener,
            sleep=sleep,
        )
        payload = retrying._get("/locations")
        self.assertEqual(payload, {"results": []})
        sleep.assert_called_once_with(0.0)

        def unauthorized(request, timeout):
            raise urllib.error.HTTPError(
                request.full_url,
                401,
                "unauthorized",
                {},
                BytesIO(b'{"detail":"invalid key"}'),
            )

        for status in (401, 403):
            def auth_error(request, timeout, status=status):
                raise urllib.error.HTTPError(
                    request.full_url,
                    status,
                    "unauthorized",
                    {},
                    BytesIO(b'{"detail":"access denied"}'),
                )

            with self.subTest(status=status):
                with self.assertRaisesRegex(
                    ProviderError, f"HTTP {status}"
                ) as caught:
                    OpenAQClient("bad-key", opener=auth_error, retries=0)._get(
                        "/locations"
                    )
                self.assertEqual(caught.exception.status_code, status)
                self.assertIn("access denied", str(caught.exception))
                self.assertNotIn("bad-key", str(caught.exception))

        def rate_limited(request, timeout):
            raise urllib.error.HTTPError(
                request.full_url, 429, "rate limited", {"Retry-After": "0"}, None
            )

        with self.assertRaisesRegex(ProviderError, "rate limit exceeded") as caught:
            OpenAQClient("key", opener=rate_limited, sleep=Mock(), retries=0)._get(
                "/locations"
            )
        self.assertEqual(caught.exception.status_code, 429)

    def test_rate_limit_reset_header_delays_before_retry(self):
        response = urllib.error.HTTPError(
            "https://openaq.test/v3/locations",
            429,
            "rate limited",
            {"X-RateLimit-Reset": "17"},
            BytesIO(b'{"detail":"Too many requests"}'),
        )
        sleep = Mock()

        def rate_limited_once(request, timeout):
            nonlocal response
            if response is not None:
                error = response
                response = None
                raise error
            return FakeResponse({"results": []})

        client = OpenAQClient(
            "key",
            opener=rate_limited_once,
            sleep=sleep,
            retries=1,
        )

        self.assertEqual(client._get("/locations"), {"results": []})
        sleep.assert_called_once_with(17.0)

    def test_success_response_waits_when_rate_limit_is_exhausted(self):
        sleep = Mock()
        client = OpenAQClient(
            "key",
            opener=lambda _request, **_kwargs: FakeResponse(
                {"results": []},
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "23",
                },
            ),
            sleep=sleep,
        )

        self.assertEqual(client._get("/locations"), {"results": []})
        sleep.assert_called_once_with(23.0)

    def test_timeout_retries_then_returns_provider_error(self):
        opener = Mock(side_effect=TimeoutError("timeout"))
        sleep = Mock()
        client = OpenAQClient("key", opener=opener, sleep=sleep, retries=1)
        with self.assertRaisesRegex(ProviderError, "timed out"):
            client._get("/locations")
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(sleep.call_count, 1)

    def test_generic_sensor_latest_results_are_paginated(self):
        first_page = [{"measurement": index} for index in range(1000)]
        responses = [
            FakeResponse({"results": first_page}),
            FakeResponse({"results": [{"measurement": 1000}]}),
        ]
        requests = []

        def opener(request, timeout):
            requests.append(request)
            return responses.pop(0)

        results = self._client(opener)._get_all_results(
            "/locations/123/latest", "latest measurements"
        )

        self.assertEqual(len(results), 1001)
        self.assertIn("page=1", requests[0].full_url)
        self.assertIn("page=2", requests[1].full_url)


class MqttIngestionTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "sensor_id": "sensor-1",
            "station_id": "station-1",
            "station_name": "Actual MQTT station",
            "latitude": 19.2,
            "longitude": 72.8,
            "parameter": "NO2",
            "value": 14.2,
            "unit": "µg/m³",
            "timestamp": "2026-12-07T10:00:00+00:00",
            "region": "Actual area",
            "message_id": "message-1",
        }

    def test_payload_validation_preserves_data_and_tags_real_source(self):
        record = MqttIngestionAdapter.validate_payload(self.payload)
        self.assertEqual(record["source"], "mqtt")
        self.assertEqual(record["source_mode"], "real")
        self.assertEqual(record["station_name"], "Actual MQTT station")
        self.assertEqual(record["value"], 14.2)
        self.assertEqual(record["unit"], "µg/m³")
        self.assertEqual(
            record["source_timestamp"], "2026-12-07T10:00:00+00:00"
        )
        self.assertEqual(record["source_measurement_id"], "sensor-1:message-1")

    def test_invalid_or_timezone_naive_payloads_are_rejected(self):
        invalid = dict(self.payload, latitude=100)
        with self.assertRaisesRegex(ProviderError, "coordinates"):
            MqttIngestionAdapter.validate_payload(invalid)
        invalid = dict(self.payload, timestamp="2026-12-07T10:00:00")
        with self.assertRaisesRegex(ProviderError, "timezone"):
            MqttIngestionAdapter.validate_payload(invalid)
        invalid = dict(self.payload, value=True)
        with self.assertRaisesRegex(ProviderError, "finite numeric"):
            MqttIngestionAdapter.validate_payload(invalid)

    def test_missing_message_id_uses_deterministic_duplicate_identity(self):
        payload = {key: value for key, value in self.payload.items() if key != "message_id"}
        first = MqttIngestionAdapter.validate_payload(payload)
        second = MqttIngestionAdapter.validate_payload(payload)
        self.assertEqual(
            first["source_measurement_id"], second["source_measurement_id"]
        )

    def test_message_callback_persists_real_measurements_and_deduplicates(self):
        temp_dir = tempfile.TemporaryDirectory()
        try:
            database = SimulationDatabase(
                str(Path(temp_dir.name) / "mqtt.sqlite3")
            )
            adapter = MqttIngestionAdapter(
                database,
                host=None,
                logger=Mock(),
            )
            message = Mock()
            message.payload = json.dumps(self.payload).encode("utf-8")

            adapter._on_message(None, None, message)
            adapter._on_message(None, None, message)

            readings, total = database.list_real_measurements(
                limit=10, offset=0
            )
            self.assertEqual(total, 1)
            self.assertEqual(readings[0]["source"], "mqtt")
            self.assertEqual(readings[0]["source_mode"], "real")
            self.assertIsNone(adapter.last_error)
        finally:
            temp_dir.cleanup()


class RealWorldApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = str(Path(self.temp_dir.name) / "real.sqlite3")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.database_path,
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": None,
                "OPENAQ_LATITUDE": None,
                "OPENAQ_LONGITUDE": None,
                "MQTT_HOST": None,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _real_mode(self):
        self.client.put("/api/mode", json={"mode": "real"})

    def _save_measurement(self):
        return self.app.extensions["fogflow_database"].save_real_measurements(
            [
                {
                    "sensor_id": "openaq:station-1:sensor-1",
                    "source": "openaq",
                    "source_sensor_id": "sensor-1",
                    "station_id": "station-1",
                    "station_name": "Provider station",
                    "region": "Provider region",
                    "latitude": 19.2,
                    "longitude": 72.8,
                    "parameter": "pm25",
                    "value": 11.5,
                    "unit": "µg/m³",
                    "timestamp_utc": "2026-12-07T10:00:00+00:00",
                    "source_timestamp": "2026-12-07T10:00:00Z",
                    "source_measurement_id": "measurement-dedupe-key",
                    "source_mode": "real",
                    "ingested_at": "2026-12-07T10:01:00+00:00",
                }
            ]
        )

    def test_open_aq_refresh_requires_configuration_without_falling_back(self):
        self._real_mode()
        response = self.client.post("/api/real/sensors/refresh")
        self.assertEqual(response.status_code, 503)
        self.assertIn("OPENAQ_API_KEY", response.get_json()["error"]["message"])
        stored = self.client.get("/api/real/sensors/measurements")
        self.assertEqual(stored.status_code, 200)
        self.assertEqual(stored.get_json()["measurements"], [])

    def test_configured_openaq_refresh_and_reads_need_no_operator_auth(self):
        self._real_mode()
        self._save_measurement()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            return_value=([], [], [], [])
        )
        local_headers = {
            "Origin": "http://127.0.0.1:5173",
        }

        response = self.client.post(
            "/api/real/sensors/refresh",
            headers=local_headers,
            environ_overrides={"HTTP_HOST": "127.0.0.1"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["refresh"]["status"], "complete")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["measurements"][0]["value"], 11.5)

        remote = self.client.post(
            "/api/real/sensors/refresh",
            headers=local_headers,
            environ_overrides={
                "HTTP_HOST": "127.0.0.1",
                "REMOTE_ADDR": "192.0.2.10",
            },
        )
        self.assertEqual(remote.status_code, 200)

        unprotected_read = self.client.get(
            "/api/real/sensors/measurements",
            environ_overrides={"HTTP_HOST": "127.0.0.1"},
        )
        self.assertEqual(unprotected_read.status_code, 200)
        self.assertEqual(unprotected_read.get_json()["total"], 1)
        self.assertEqual(
            unprotected_read.get_json()["measurements"][0]["station_name"],
            "Provider station",
        )

    def test_open_aq_refresh_persists_provider_results(self):
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            return_value=(
                [{
                    "station_id": "station-2",
                    "station_name": "OpenAQ returned station",
                    "region": "OpenAQ returned city",
                    "latitude": 19.3,
                    "longitude": 72.7,
                }],
                [
                {
                    "sensor_id": "openaq:station-2:sensor-2",
                    "source": "openaq",
                    "source_sensor_id": "sensor-2",
                    "station_id": "station-2",
                    "station_name": "OpenAQ returned station",
                    "region": "OpenAQ returned city",
                    "latitude": 19.3,
                    "longitude": 72.7,
                    "parameter": "NO2",
                    "value": 8.6,
                    "unit": "µg/m³",
                    "timestamp_utc": "2026-12-07T10:00:00+00:00",
                    "source_timestamp": "2026-12-07T10:00:00Z",
                    "source_measurement_id": "openaq-refresh-test",
                    "source_mode": "real",
                    "ingested_at": "2026-12-07T10:01:00+00:00",
                }
                ],
                [],
                [],
            )
        )

        response = self.client.post("/api/real/sensors/refresh")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["refresh"]["fetched"], 1)
        self.assertEqual(payload["refresh"]["inserted"], 1)
        self.assertEqual(payload["refresh"]["status"], "complete")
        self.assertTrue(payload["refresh"]["refreshed_at"])
        self.assertEqual(payload["station_count"], 1)
        self.assertEqual(payload["stations"][0]["station_id"], "station-2")
        self.assertEqual(
            payload["measurements"][0]["station_name"],
            "OpenAQ returned station",
        )
        self.assertEqual(payload["measurements"][0]["value"], 8.6)

    def test_open_aq_refresh_reports_stations_with_no_recent_readings(self):
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            return_value=(
                [{
                    "station_id": "station-no-latest",
                    "station_name": "Station without recent data",
                    "region": "Mumbai",
                    "latitude": 19.1,
                    "longitude": 72.9,
                }],
                [],
                [],
                [],
            )
        )

        response = self.client.post("/api/real/sensors/refresh")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["station_count"], 1)
        self.assertEqual(payload["stations"][0]["station_id"], "station-no-latest")
        self.assertEqual(payload["refresh"]["fetched"], 0)
        self.assertEqual(payload["measurements"], [])
        status = self.client.get("/api/mode/status").get_json()
        self.assertTrue(status["openaq_last_successful_refresh_at"])
        self.assertEqual(status["openaq_last_station_count"], 1)
        self.assertEqual(status["openaq_last_measurement_count"], 0)

        restarted_app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.database_path,
                "BACKGROUND_SIMULATION": False,
                "OPENAQ_API_KEY": "test-key",
                "OPENAQ_LATITUDE": 19.0,
                "OPENAQ_LONGITUDE": 72.8,
                "MQTT_HOST": None,
            }
        )
        restarted_status = restarted_app.test_client().get(
            "/api/mode/status"
        ).get_json()
        self.assertEqual(
            restarted_status["openaq_last_successful_refresh_at"],
            status["openaq_last_successful_refresh_at"],
        )
        self.assertEqual(restarted_status["openaq_last_station_count"], 1)
        self.assertEqual(restarted_status["openaq_last_measurement_count"], 0)

    def test_open_aq_empty_location_search_is_successful_and_updates_status(self):
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            return_value=([], [], [], [])
        )

        response = self.client.post("/api/real/sensors/refresh")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["refresh"]["status"], "complete")
        self.assertEqual(payload["station_count"], 0)
        self.assertEqual(payload["measurements"], [])
        status = self.client.get("/api/mode/status").get_json()
        self.assertTrue(status["openaq_last_successful_refresh_at"])
        self.assertEqual(status["openaq_last_station_count"], 0)

    def test_open_aq_partial_refresh_persists_results_without_advancing_success(self):
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.last_successful_openaq_refresh_at = "2026-12-06T10:00:00+00:00"
        provider.last_openaq_station_count = 3
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            return_value=(
                [{
                    "station_id": "station-2",
                    "station_name": "Available station",
                    "region": "Mumbai",
                    "latitude": 19.3,
                    "longitude": 72.7,
                }],
                [{
                    "sensor_id": "openaq:station-2:sensor-2",
                    "source": "openaq",
                    "source_sensor_id": "sensor-2",
                    "station_id": "station-2",
                    "station_name": "Available station",
                    "region": "Mumbai",
                    "latitude": 19.3,
                    "longitude": 72.7,
                    "parameter": "NO2",
                    "value": 8.6,
                    "unit": "µg/m³",
                    "timestamp_utc": "2026-12-07T10:00:00+00:00",
                    "source_timestamp": "2026-12-07T10:00:00Z",
                    "source_measurement_id": "openaq-partial-refresh-test",
                    "source_mode": "real",
                    "ingested_at": "2026-12-07T10:01:00+00:00",
                }],
                [{
                    "station_id": "station-3",
                    "station_name": "Unavailable station",
                    "endpoint": "latest",
                    "status_code": 503,
                    "message": "OpenAQ returned HTTP 503: upstream error",
                }],
                [],
            )
        )

        response = self.client.post("/api/real/sensors/refresh")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["refresh"]["status"], "partial")
        self.assertIsNone(payload["refresh"]["refreshed_at"])
        self.assertEqual(payload["refresh"]["failed_station_requests"][0]["status_code"], 503)
        self.assertEqual(payload["measurements"][0]["station_id"], "station-2")
        status = self.client.get("/api/mode/status").get_json()
        self.assertEqual(status["integrations"]["openaq"], "partial")
        self.assertEqual(
            status["openaq_last_successful_refresh_at"],
            "2026-12-06T10:00:00+00:00",
        )
        self.assertEqual(status["openaq_last_station_count"], 3)
        self.assertIn("partial", status["errors"]["openaq"])

    def test_open_aq_authentication_error_preserves_upstream_status_and_message(self):
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        provider.openaq_client.api_key = "test-key"
        provider.latitude = 19.0
        provider.longitude = 72.8
        provider.openaq_client.fetch_locations_and_measurements_detailed = Mock(
            side_effect=ProviderError(
                "openaq",
                "OpenAQ authentication/authorization failed (HTTP 403): account restricted",
                403,
            )
        )

        response = self.client.post("/api/real/sensors/refresh")

        self.assertEqual(response.status_code, 403)
        self.assertIn("account restricted", response.get_json()["error"]["message"])
        status = self.client.get("/api/mode/status").get_json()
        self.assertEqual(status["integrations"]["openaq"], "error")
        self.assertIsNone(status["openaq_last_successful_refresh_at"])
        self.assertIsNone(status["openaq_last_station_count"])

    def test_measurement_storage_deduplicates_and_preserves_provider_fields(self):
        self.assertEqual(self._save_measurement(), 1)
        self.assertEqual(self._save_measurement(), 0)
        self._real_mode()

        response = self.client.get("/api/real/sensors/measurements")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["source_mode"], "real")
        self.assertEqual(payload["total"], 1)
        measurement = payload["measurements"][0]
        self.assertEqual(measurement["station_name"], "Provider station")
        self.assertEqual(measurement["latitude"], 19.2)
        self.assertEqual(measurement["longitude"], 72.8)
        self.assertEqual(measurement["value"], 11.5)
        self.assertEqual(measurement["unit"], "µg/m³")
        self.assertEqual(measurement["source_timestamp"], "2026-12-07T10:00:00Z")

    def test_real_task_list_is_protected_and_includes_provider_observation(self):
        self._save_measurement()
        self._real_mode()
        provider = self.app.extensions["fogflow_mode_manager"].providers[
            OperatingMode.REAL
        ]
        first_task = provider.create_task(1, "air_quality_classification")
        self.app.extensions["fogflow_database"].save_real_measurements(
            [
                {
                    "sensor_id": "openaq:station-1:sensor-2",
                    "source": "openaq",
                    "source_sensor_id": "sensor-2",
                    "station_id": "station-1",
                    "station_name": "Provider station",
                    "region": "Provider region",
                    "latitude": 19.2,
                    "longitude": 72.8,
                    "parameter": "pm10",
                    "value": 20,
                    "unit": "µg/m³",
                    "timestamp_utc": "2026-12-07T10:00:00+00:00",
                    "source_timestamp": "2026-12-07T10:00:00Z",
                    "source_measurement_id": "measurement-dedupe-key-2",
                    "source_mode": "real",
                    "ingested_at": "2026-12-07T10:01:00+00:00",
                }
            ]
        )
        provider.create_task(2, "air_quality_classification")

        unauthenticated = self.client.get(
            "/api/real/tasks",
        )
        self.assertEqual(unauthenticated.status_code, 200)

        response = self.client.get("/api/real/tasks")
        all_tasks = response.get_json()["tasks"]
        second_page = self.client.get("/api/real/tasks?limit=1&offset=1")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["source_mode"], "real")
        self.assertEqual(payload["limit"], 100)
        self.assertEqual(payload["offset"], 0)
        first_observation = next(
            task["input_observation"]
            for task in payload["tasks"]
            if task["task_id"] == first_task["task_id"]
        )
        self.assertEqual(
            first_observation["parameter"], "pm25"
        )
        self.assertEqual(
            first_observation["source"], "openaq"
        )
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(
            second_page.get_json()["tasks"][0]["task_id"], all_tasks[1]["task_id"]
        )
        self.assertEqual(first_task["source_mode"], "real")

    def test_real_task_generation_uses_real_measurement_and_is_idempotent(self):
        self._save_measurement()
        self._real_mode()

        created = self.client.post(
            "/api/real/tasks/generate",
            json={"measurement_id": 1, "operation": "anomaly_analysis"},
        )
        repeated = self.client.post(
            "/api/real/tasks/generate",
            json={"measurement_id": 1, "operation": "anomaly_analysis"},
        )

        self.assertEqual(created.status_code, 201)
        self.assertEqual(repeated.status_code, 201)
        task = created.get_json()["task"]
        self.assertEqual(task["source_mode"], "real")
        self.assertEqual(task["source_sensor_id"], "openaq:station-1:sensor-1")
        self.assertEqual(task["input_measurement_id"], 1)
        self.assertEqual(
            task["resource_estimate"]["calibration_status"], "not_calibrated"
        )
        self.assertEqual(task, repeated.get_json()["task"])

    def test_real_sensor_endpoints_are_isolated_from_demo_mode(self):
        self.assertEqual(
            self.client.get("/api/real/sensors/measurements").status_code,
            409,
        )
        self.assertEqual(
            self.client.post("/api/real/sensors/refresh").status_code,
            409,
        )

    def test_real_provider_status_reports_configuration_and_ingestion(self):
        self._real_mode()
        status = self.client.get("/api/mode/status").get_json()
        self.assertEqual(status["integrations"]["openaq"], "not_configured")
        self.assertEqual(status["integrations"]["mqtt"], "not_configured")
        self.assertIn("workload_generator", status["components"])


if __name__ == "__main__":
    unittest.main()
