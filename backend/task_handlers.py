import math
from typing import Any


HANDLER_NAMES = {
    "air_quality_classification",
    "anomaly_analysis",
    "trend_analysis",
}


class TaskHandlerError(ValueError):
    pass


def execute_allowed_task(
    handler: str, parameters: dict[str, Any]
) -> dict[str, Any]:
    if handler not in HANDLER_NAMES:
        raise TaskHandlerError("Task handler is not allowlisted.")
    if not isinstance(parameters, dict):
        raise TaskHandlerError("Task parameters must be an object.")
    required = {"parameter", "value", "unit", "timestamp_utc", "station_id"}
    if set(parameters) != required:
        raise TaskHandlerError("Task parameters do not match the approved schema.")
    parameter = parameters["parameter"]
    value = parameters["value"]
    unit = parameters["unit"]
    timestamp = parameters["timestamp_utc"]
    station_id = parameters["station_id"]
    if (
        not isinstance(parameter, str)
        or not parameter
        or not isinstance(unit, str)
        or not unit
        or not isinstance(timestamp, str)
        or not timestamp
        or not isinstance(station_id, str)
        or not station_id
        or isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise TaskHandlerError("Measurement parameters are invalid.")

    observation = {
        "station_id": station_id,
        "parameter": parameter,
        "value": float(value),
        "unit": unit,
        "timestamp_utc": timestamp,
    }
    if handler == "air_quality_classification":
        return {
            "handler": handler,
            "observation": observation,
            "result": {
                "status": "not_classified",
                "reason": (
                    "No calibrated, unit-specific classification thresholds are "
                    "configured."
                ),
            },
        }
    if handler == "anomaly_analysis":
        return {
            "handler": handler,
            "observation": observation,
            "result": {
                "status": "not_evaluated",
                "reason": "A single observation cannot establish an anomaly baseline.",
            },
        }
    return {
        "handler": handler,
        "observation": observation,
        "result": {
            "status": "insufficient_history",
            "reason": "Trend analysis requires multiple time-ordered observations.",
        },
    }
