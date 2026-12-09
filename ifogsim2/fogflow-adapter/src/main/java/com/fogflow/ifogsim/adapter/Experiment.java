package com.fogflow.ifogsim.adapter;

import java.time.OffsetDateTime;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.json.simple.JSONArray;
import org.json.simple.JSONObject;

final class Experiment {
    static final String SCHEMA_VERSION = "1.0";
    static final Set<String> ALGORITHMS = Set.of(
            "round_robin",
            "weighted_round_robin",
            "least_loaded",
            "adaptive_fog_cloud",
            "fuzzy_logic",
            "topsis",
            "ant_colony",
            "particle_swarm");

    final String experimentId;
    final long randomSeed;
    final String workloadMode;
    final double simulationTimeoutSeconds;
    final List<DeviceSpec> devices;
    final List<LinkSpec> links;
    final List<TaskSpec> tasks;
    final Map<String, PlacementSpec> placements;
    final Map<String, DeviceSpec> devicesById;

    private Experiment(
            String experimentId,
            long randomSeed,
            String workloadMode,
            double simulationTimeoutSeconds,
            List<DeviceSpec> devices,
            List<LinkSpec> links,
            List<TaskSpec> tasks,
            Map<String, PlacementSpec> placements,
            Map<String, DeviceSpec> devicesById) {
        this.experimentId = experimentId;
        this.randomSeed = randomSeed;
        this.workloadMode = workloadMode;
        this.simulationTimeoutSeconds = simulationTimeoutSeconds;
        this.devices = devices;
        this.links = links;
        this.tasks = tasks;
        this.placements = placements;
        this.devicesById = devicesById;
    }

    static Experiment parse(Object value) {
        JSONObject root = object(value, "request");
        keys(root, Set.of(
                "schema_version",
                "experiment_id",
                "random_seed",
                "engine",
                "workload_mode",
                "simulation_timeout_seconds",
                "devices",
                "network_topology",
                "tasks",
                "placement_plan"), "request");

        String schemaVersion = string(root.get("schema_version"), "schema_version");
        if (!SCHEMA_VERSION.equals(schemaVersion)) {
            throw invalid("Unsupported schema_version: " + schemaVersion);
        }
        String engine = string(root.get("engine"), "engine");
        if (!"ifogsim2".equals(engine)) {
            throw invalid("engine must be 'ifogsim2'.");
        }

        String experimentId = string(root.get("experiment_id"), "experiment_id");
        long seed = integer(root.get("random_seed"), "random_seed", 0, 4_294_967_295L);
        String workloadMode = root.containsKey("workload_mode")
                ? string(root.get("workload_mode"), "workload_mode")
                : "openaq";
        if (!Set.of("openaq", "synthetic").contains(workloadMode)) {
            throw invalid("workload_mode must be 'openaq' or 'synthetic'.");
        }
        double timeout = root.containsKey("simulation_timeout_seconds")
                ? number(root.get("simulation_timeout_seconds"), "simulation_timeout_seconds", 1, 1_000_000)
                : 2_000;
        if (timeout != Math.rint(timeout)) {
            throw invalid("simulation_timeout_seconds must be a whole number of seconds.");
        }

        List<DeviceSpec> devices = new ArrayList<>();
        Map<String, DeviceSpec> devicesById = new LinkedHashMap<>();
        Set<String> deviceNames = new HashSet<>();
        JSONArray deviceArray = array(root.get("devices"), "devices");
        if (deviceArray.isEmpty() || deviceArray.size() > 100) {
            throw invalid("devices must contain between 1 and 100 entries.");
        }
        for (int index = 0; index < deviceArray.size(); index++) {
            String path = "devices[" + index + "]";
            JSONObject item = object(deviceArray.get(index), path);
            keys(item, Set.of(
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
                    "power_model_parameters"), path);

            String id = string(item.get("device_id"), path + ".device_id");
            String name = string(item.get("device_name"), path + ".device_name");
            String type = string(item.get("device_type"), path + ".device_type");
            if (!type.equals("cloud") && !type.equals("edge")) {
                throw invalid(path + ".device_type must be 'cloud' or 'edge'.");
            }
            if (devicesById.containsKey(id)) {
                throw invalid("Duplicate device_id: " + id);
            }
            if (!deviceNames.add(name)) {
                throw invalid("Duplicate device_name: " + name);
            }

            int cores = (int) integer(item.get("cpu_cores"), path + ".cpu_cores", 1, 256);
            int ramMb = (int) integer(item.get("ram_mb"), path + ".ram_mb", 1, Integer.MAX_VALUE);
            int storageMb = (int) integer(item.get("storage_mb"), path + ".storage_mb", 1, Integer.MAX_VALUE);
            double rawMipsPerCore = number(item.get("mips_per_core"), path + ".mips_per_core", 1, Integer.MAX_VALUE);
            long mipsPerCore = Math.round(rawMipsPerCore);
            if (mipsPerCore < 1) {
                throw invalid(path + ".mips_per_core rounds to less than one MIPS.");
            }
            double uplinkMbps = number(item.get("uplink_bandwidth"), path + ".uplink_bandwidth", 0.000001, 10_000);
            double downlinkMbps = number(item.get("downlink_bandwidth"), path + ".downlink_bandwidth", 0.000001, 10_000);
            double processingRate = number(item.get("processing_rate"), path + ".processing_rate", 0, Double.MAX_VALUE);
            JSONObject power = object(item.get("power_model_parameters"), path + ".power_model_parameters");
            keys(power, Set.of("busy_watts", "idle_watts"), path + ".power_model_parameters");
            double busyWatts = number(power.get("busy_watts"), path + ".power_model_parameters.busy_watts", 0.000001, Double.MAX_VALUE);
            double idleWatts = number(power.get("idle_watts"), path + ".power_model_parameters.idle_watts", 0.000001, Double.MAX_VALUE);
            if (busyWatts < idleWatts) {
                throw invalid(path + ".power_model_parameters.busy_watts must be at least idle_watts.");
            }

            DeviceSpec spec = new DeviceSpec(
                    id, name, type, cores, ramMb, storageMb, rawMipsPerCore, mipsPerCore,
                    uplinkMbps, downlinkMbps, processingRate, busyWatts, idleWatts);
            devices.add(spec);
            devicesById.put(id, spec);
        }

        List<LinkSpec> links = new ArrayList<>();
        JSONArray linkArray = array(root.get("network_topology"), "network_topology");
        if (linkArray.size() > devices.size() - 1) {
            throw invalid("network_topology may contain at most devices.length - 1 links.");
        }
        Map<String, String> parentByChild = new HashMap<>();
        Map<String, Double> downlinkByParent = new HashMap<>();
        for (int index = 0; index < linkArray.size(); index++) {
            String path = "network_topology[" + index + "]";
            JSONObject item = object(linkArray.get(index), path);
            keys(item, Set.of(
                    "source_device_id",
                    "destination_device_id",
                    "bandwidth",
                    "latency_ms",
                    "link_type"), path);
            String sourceId = string(item.get("source_device_id"), path + ".source_device_id");
            String destinationId = string(item.get("destination_device_id"), path + ".destination_device_id");
            DeviceSpec source = devicesById.get(sourceId);
            DeviceSpec destination = devicesById.get(destinationId);
            if (source == null || destination == null) {
                throw invalid(path + " references an unknown device.");
            }
            if (sourceId.equals(destinationId)) {
                throw invalid(path + " cannot connect a device to itself.");
            }
            if (parentByChild.putIfAbsent(destinationId, sourceId) != null) {
                throw invalid("Device " + destinationId + " has more than one parent link.");
            }

            double bandwidthMbps = number(item.get("bandwidth"), path + ".bandwidth", 0.000001, 10_000);
            double latencyMs = number(item.get("latency_ms"), path + ".latency_ms", 0, 60_000);
            String linkType = string(item.get("link_type"), path + ".link_type");
            if (!"parent_child".equals(linkType)) {
                throw invalid(path + ".link_type must be 'parent_child'; other link types are not represented by this adapter.");
            }
            if (bandwidthMbps > source.downlinkMbps || bandwidthMbps > destination.uplinkMbps) {
                throw invalid(path + ".bandwidth cannot exceed the source downlink or destination uplink capacity.");
            }

            Double existingBandwidth = downlinkByParent.putIfAbsent(sourceId, bandwidthMbps);
            if (existingBandwidth != null && Math.abs(existingBandwidth - bandwidthMbps) > 1e-9) {
                throw invalid("iFogSim2 models one shared downlink bandwidth per device; sibling links from "
                        + sourceId + " must use the same bandwidth.");
            }
            links.add(new LinkSpec(sourceId, destinationId, bandwidthMbps, latencyMs, linkType));
        }
        validateTopology(devices, links, parentByChild);

        List<TaskSpec> tasks = new ArrayList<>();
        Set<String> taskIds = new HashSet<>();
        JSONArray taskArray = array(root.get("tasks"), "tasks");
        if (taskArray.isEmpty() || taskArray.size() > 100) {
            throw invalid("tasks must contain between 1 and 100 entries.");
        }
        for (int index = 0; index < taskArray.size(); index++) {
            String path = "tasks[" + index + "]";
            JSONObject item = object(taskArray.get(index), path);
            keys(item, Set.of(
                    "task_id",
                    "operation",
                    "input_type",
                    "input_observation_id",
                    "input_observation_source",
                    "input_value",
                    "input_unit",
                    "input_timestamp",
                    "sensor_gateway_device_id",
                    "synthetic_workload",
                    "cpu_requirement",
                    "ram_requirement_mb",
                    "storage_requirement_mb",
                    "network_payload_mb",
                    "estimated_work_length"), path);
            String id = string(item.get("task_id"), path + ".task_id");
            if (!taskIds.add(id)) {
                throw invalid("Duplicate task_id: " + id);
            }
            String operation = string(item.get("operation"), path + ".operation");
            String inputType = item.containsKey("input_type")
                    ? string(item.get("input_type"), path + ".input_type")
                    : "openaq";
            if (!Set.of("openaq", "synthetic").contains(inputType)
                    || !inputType.equals(workloadMode)) {
                throw invalid(path + ".input_type must match request.workload_mode.");
            }
            String observationId = null;
            String observationSource = null;
            Double inputValue = null;
            String inputUnit = null;
            String inputTimestamp = null;
            Map<String, Object> syntheticWorkload = null;
            Double syntheticCpu = null;
            Double syntheticMemory = null;
            Double syntheticStorage = null;
            Double syntheticPayload = null;
            if ("openaq".equals(inputType)) {
                observationId = string(item.get("input_observation_id"), path + ".input_observation_id");
                observationSource = string(item.get("input_observation_source"), path + ".input_observation_source");
                inputValue = number(item.get("input_value"), path + ".input_value", -Double.MAX_VALUE, Double.MAX_VALUE);
                inputUnit = string(item.get("input_unit"), path + ".input_unit");
                inputTimestamp = string(item.get("input_timestamp"), path + ".input_timestamp");
                try {
                    OffsetDateTime.parse(inputTimestamp);
                } catch (RuntimeException exception) {
                    throw invalid(path + ".input_timestamp must be an ISO-8601 timestamp with an offset.");
                }
                if (item.containsKey("synthetic_workload")) {
                    throw invalid(path + " cannot mix OpenAQ observation fields and synthetic_workload.");
                }
            } else {
                for (String observationField : List.of(
                        "input_observation_id",
                        "input_observation_source",
                        "input_value",
                        "input_unit",
                        "input_timestamp")) {
                    if (item.containsKey(observationField)) {
                        throw invalid(path + " synthetic tasks must not contain sensor observation fields.");
                    }
                }
                JSONObject descriptor = object(
                        item.get("synthetic_workload"),
                        path + ".synthetic_workload");
                keys(descriptor, Set.of(
                        "label",
                        "profile",
                        "task_index",
                        "random_seed",
                        "resource_estimate",
                        "calibration_status",
                        "sensor_observation_included"),
                        path + ".synthetic_workload");
                if (!"SYNTHETIC".equals(string(
                            descriptor.get("label"),
                            path + ".synthetic_workload.label"))
                        || !"UNCALIBRATED".equals(string(
                            descriptor.get("calibration_status"),
                            path + ".synthetic_workload.calibration_status"))
                        || !Boolean.FALSE.equals(
                            descriptor.get("sensor_observation_included"))) {
                    throw invalid(
                            path + ".synthetic_workload must be explicitly SYNTHETIC and contain no sensor observation.");
                }
                string(descriptor.get("profile"), path + ".synthetic_workload.profile");
                integer(descriptor.get("task_index"), path + ".synthetic_workload.task_index", 1, Integer.MAX_VALUE);
                integer(descriptor.get("random_seed"), path + ".synthetic_workload.random_seed", 0, 4_294_967_295L);
                JSONObject estimate = object(
                        descriptor.get("resource_estimate"),
                        path + ".synthetic_workload.resource_estimate");
                keys(estimate, Set.of(
                        "cpu_cores",
                        "memory_mb",
                        "storage_mb",
                        "network_payload_mb",
                        "estimated_processing_ms"),
                        path + ".synthetic_workload.resource_estimate");
                syntheticCpu = number(
                        estimate.get("cpu_cores"),
                        path + ".synthetic_workload.resource_estimate.cpu_cores",
                        0.000001,
                        1);
                syntheticMemory = number(
                        estimate.get("memory_mb"),
                        path + ".synthetic_workload.resource_estimate.memory_mb",
                        0,
                        Integer.MAX_VALUE);
                syntheticStorage = number(
                        estimate.get("storage_mb"),
                        path + ".synthetic_workload.resource_estimate.storage_mb",
                        0,
                        Integer.MAX_VALUE);
                syntheticPayload = number(
                        estimate.get("network_payload_mb"),
                        path + ".synthetic_workload.resource_estimate.network_payload_mb",
                        0,
                        1_000_000);
                number(
                        estimate.get("estimated_processing_ms"),
                        path + ".synthetic_workload.resource_estimate.estimated_processing_ms",
                        0.000001,
                        Double.MAX_VALUE);
                syntheticWorkload = new LinkedHashMap<>();
                for (Object key : descriptor.keySet()) {
                    syntheticWorkload.put(String.valueOf(key), descriptor.get(key));
                }
            }
            String gatewayId = string(item.get("sensor_gateway_device_id"), path + ".sensor_gateway_device_id");
            if (!devicesById.containsKey(gatewayId)) {
                throw invalid(path + ".sensor_gateway_device_id references an unknown device.");
            }
            double cpuRequirement = number(item.get("cpu_requirement"), path + ".cpu_requirement", 0.000001, 256);
            int ramRequirementMb = (int) integer(item.get("ram_requirement_mb"), path + ".ram_requirement_mb", 0, Integer.MAX_VALUE);
            int storageRequirementMb = (int) integer(item.get("storage_requirement_mb"), path + ".storage_requirement_mb", 0, Integer.MAX_VALUE);
            double networkPayloadMb = number(item.get("network_payload_mb"), path + ".network_payload_mb", 0, 1_000_000);
            double workLength = number(item.get("estimated_work_length"), path + ".estimated_work_length", 1, Long.MAX_VALUE);
            if (networkPayloadMb * 1_048_576.0 > Long.MAX_VALUE) {
                throw invalid(path + ".network_payload_mb is too large to represent as a tuple.");
            }
            if ("synthetic".equals(inputType)
                    && (Math.abs(syntheticCpu - cpuRequirement) > 1e-9
                            || Math.ceil(syntheticMemory) != ramRequirementMb
                            || Math.ceil(syntheticStorage) != storageRequirementMb
                            || Math.abs(syntheticPayload - networkPayloadMb) > 1e-9)) {
                throw invalid(path + " resource requirements do not match its synthetic workload descriptor.");
            }

            tasks.add(new TaskSpec(
                    id, operation, inputType, observationId, observationSource,
                    inputValue, inputUnit, inputTimestamp, syntheticWorkload,
                    gatewayId, cpuRequirement, ramRequirementMb,
                    storageRequirementMb, networkPayloadMb, workLength));
        }

        Map<String, PlacementSpec> placements = new LinkedHashMap<>();
        JSONArray placementArray = array(root.get("placement_plan"), "placement_plan");
        for (int index = 0; index < placementArray.size(); index++) {
            String path = "placement_plan[" + index + "]";
            JSONObject item = object(placementArray.get(index), path);
            keys(item, Set.of("task_id", "selected_device_id", "scheduling_algorithm"), path);
            String taskId = string(item.get("task_id"), path + ".task_id");
            String deviceId = string(item.get("selected_device_id"), path + ".selected_device_id");
            String algorithm = string(item.get("scheduling_algorithm"), path + ".scheduling_algorithm");
            if (!taskIds.contains(taskId)) {
                throw invalid(path + ".task_id references an unknown task.");
            }
            if (!devicesById.containsKey(deviceId)) {
                throw invalid(path + ".selected_device_id references an unknown device.");
            }
            if (!ALGORITHMS.contains(algorithm)) {
                throw invalid(path + ".scheduling_algorithm must name one of FogFlow's eight existing algorithms.");
            }
            if (placements.putIfAbsent(taskId, new PlacementSpec(taskId, deviceId, algorithm)) != null) {
                throw invalid("Duplicate placement for task_id: " + taskId);
            }
        }
        if (placements.size() != tasks.size()) {
            throw invalid("placement_plan must contain exactly one entry for every task.");
        }

        return new Experiment(
                experimentId, seed, workloadMode, timeout,
                tasksDevices(devices), links, tasks, placements, devicesById);
    }

    private static List<DeviceSpec> tasksDevices(List<DeviceSpec> devices) {
        return List.copyOf(devices);
    }

    private static void validateTopology(
            List<DeviceSpec> devices,
            List<LinkSpec> links,
            Map<String, String> parentByChild) {
        List<DeviceSpec> roots = devices.stream()
                .filter(device -> !parentByChild.containsKey(device.id))
                .toList();
        if (roots.size() != 1 || !"cloud".equals(roots.get(0).type)) {
            throw invalid("network_topology must form one connected parent-child tree with exactly one cloud root.");
        }
        if (links.size() != devices.size() - 1) {
            throw invalid("network_topology must connect every device in one parent-child tree.");
        }

        Map<String, List<String>> children = new HashMap<>();
        for (LinkSpec link : links) {
            children.computeIfAbsent(link.sourceId, ignored -> new ArrayList<>()).add(link.destinationId);
        }
        Set<String> visited = new LinkedHashSet<>();
        ArrayDeque<String> pending = new ArrayDeque<>();
        pending.add(roots.get(0).id);
        while (!pending.isEmpty()) {
            String current = pending.removeFirst();
            if (!visited.add(current)) {
                throw invalid("network_topology contains a cycle.");
            }
            pending.addAll(children.getOrDefault(current, List.of()));
        }
        if (visited.size() != devices.size()) {
            throw invalid("network_topology contains a cycle or disconnected device.");
        }
    }

    private static JSONObject object(Object value, String path) {
        if (!(value instanceof JSONObject result)) {
            throw invalid(path + " must be a JSON object.");
        }
        return result;
    }

    private static JSONArray array(Object value, String path) {
        if (!(value instanceof JSONArray result)) {
            throw invalid(path + " must be a JSON array.");
        }
        return result;
    }

    private static String string(Object value, String path) {
        if (!(value instanceof String result) || result.isBlank() || result.length() > 256) {
            throw invalid(path + " must be a non-empty string of at most 256 characters.");
        }
        return result;
    }

    private static double number(Object value, String path, double minimum, double maximum) {
        if (!(value instanceof Number number)) {
            throw invalid(path + " must be a number.");
        }
        double result = number.doubleValue();
        if (!Double.isFinite(result) || result < minimum || result > maximum) {
            throw invalid(path + " must be finite and between " + minimum + " and " + maximum + ".");
        }
        return result;
    }

    private static long integer(Object value, String path, long minimum, long maximum) {
        double result = number(value, path, minimum, maximum);
        if (result != Math.rint(result)) {
            throw invalid(path + " must be an integer.");
        }
        return (long) result;
    }

    private static void keys(JSONObject object, Set<String> allowed, String path) {
        for (Object key : object.keySet()) {
            if (!(key instanceof String name) || !allowed.contains(name)) {
                throw invalid(path + " contains unsupported field: " + key);
            }
        }
    }

    private static IllegalArgumentException invalid(String message) {
        return new IllegalArgumentException(message);
    }

    static final class DeviceSpec {
        final String id;
        final String name;
        final String type;
        final int cpuCores;
        final int ramMb;
        final int storageMb;
        final double configuredMipsPerCore;
        final long mipsPerCore;
        final double uplinkMbps;
        final double downlinkMbps;
        final double processingRate;
        final double busyWatts;
        final double idleWatts;

        DeviceSpec(
                String id, String name, String type, int cpuCores, int ramMb, int storageMb,
                double configuredMipsPerCore, long mipsPerCore, double uplinkMbps,
                double downlinkMbps, double processingRate, double busyWatts, double idleWatts) {
            this.id = id;
            this.name = name;
            this.type = type;
            this.cpuCores = cpuCores;
            this.ramMb = ramMb;
            this.storageMb = storageMb;
            this.configuredMipsPerCore = configuredMipsPerCore;
            this.mipsPerCore = mipsPerCore;
            this.uplinkMbps = uplinkMbps;
            this.downlinkMbps = downlinkMbps;
            this.processingRate = processingRate;
            this.busyWatts = busyWatts;
            this.idleWatts = idleWatts;
        }
    }

    static final class LinkSpec {
        final String sourceId;
        final String destinationId;
        final double bandwidthMbps;
        final double latencyMs;
        final String type;

        LinkSpec(String sourceId, String destinationId, double bandwidthMbps, double latencyMs, String type) {
            this.sourceId = sourceId;
            this.destinationId = destinationId;
            this.bandwidthMbps = bandwidthMbps;
            this.latencyMs = latencyMs;
            this.type = type;
        }
    }

    static final class TaskSpec {
        final String id;
        final String operation;
        final String inputType;
        final String observationId;
        final String observationSource;
        final Double inputValue;
        final String inputUnit;
        final String inputTimestamp;
        final Map<String, Object> syntheticWorkload;
        final String sensorGatewayDeviceId;
        final double cpuRequirement;
        final int ramRequirementMb;
        final int storageRequirementMb;
        final double networkPayloadMb;
        final double estimatedWorkLength;

        TaskSpec(
                String id, String operation, String inputType,
                String observationId, String observationSource,
                Double inputValue, String inputUnit, String inputTimestamp,
                Map<String, Object> syntheticWorkload, String sensorGatewayDeviceId,
                double cpuRequirement, int ramRequirementMb, int storageRequirementMb,
                double networkPayloadMb, double estimatedWorkLength) {
            this.id = id;
            this.operation = operation;
            this.inputType = inputType;
            this.observationId = observationId;
            this.observationSource = observationSource;
            this.inputValue = inputValue;
            this.inputUnit = inputUnit;
            this.inputTimestamp = inputTimestamp;
            this.syntheticWorkload = syntheticWorkload;
            this.sensorGatewayDeviceId = sensorGatewayDeviceId;
            this.cpuRequirement = cpuRequirement;
            this.ramRequirementMb = ramRequirementMb;
            this.storageRequirementMb = storageRequirementMb;
            this.networkPayloadMb = networkPayloadMb;
            this.estimatedWorkLength = estimatedWorkLength;
        }
    }

    static final class PlacementSpec {
        final String taskId;
        final String deviceId;
        final String algorithm;

        PlacementSpec(String taskId, String deviceId, String algorithm) {
            this.taskId = taskId;
            this.deviceId = deviceId;
            this.algorithm = algorithm;
        }
    }
}
