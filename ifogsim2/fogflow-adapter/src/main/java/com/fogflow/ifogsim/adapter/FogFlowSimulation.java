package com.fogflow.ifogsim.adapter;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.cloudbus.cloudsim.Host;
import org.cloudbus.cloudsim.Log;
import org.cloudbus.cloudsim.Pe;
import org.cloudbus.cloudsim.Storage;
import org.cloudbus.cloudsim.core.CloudSim;
import org.cloudbus.cloudsim.power.PowerHost;
import org.cloudbus.cloudsim.provisioners.RamProvisionerSimple;
import org.cloudbus.cloudsim.sdn.overbooking.BwProvisionerOverbooking;
import org.cloudbus.cloudsim.sdn.overbooking.PeProvisionerOverbooking;
import org.fog.application.AppEdge;
import org.fog.application.AppLoop;
import org.fog.application.Application;
import org.fog.application.selectivity.FractionalSelectivity;
import org.fog.entities.Actuator;
import org.fog.entities.FogDevice;
import org.fog.entities.FogDeviceCharacteristics;
import org.fog.entities.FogBroker;
import org.fog.entities.Sensor;
import org.fog.entities.Tuple;
import org.fog.placement.ModuleMapping;
import org.fog.placement.ModulePlacementMapping;
import org.fog.scheduler.StreamOperatorScheduler;
import org.fog.utils.Config;
import org.fog.utils.FogLinearPowerModel;
import org.fog.utils.FogUtils;
import org.fog.utils.NetworkUsageMonitor;
import org.fog.utils.TimeKeeper;

final class FogFlowSimulation {
    private static final String APP_ID = "fogflow-ifogsim-adapter";

    private final Experiment experiment;
    private final Map<String, FogFlowFogDevice> fogDevicesById = new LinkedHashMap<>();
    private final List<FogFlowFogDevice> energyTrackedDevices = new ArrayList<>();
    private final Map<String, String> rejectedTasks = new LinkedHashMap<>();
    private final Map<String, AcceptedTask> acceptedTasks = new LinkedHashMap<>();
    private final Map<String, CompletionActuator.TaskCompletion> completions = new HashMap<>();
    private final List<Map<String, Object>> events = new ArrayList<>();

    FogFlowSimulation(Experiment experiment) {
        this.experiment = experiment;
    }

    Map<String, Object> run() throws Exception {
        List<Experiment.TaskSpec> admitted = admitTasks();
        if (admitted.isEmpty()) {
            return result(false, null);
        }

        Log.disable();
        Config.MAX_SIMULATION_TIME = (int) Math.ceil(experiment.simulationTimeoutSeconds);
        CloudSim.init(1, Calendar.getInstance(), false);
        FogBroker broker = new FogBroker("fogflow-adapter-broker");

        List<FogDevice> fogDevices = createFogDevices();
        Application application = createApplication(broker.getId());
        List<Sensor> sensors = new ArrayList<>();
        List<Actuator> actuators = new ArrayList<>();
        ModuleMapping mapping = ModuleMapping.createModuleMapping();

        for (AcceptedTask task : acceptedTasks.values()) {
            int gatewayId = fogDevicesById.get(task.spec.sensorGatewayDeviceId).getId();
            int selectedDeviceId = fogDevicesById.get(task.placement.deviceId).getId();
            if ("openaq".equals(task.spec.inputType)) {
                sensors.add(new OneShotObservationSensor(
                        task.sensorName,
                        task.inputTupleType,
                        broker.getId(),
                        APP_ID,
                        gatewayId,
                        task.spec));
            } else {
                new OneShotSyntheticWorkloadSource(
                        task.sensorName,
                        APP_ID,
                        task.inputTupleType,
                        broker.getId(),
                        gatewayId,
                        application);
            }
            CompletionActuator actuator = new CompletionActuator(
                    task.actuatorName,
                    broker.getId(),
                    APP_ID,
                    task.actuatorType,
                    selectedDeviceId,
                    task.spec.id,
                    completion -> completions.put(completion.taskId, completion));
            actuators.add(actuator);
            mapping.addModuleToDevice(task.moduleName, fogDevicesById.get(task.placement.deviceId).getName());
        }

        ModulePlacementMapping modulePlacement = new ModulePlacementMapping(fogDevices, application, mapping);
        verifyModulePlacements(modulePlacement);

        FogFlowController controller = new FogFlowController(
                "fogflow-adapter-controller", fogDevices, sensors, actuators, energyTrackedDevices);
        controller.submitApplication(application, modulePlacement);
        CloudSim.terminateSimulation(experiment.simulationTimeoutSeconds);
        events.add(event("SIMULATION_STARTED", 0.0, null, null));
        double simulationClockEnd = CloudSim.startSimulation();
        Map<String, Object> response = result(true, simulationClockEnd);
        events.add(event("SIMULATION_STOPPED", simulationClockEnd, null, null));
        response.put("events", events);
        return response;
    }

    private List<Experiment.TaskSpec> admitTasks() {
        Map<String, ResourceUsage> used = new HashMap<>();
        List<Experiment.TaskSpec> admitted = new ArrayList<>();

        for (int index = 0; index < experiment.tasks.size(); index++) {
            Experiment.TaskSpec task = experiment.tasks.get(index);
            Experiment.PlacementSpec placement = experiment.placements.get(task.id);
            Experiment.DeviceSpec device = experiment.devicesById.get(placement.deviceId);
            ResourceUsage current = used.computeIfAbsent(device.id, ignored -> new ResourceUsage());
            String rejection = null;
            if (task.cpuRequirement > 1.0) {
                rejection = "This adapter models each task module as one processing element; cpu_requirement cannot exceed one core.";
            } else {
                long requestedMips = Math.max(1L, (long) Math.ceil(task.cpuRequirement * device.mipsPerCore));
                long totalMips = Math.multiplyExact((long) device.cpuCores, device.mipsPerCore);
                if (requestedMips > device.mipsPerCore || current.mips + requestedMips > totalMips) {
                    rejection = "Insufficient unreserved CPU MIPS on the selected device.";
                } else if (current.ramMb + task.ramRequirementMb > device.ramMb) {
                    rejection = "Insufficient unreserved RAM on the selected device.";
                } else if (current.storageMb + task.storageRequirementMb > device.storageMb) {
                    rejection = "Insufficient unreserved storage on the selected device.";
                }
                if (rejection == null) {
                    current.mips += requestedMips;
                    current.ramMb += task.ramRequirementMb;
                    current.storageMb += task.storageRequirementMb;
                }
            }

            if (rejection != null) {
                rejectedTasks.put(task.id, rejection);
                events.add(event("TASK_REJECTED", 0.0, task.id, rejection));
                continue;
            }
            String suffix = String.format("%03d", index + 1);
            acceptedTasks.put(task.id, new AcceptedTask(
                    task,
                    placement,
                    "sensor_" + suffix,
                    "input_" + suffix,
                    "module_" + suffix,
                    "output_" + suffix,
                    "actuator_" + suffix,
                    (int) Math.ceil(task.cpuRequirement * device.mipsPerCore)));
            admitted.add(task);
        }
        return admitted;
    }

    private List<FogDevice> createFogDevices() throws Exception {
        Map<String, Double> uplinkMbps = new HashMap<>();
        Map<String, Double> downlinkMbps = new HashMap<>();
        Map<String, Double> uplinkLatencyMs = new HashMap<>();
        for (Experiment.LinkSpec link : experiment.links) {
            uplinkMbps.put(link.destinationId, link.bandwidthMbps);
            downlinkMbps.put(link.sourceId, link.bandwidthMbps);
            uplinkLatencyMs.put(link.destinationId, link.latencyMs);
        }

        List<FogDevice> result = new ArrayList<>();
        Map<String, Integer> depth = topologyDepths();
        int deviceIndex = 0;
        for (Experiment.DeviceSpec spec : experiment.devices) {
            double upMbps = uplinkMbps.getOrDefault(spec.id, spec.uplinkMbps);
            double downMbps = downlinkMbps.getOrDefault(spec.id, spec.downlinkMbps);
            double upBytesPerSecond = mbpsToBytesPerSecond(upMbps);
            double downBytesPerSecond = mbpsToBytesPerSecond(downMbps);
            FogFlowFogDevice device = createFogDevice(
                    spec,
                    "fogflow_device_" + deviceIndex++,
                    upBytesPerSecond,
                    downBytesPerSecond,
                    millisToSeconds(uplinkLatencyMs.getOrDefault(spec.id, 0.0)));
            device.setParentId(-1);
            device.setLevel(depth.get(spec.id));
            fogDevicesById.put(spec.id, device);
            energyTrackedDevices.add(device);
            result.add(device);
        }
        for (Experiment.LinkSpec link : experiment.links) {
            FogFlowFogDevice child = fogDevicesById.get(link.destinationId);
            child.setParentId(fogDevicesById.get(link.sourceId).getId());
        }
        return result;
    }

    private FogFlowFogDevice createFogDevice(
            Experiment.DeviceSpec spec,
            String entityName,
            double uplinkBytesPerSecond,
            double downlinkBytesPerSecond,
            double uplinkLatencySeconds) throws Exception {
        List<Pe> processingElements = new ArrayList<>();
        for (int index = 0; index < spec.cpuCores; index++) {
            processingElements.add(new Pe(index, new PeProvisionerOverbooking(spec.mipsPerCore)));
        }
        long hostBandwidth = Math.max(
                1_000L,
                (long) Math.ceil(Math.max(uplinkBytesPerSecond, downlinkBytesPerSecond)));
        if (hostBandwidth > Integer.MAX_VALUE) {
            throw new IllegalArgumentException("Device " + spec.id + " bandwidth exceeds iFogSim2 host limits.");
        }

        PowerHost host = new PowerHost(
                FogUtils.generateEntityId(),
                new RamProvisionerSimple(spec.ramMb),
                new BwProvisionerOverbooking((int) hostBandwidth),
                spec.storageMb,
                processingElements,
                new StreamOperatorScheduler(processingElements),
                new FogLinearPowerModel(spec.busyWatts, spec.idleWatts));
        List<Host> hosts = new ArrayList<>();
        hosts.add(host);
        FogDeviceCharacteristics characteristics = new FogDeviceCharacteristics(
                "x86",
                "Linux",
                "Xen",
                host,
                0,
                0,
                0,
                0,
                0);
        return new FogFlowFogDevice(
                entityName,
                characteristics,
                new org.fog.policy.AppModuleAllocationPolicy(hosts),
                new ArrayList<Storage>(),
                10,
                uplinkBytesPerSecond,
                downlinkBytesPerSecond,
                uplinkLatencySeconds,
                spec.processingRate);
    }

    private Application createApplication(int userId) {
        Application application = Application.createApplication(APP_ID, userId);
        List<AppLoop> loops = new ArrayList<>();

        for (AcceptedTask task : acceptedTasks.values()) {
            long payloadBytes = (long) Math.ceil(task.spec.networkPayloadMb * 1_048_576.0);
            application.addAppModule(
                    task.moduleName,
                    task.spec.ramRequirementMb,
                    task.moduleMips,
                    task.spec.storageRequirementMb);
            application.addAppEdge(
                    task.inputTupleType,
                    task.moduleName,
                    task.spec.estimatedWorkLength,
                    payloadBytes,
                    task.inputTupleType,
                    Tuple.UP,
                    AppEdge.SENSOR);
            application.addAppEdge(
                    task.moduleName,
                    task.actuatorType,
                    1,
                    1,
                    task.outputTupleType,
                    Tuple.UP,
                    AppEdge.ACTUATOR);
            application.addTupleMapping(
                    task.moduleName,
                    task.inputTupleType,
                    task.outputTupleType,
                    new FractionalSelectivity(1.0));
            loops.add(new AppLoop(List.of(task.inputTupleType, task.moduleName, task.actuatorType)));
        }
        application.setLoops(loops);
        return application;
    }

    private void verifyModulePlacements(ModulePlacementMapping modulePlacement) {
        Map<String, List<Integer>> actual = modulePlacement.getModuleToDeviceMap();
        for (AcceptedTask task : acceptedTasks.values()) {
            FogDevice expectedDevice = fogDevicesById.get(task.placement.deviceId);
            List<Integer> actualDevices = actual.get(task.moduleName);
            if (actualDevices == null || !actualDevices.contains(expectedDevice.getId())) {
                throw new IllegalStateException(
                        "iFogSim2 did not instantiate task " + task.spec.id
                                + " on the supplied device " + task.placement.deviceId + ".");
            }
        }
    }

    private Map<String, Integer> topologyDepths() {
        Map<String, List<String>> children = new HashMap<>();
        Map<String, String> parent = new HashMap<>();
        for (Experiment.LinkSpec link : experiment.links) {
            children.computeIfAbsent(link.sourceId, ignored -> new ArrayList<>()).add(link.destinationId);
            parent.put(link.destinationId, link.sourceId);
        }
        String rootId = experiment.devices.stream()
                .filter(device -> !parent.containsKey(device.id))
                .findFirst()
                .orElseThrow(() -> new IllegalArgumentException("Topology has no root device."))
                .id;
        Map<String, Integer> depths = new HashMap<>();
        depths.put(rootId, 0);
        List<String> pending = new ArrayList<>();
        pending.add(rootId);
        for (int index = 0; index < pending.size(); index++) {
            String current = pending.get(index);
            for (String child : children.getOrDefault(current, List.of())) {
                depths.put(child, depths.get(current) + 1);
                pending.add(child);
            }
        }
        return depths;
    }

    private Map<String, Object> result(boolean simulationRan, Double simulationClockEnd) {
        List<Map<String, Object>> placementResults = new ArrayList<>();
        List<Map<String, Object>> taskResults = new ArrayList<>();
        double minStart = Double.POSITIVE_INFINITY;
        double maxCompletion = Double.NEGATIVE_INFINITY;
        List<Double> loopDelaysMs = new ArrayList<>();
        List<Double> taskExecutionMs = new ArrayList<>();

        for (Experiment.TaskSpec task : experiment.tasks) {
            Experiment.PlacementSpec placement = experiment.placements.get(task.id);
            String rejection = rejectedTasks.get(task.id);
            boolean accepted = rejection == null;
            Map<String, Object> placementResult = JsonSupport.object(
                    "task_id", task.id,
                    "selected_device_id", placement.deviceId,
                    "actual_device_id", accepted ? placement.deviceId : null,
                    "scheduling_algorithm", placement.algorithm,
                    "placement_source", "FOGFLOW_PROVIDED_PLAN",
                    "placement_verified", accepted);
            placementResults.add(placementResult);

            CompletionActuator.TaskCompletion completion = completions.get(task.id);
            String status = rejection != null
                    ? "REJECTED"
                    : completion != null ? "COMPLETED" : "TIMED_OUT";
            if (completion != null) {
                minStart = Math.min(minStart, completion.startedAtSeconds);
                maxCompletion = Math.max(maxCompletion, completion.completedAtSeconds);
                loopDelaysMs.add(completion.loopDelaySeconds * 1_000.0);
                AcceptedTask acceptedTask = acceptedTasks.get(task.id);
                Double cpuSeconds = TimeKeeper.getInstance()
                        .getTupleTypeToAverageCpuTime()
                        .get(acceptedTask.inputTupleType);
                if (cpuSeconds != null && Double.isFinite(cpuSeconds)) {
                    taskExecutionMs.add(cpuSeconds * 1_000.0);
                }
            }
            taskResults.add(JsonSupport.object(
                    "task_id", task.id,
                    "operation", task.operation,
                    "status", status,
                    "accepted", accepted,
                    "selected_device_id", placement.deviceId,
                    "assigned_device_id", completion == null ? null : placement.deviceId,
                    "scheduling_algorithm", placement.algorithm,
                    "input_observation", "openaq".equals(task.inputType)
                            ? JsonSupport.object(
                                    "observation_id", task.observationId,
                                    "source", task.observationSource,
                                    "value", task.inputValue,
                                    "unit", task.inputUnit,
                                    "timestamp", task.inputTimestamp)
                            : null,
                    "synthetic_workload", task.syntheticWorkload,
                    "simulated_loop_delay_ms", completion == null ? null : completion.loopDelaySeconds * 1_000.0,
                    "simulated_cpu_execution_ms", completion == null
                            ? null
                            : finiteCpuExecutionMs(task),
                    "reason", rejection != null ? rejection
                            : completion == null ? "No completed iFogSim2 application loop before the simulation timeout."
                                    : null));

            if (completion != null) {
                events.add(event("TASK_SUBMITTED", completion.startedAtSeconds, task.id, null));
                events.add(event("TASK_COMPLETED", completion.completedAtSeconds, task.id, null));
            } else if (accepted) {
                events.add(event("TASK_TIMED_OUT", simulationClockEnd == null ? 0 : simulationClockEnd, task.id, null));
            }
        }

        List<Map<String, Object>> nodeMetrics = new ArrayList<>();
        double energyJoules = 0;
        double executionCost = 0;
        boolean energyComplete = simulationRan
                && simulationClockEnd != null
                && Double.isFinite(simulationClockEnd);
        String energyIncompleteReason = null;
        for (Experiment.DeviceSpec spec : experiment.devices) {
            FogFlowFogDevice device = fogDevicesById.get(spec.id);
            FogFlowFogDevice.EnergyFinalization finalization = device == null
                    ? null
                    : device.getEnergyFinalization();
            boolean deviceEnergyComplete = finalization != null
                    && "COMPLETE".equals(finalization.status)
                    && simulationClockEnd != null
                    && Math.abs(finalization.endSeconds - simulationClockEnd) <= 1e-9;
            if (!deviceEnergyComplete) {
                energyComplete = false;
                if (energyIncompleteReason == null) {
                    energyIncompleteReason = finalization == null
                            ? "At least one device has no final energy accounting record."
                            : finalization.reason != null
                                    ? finalization.reason
                                    : "A device energy window does not reach the simulation end.";
                }
            }
            if (device == null || !simulationRan || finalization == null) {
                nodeMetrics.add(JsonSupport.object(
                        "device_id", spec.id,
                        "device_name", spec.name,
                        "simulated_energy_joules", null,
                        "simulated_execution_cost", null,
                        "energy_accounting_status", "UNAVAILABLE",
                        "energy_measurement_start_seconds", null,
                        "energy_measurement_end_seconds", simulationClockEnd,
                        "energy_last_update_seconds", null,
                        "energy_final_interval_seconds", null,
                        "energy_final_interval_utilization", null,
                        "energy_final_interval_power_watts", null,
                        "energy_accumulated_before_final_interval_joules", null,
                        "energy_final_interval_joules", null,
                        "energy_utilization_basis", null,
                        "energy_reason", "The simulator did not produce a final energy record."));
                continue;
            }
            double cost = device.getTotalCost();
            executionCost += cost;
            nodeMetrics.add(JsonSupport.object(
                    "device_id", spec.id,
                    "device_name", spec.name,
                    "simulated_energy_joules", deviceEnergyComplete ? finalization.totalEnergyJoules : null,
                    "simulated_execution_cost", cost,
                    "energy_accounting_status", deviceEnergyComplete ? "COMPLETE" : "INCOMPLETE",
                    "energy_measurement_start_seconds", 0.0,
                    "energy_measurement_end_seconds", finalization.endSeconds,
                    "energy_last_update_seconds", finalization.lastUpdateSeconds,
                    "energy_final_interval_seconds", finalization.finalIntervalSeconds,
                    "energy_final_interval_utilization", finalization.utilization,
                    "energy_final_interval_power_watts", finalization.powerWatts,
                    "energy_accumulated_before_final_interval_joules", finalization.accumulatedEnergyJoules,
                    "energy_final_interval_joules", finalization.finalIntervalJoules,
                    "energy_utilization_basis", finalization.utilizationBasis,
                    "energy_reason", deviceEnergyComplete ? null : finalization.reason));
            if (deviceEnergyComplete) {
                energyJoules += finalization.totalEnergyJoules;
            }
        }
        if (energyComplete && (!Double.isFinite(energyJoules) || energyJoules < 0)) {
            energyComplete = false;
            energyIncompleteReason = "The aggregate device energy is not finite and non-negative.";
        }

        Double makespanMs = Double.isFinite(minStart) && Double.isFinite(maxCompletion)
                ? (maxCompletion - minStart) * 1_000.0
                : null;
        Double averageLoopDelayMs = mean(loopDelaysMs);
        Double averageTaskExecutionMs = mean(taskExecutionMs);
        Double minimumTaskExecutionMs = minimum(taskExecutionMs);
        Double maximumTaskExecutionMs = maximum(taskExecutionMs);
        Double simulatedClockDurationSeconds = simulationRan
                && simulationClockEnd != null
                && Double.isFinite(simulationClockEnd)
                && simulationClockEnd >= 0
                        ? simulationClockEnd
                        : null;
        Double totalEnergy = energyComplete ? energyJoules : null;
        Double totalCost = simulationRan ? executionCost : null;
        Double networkUsage = simulationRan ? NetworkUsageMonitor.getNetworkUsage() : null;

        Map<String, Object> metrics = JsonSupport.object(
                "average_loop_delay_ms", averageLoopDelayMs,
                "average_task_cpu_execution_ms", averageTaskExecutionMs,
                "minimum_task_cpu_execution_ms", minimumTaskExecutionMs,
                "maximum_task_cpu_execution_ms", maximumTaskExecutionMs,
                "simulated_clock_duration_seconds", simulatedClockDurationSeconds,
                "simulated_makespan_ms", makespanMs,
                "simulated_energy_joules", totalEnergy,
                "simulated_execution_cost", totalCost,
                "network_usage_byte_seconds", networkUsage);
        Map<String, Object> availability = JsonSupport.object(
                "average_loop_delay_ms", metricAvailability(averageLoopDelayMs, "ms", "iFogSim2 application loop completion events."),
                "average_task_cpu_execution_ms", metricAvailability(averageTaskExecutionMs, "ms", "iFogSim2 TimeKeeper tuple CPU execution values."),
                "minimum_task_cpu_execution_ms", metricAvailability(minimumTaskExecutionMs, "ms", "Minimum completed-task CPU execution value from iFogSim2 TimeKeeper."),
                "maximum_task_cpu_execution_ms", metricAvailability(maximumTaskExecutionMs, "ms", "Maximum completed-task CPU execution value from iFogSim2 TimeKeeper."),
                "simulated_clock_duration_seconds", metricAvailability(simulatedClockDurationSeconds, "s", "CloudSim clock elapsed from simulation start to termination; not host process time."),
                "simulated_makespan_ms", metricAvailability(makespanMs, "ms", "First emitted task tuple to final completed task loop."),
                "simulated_energy_joules", energyAvailability(
                        totalEnergy,
                        simulationRan,
                        energyComplete,
                        simulationClockEnd,
                        energyIncompleteReason),
                "simulated_execution_cost", metricAvailability(totalCost, "configured_cost_units", "Sum of iFogSim2 FogDevice cost under processing_rate."),
                "network_usage_byte_seconds", metricAvailability(networkUsage, "byte_seconds", "Raw iFogSim2 NetworkUsageMonitor accumulator; not transferred MB."));

        Map<String, Object> response = JsonSupport.object(
                "schema_version", Experiment.SCHEMA_VERSION,
                "experiment_id", experiment.experimentId,
                "engine", "ifogsim2",
                "workload_mode", experiment.workloadMode,
                "status", simulationRan ? "completed" : "rejected",
                "simulation", JsonSupport.object(
                        "executed", simulationRan,
                        "clock_start_seconds", simulationRan ? 0.0 : null,
                        "clock_end_seconds", simulationClockEnd,
                        "timeout_seconds", experiment.simulationTimeoutSeconds,
                        "application_makespan_ms", makespanMs),
                "placements", placementResults,
                "tasks", taskResults,
                "metrics", metrics,
                "metric_availability", availability,
                "node_metrics", nodeMetrics,
                "events", events,
                "errors", List.of(),
                "provenance", JsonSupport.object(
                        "execution_type", "SIMULATED",
                        "source", "iFogSim2",
                        "input_provenance", "synthetic".equals(experiment.workloadMode)
                                ? "SYNTHETIC_WORKLOAD_DESCRIPTOR"
                                : "VALUES_SUPPLIED_IN_REQUEST",
                        "placement_source", "FOGFLOW_PROVIDED_PLAN",
                        "scheduling_policy_executed_in_java", false,
                        "energy_accounting",
                        "Per-device iFogSim2 energy is integrated with the configured power model and held utilization; the final interval ends at the actual CloudSim shutdown time.",
                        "cpu_conversion", "per-task CPU cores multiplied by device mips_per_core; rounded up to whole MIPS",
                        "latency_conversion", "input milliseconds converted to CloudSim seconds",
                        "bandwidth_conversion", "input Mbps converted to bytes per CloudSim second"));
        response.put("metric_availability", availability);
        response.put("metrics", metrics);
        return response;
    }

    private Double finiteCpuExecutionMs(Experiment.TaskSpec task) {
        AcceptedTask accepted = acceptedTasks.get(task.id);
        if (accepted == null) {
            return null;
        }
        Double cpuSeconds = TimeKeeper.getInstance().getTupleTypeToAverageCpuTime().get(accepted.inputTupleType);
        return cpuSeconds == null ? null : cpuSeconds * 1_000.0;
    }

    private static Map<String, Object> metricAvailability(Double value, String unit, String reason) {
        boolean available = value != null && Double.isFinite(value);
        return JsonSupport.object(
                "available", available,
                "status", available ? "AVAILABLE" : "UNAVAILABLE",
                "unit", unit,
                "source", available ? "IFOGSIM2_SIMULATION" : null,
                "reason", available ? null : reason);
    }

    private static Map<String, Object> energyAvailability(
            Double value,
            boolean simulationRan,
            boolean complete,
            Double simulationClockEnd,
            String incompleteReason) {
        String status = complete
                ? "COMPLETE"
                : simulationRan ? "INCOMPLETE" : "UNAVAILABLE";
        String reason = complete
                ? null
                : simulationRan
                        ? incompleteReason == null
                                ? "The final energy interval could not be verified."
                                : incompleteReason
                        : "No iFogSim2 simulation was executed.";
        return JsonSupport.object(
                "available", complete && value != null && Double.isFinite(value),
                "status", status,
                "unit", "J",
                "source", simulationRan ? "IFOGSIM2_SIMULATION" : null,
                "measurement_window", simulationRan
                        ? JsonSupport.object(
                                "start_seconds", 0.0,
                                "end_seconds", simulationClockEnd)
                        : null,
                "calculation",
                "Sum of per-device accumulated energy plus (actual simulation end - last update time) multiplied by the configured power model at the last iFogSim2 utilization sample.",
                "reason", reason);
    }

    private static Double mean(List<Double> values) {
        if (values.isEmpty()) {
            return null;
        }
        double sum = 0;
        for (double value : values) {
            sum += value;
        }
        return sum / values.size();
    }

    private static Double minimum(List<Double> values) {
        Double result = null;
        for (double value : values) {
            result = result == null ? value : Math.min(result, value);
        }
        return result;
    }

    private static Double maximum(List<Double> values) {
        Double result = null;
        for (double value : values) {
            result = result == null ? value : Math.max(result, value);
        }
        return result;
    }

    private static double mbpsToBytesPerSecond(double mbps) {
        return mbps * 1_000_000.0 / 8.0;
    }

    private static double millisToSeconds(double milliseconds) {
        return milliseconds / 1_000.0;
    }

    private Map<String, Object> event(String type, double timeSeconds, String taskId, String reason) {
        return JsonSupport.object(
                "event", type,
                "simulation_time_seconds", timeSeconds,
                "task_id", taskId,
                "reason", reason);
    }

    private static final class ResourceUsage {
        long mips;
        long ramMb;
        long storageMb;
    }

    private static final class AcceptedTask {
        final Experiment.TaskSpec spec;
        final Experiment.PlacementSpec placement;
        final String sensorName;
        final String inputTupleType;
        final String moduleName;
        final String outputTupleType;
        final String actuatorName;
        final String actuatorType;
        final int moduleMips;

        AcceptedTask(
                Experiment.TaskSpec spec,
                Experiment.PlacementSpec placement,
                String sensorName,
                String inputTupleType,
                String moduleName,
                String outputTupleType,
                String actuatorName,
                int moduleMips) {
            this.spec = spec;
            this.placement = placement;
            this.sensorName = sensorName;
            this.inputTupleType = inputTupleType;
            this.moduleName = moduleName;
            this.outputTupleType = outputTupleType;
            this.actuatorName = actuatorName;
            this.actuatorType = "actuator_type_" + outputTupleType;
            this.moduleMips = moduleMips;
        }
    }
}
