from __future__ import annotations

import math
from typing import Any


DEVICE_FIELDS = {
    "device_id",
    "device_name",
    "device_type",
    "cpu_cores",
    "ram_mb",
    "storage_mb",
    "mips_per_core",
    "uplink_bandwidth",
    "downlink_bandwidth",
    "processing_rate",
    "power_model_parameters",
}
LINK_FIELDS = {
    "source_device_id",
    "destination_device_id",
    "bandwidth",
    "latency_ms",
    "link_type",
}


def validate_topology(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"devices", "network_topology"}:
        raise ValueError("Topology must contain only devices and network_topology.")
    devices = value["devices"]
    links = value["network_topology"]
    if not isinstance(devices, list) or not 1 <= len(devices) <= 100:
        raise ValueError("Topology must contain between 1 and 100 devices.")
    if not isinstance(links, list) or len(links) > len(devices) - 1:
        raise ValueError("Topology links must form a connected parent-child tree.")

    normalized_devices = []
    devices_by_id: dict[str, dict[str, Any]] = {}
    names: set[str] = set()
    for index, value_device in enumerate(devices):
        path = f"devices[{index}]"
        if not isinstance(value_device, dict) or set(value_device) != DEVICE_FIELDS:
            raise ValueError(f"{path} does not match the supported iFogSim2 device schema.")
        device_id = _string(value_device["device_id"], f"{path}.device_id")
        name = _string(value_device["device_name"], f"{path}.device_name")
        device_type = value_device["device_type"]
        if device_type not in {"cloud", "edge"}:
            raise ValueError(f"{path}.device_type must be cloud or edge.")
        if device_id in devices_by_id or name in names:
            raise ValueError("Device IDs and names must be unique.")
        power = value_device["power_model_parameters"]
        if not isinstance(power, dict) or set(power) != {"busy_watts", "idle_watts"}:
            raise ValueError(f"{path}.power_model_parameters must contain busy_watts and idle_watts.")
        normalized_power = {
            "busy_watts": _number(power["busy_watts"], f"{path}.power_model_parameters.busy_watts", 0.000001, float("inf")),
            "idle_watts": _number(power["idle_watts"], f"{path}.power_model_parameters.idle_watts", 0.000001, float("inf")),
        }
        if normalized_power["busy_watts"] < normalized_power["idle_watts"]:
            raise ValueError(f"{path}.power_model_parameters.busy_watts must be at least idle_watts.")
        device = {
            "device_id": device_id,
            "device_name": name,
            "device_type": device_type,
            "cpu_cores": _integer(value_device["cpu_cores"], f"{path}.cpu_cores", 1, 256),
            "ram_mb": _integer(value_device["ram_mb"], f"{path}.ram_mb", 1, 2_147_483_647),
            "storage_mb": _integer(value_device["storage_mb"], f"{path}.storage_mb", 1, 2_147_483_647),
            "mips_per_core": _integer(value_device["mips_per_core"], f"{path}.mips_per_core", 1, 2_147_483_647),
            "uplink_bandwidth": _number(value_device["uplink_bandwidth"], f"{path}.uplink_bandwidth", 0.000001, 10_000),
            "downlink_bandwidth": _number(value_device["downlink_bandwidth"], f"{path}.downlink_bandwidth", 0.000001, 10_000),
            "processing_rate": _number(value_device["processing_rate"], f"{path}.processing_rate", 0, float("inf")),
            "power_model_parameters": normalized_power,
        }
        normalized_devices.append(device)
        devices_by_id[device_id] = device
        names.add(name)

    roots = [device for device in normalized_devices if device["device_type"] == "cloud"]
    if len(roots) != 1:
        raise ValueError("Topology must contain exactly one cloud root.")

    normalized_links = []
    parent_by_child: dict[str, str] = {}
    children_by_parent: dict[str, list[str]] = {}
    bandwidth_by_parent: dict[str, float] = {}
    for index, value_link in enumerate(links):
        path = f"network_topology[{index}]"
        if not isinstance(value_link, dict) or set(value_link) != LINK_FIELDS:
            raise ValueError(f"{path} does not match the supported parent-child link schema.")
        source_id = _string(value_link["source_device_id"], f"{path}.source_device_id")
        destination_id = _string(value_link["destination_device_id"], f"{path}.destination_device_id")
        source = devices_by_id.get(source_id)
        destination = devices_by_id.get(destination_id)
        if source is None or destination is None or source_id == destination_id:
            raise ValueError(f"{path} must connect two different configured devices.")
        if destination_id in parent_by_child:
            raise ValueError(f"Device {destination_id} cannot have more than one parent.")
        bandwidth = _number(value_link["bandwidth"], f"{path}.bandwidth", 0.000001, 10_000)
        latency = _number(value_link["latency_ms"], f"{path}.latency_ms", 0, 60_000)
        if value_link["link_type"] != "parent_child":
            raise ValueError(f"{path}.link_type must be parent_child.")
        if bandwidth > source["downlink_bandwidth"] or bandwidth > destination["uplink_bandwidth"]:
            raise ValueError(f"{path}.bandwidth exceeds a connected device capacity.")
        prior_bandwidth = bandwidth_by_parent.setdefault(source_id, bandwidth)
        if not math.isclose(prior_bandwidth, bandwidth, rel_tol=0, abs_tol=1e-9):
            raise ValueError(f"Sibling links from {source_id} must share one bandwidth.")
        parent_by_child[destination_id] = source_id
        children_by_parent.setdefault(source_id, []).append(destination_id)
        normalized_links.append(
            {
                "source_device_id": source_id,
                "destination_device_id": destination_id,
                "bandwidth": bandwidth,
                "latency_ms": latency,
                "link_type": "parent_child",
            }
        )

    root_id = roots[0]["device_id"]
    if parent_by_child.get(root_id) is not None or len(normalized_links) != len(normalized_devices) - 1:
        raise ValueError("Topology must form one connected parent-child tree rooted at the cloud device.")
    visited: set[str] = set()
    pending = [root_id]
    while pending:
        current = pending.pop()
        if current in visited:
            raise ValueError("Topology contains a cycle.")
        visited.add(current)
        pending.extend(children_by_parent.get(current, []))
    if len(visited) != len(normalized_devices):
        raise ValueError("Topology contains a disconnected device.")

    return {"devices": normalized_devices, "network_topology": normalized_links}


def scheduler_nodes(topology: dict[str, Any]) -> list[dict[str, Any]]:
    devices = topology["devices"]
    links = topology["network_topology"]
    parents = {link["destination_device_id"]: link for link in links}
    output = []
    for device in devices:
        device_id = device["device_id"]
        path_links = []
        cursor = device_id
        while cursor in parents:
            link = parents[cursor]
            path_links.append(link)
            cursor = link["source_device_id"]
        path_bandwidth = min(
            [device["uplink_bandwidth"], device["downlink_bandwidth"]]
            + [link["bandwidth"] for link in path_links]
        )
        path_latency = sum(link["latency_ms"] for link in path_links)
        storage_gb = device["storage_mb"] / 1024
        output.append(
            {
                "node_id": device_id,
                "name": device["device_name"],
                "hardware_profile": "heterogeneous",
                "experiment_type": "REAL_SENSOR_SIMULATED_INFRASTRUCTURE",
                "provenance": "SIMULATED",
                "source_mode": "virtual",
                "created_at": "",
                "config": {
                    "cpu_cores": float(device["cpu_cores"]),
                    "ram_mb": float(device["ram_mb"]),
                    "storage_gb": storage_gb,
                    "network_latency_ms": path_latency,
                    "bandwidth_mbps": path_bandwidth,
                    "node_type": device["device_type"],
                    "cpu_utilization_percent": 0.0,
                    "ram_utilization_percent": 0.0,
                    "cpu_available_cores": float(device["cpu_cores"]),
                    "ram_available_mb": float(device["ram_mb"]),
                    "storage_used_gb": 0.0,
                    "storage_free_gb": storage_gb,
                    "online": True,
                    "availability_percent": 100.0,
                    "failure_probability": 0.0,
                    "recovery_probability": 0.0,
                    "metric_provenance": "SIMULATED_VIRTUAL_INFRASTRUCTURE",
                },
            }
        )
    return output


def _string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{field} must be a non-empty string of at most 256 characters.")
    return value


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number.")
    normalized = float(value)
    if not math.isfinite(normalized) or normalized < minimum or normalized > maximum:
        raise ValueError(f"{field} must be finite and between {minimum} and {maximum}.")
    return normalized


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    normalized = _number(value, field, minimum, maximum)
    if normalized != math.floor(normalized):
        raise ValueError(f"{field} must be an integer.")
    return int(normalized)
