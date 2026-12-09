package com.fogflow.ifogsim.adapter;

import org.cloudbus.cloudsim.core.SimEvent;
import org.cloudbus.cloudsim.Storage;
import org.cloudbus.cloudsim.VmAllocationPolicy;
import org.fog.entities.FogDevice;
import org.fog.entities.FogDeviceCharacteristics;
import org.cloudbus.cloudsim.power.PowerHost;

import java.util.List;

final class FogFlowFogDevice extends FogDevice {
    private int resourceManagementSamples;
    private EnergyFinalization energyFinalization;

    FogFlowFogDevice(
            String name,
            FogDeviceCharacteristics characteristics,
            VmAllocationPolicy vmAllocationPolicy,
            List<Storage> storageList,
            double schedulingInterval,
            double uplinkBandwidth,
            double downlinkBandwidth,
            double uplinkLatency,
            double ratePerMips) throws Exception {
        super(
                name,
                characteristics,
                vmAllocationPolicy,
                storageList,
                schedulingInterval,
                uplinkBandwidth,
                downlinkBandwidth,
                uplinkLatency,
                ratePerMips);
    }

    @Override
    protected void manageResources(SimEvent event) {
        super.manageResources(event);
        resourceManagementSamples++;
    }

    EnergyFinalization finalizeEnergyAt(double simulationEndSeconds) {
        if (energyFinalization != null) {
            if (Double.compare(energyFinalization.endSeconds, simulationEndSeconds) != 0) {
                throw new IllegalStateException("Energy was already finalized at a different simulation time.");
            }
            return energyFinalization;
        }

        double lastUpdateSeconds = lastUtilizationUpdateTime;
        double accumulatedEnergyJoules = getEnergyConsumption();
        double utilization = lastUtilization;
        boolean hasUtilizationSample = resourceManagementSamples > 0
                || lastUpdateSeconds > 0
                || utilization != 0
                || accumulatedEnergyJoules != 0;
        boolean knownIdle = getHost().getVmList().isEmpty() && utilization == 0;

        if (!Double.isFinite(simulationEndSeconds) || simulationEndSeconds < 0
                || !Double.isFinite(lastUpdateSeconds) || lastUpdateSeconds < 0
                || simulationEndSeconds < lastUpdateSeconds
                || !Double.isFinite(accumulatedEnergyJoules) || accumulatedEnergyJoules < 0
                || !Double.isFinite(utilization) || utilization < 0 || utilization > 1) {
            energyFinalization = EnergyFinalization.incomplete(
                    lastUpdateSeconds,
                    simulationEndSeconds,
                    accumulatedEnergyJoules,
                    utilization,
                    "Invalid simulation time, accumulated energy, or utilization state.");
            return energyFinalization;
        }

        if (!hasUtilizationSample && !knownIdle) {
            energyFinalization = EnergyFinalization.incomplete(
                    lastUpdateSeconds,
                    simulationEndSeconds,
                    accumulatedEnergyJoules,
                    utilization,
                    "No utilization sample is available for a device with allocated modules.");
            return energyFinalization;
        }

        PowerHost host = getHost();
        double powerWatts = host.getPowerModel().getPower(utilization);
        double finalIntervalSeconds = simulationEndSeconds - lastUpdateSeconds;
        double finalIntervalJoules = finalIntervalSeconds * powerWatts;
        double totalEnergyJoules = accumulatedEnergyJoules + finalIntervalJoules;
        if (!Double.isFinite(powerWatts) || powerWatts < 0
                || !Double.isFinite(finalIntervalJoules) || finalIntervalJoules < 0
                || !Double.isFinite(totalEnergyJoules) || totalEnergyJoules < accumulatedEnergyJoules) {
            energyFinalization = EnergyFinalization.incomplete(
                    lastUpdateSeconds,
                    simulationEndSeconds,
                    accumulatedEnergyJoules,
                    utilization,
                    "The final power-model interval did not produce finite non-negative energy.");
            return energyFinalization;
        }

        setEnergyConsumption(totalEnergyJoules);
        lastUtilizationUpdateTime = simulationEndSeconds;
        energyFinalization = EnergyFinalization.complete(
                lastUpdateSeconds,
                simulationEndSeconds,
                accumulatedEnergyJoules,
                finalIntervalSeconds,
                utilization,
                powerWatts,
                finalIntervalJoules,
                totalEnergyJoules,
                hasUtilizationSample ? "LAST_IFOGSIM2_UTILIZATION_SAMPLE" : "INITIAL_IDLE_STATE");
        return energyFinalization;
    }

    EnergyFinalization getEnergyFinalization() {
        return energyFinalization;
    }

    static final class EnergyFinalization {
        final String status;
        final String reason;
        final double lastUpdateSeconds;
        final double endSeconds;
        final double accumulatedEnergyJoules;
        final Double finalIntervalSeconds;
        final Double utilization;
        final Double powerWatts;
        final Double finalIntervalJoules;
        final Double totalEnergyJoules;
        final String utilizationBasis;

        private EnergyFinalization(
                String status,
                String reason,
                double lastUpdateSeconds,
                double endSeconds,
                double accumulatedEnergyJoules,
                Double finalIntervalSeconds,
                Double utilization,
                Double powerWatts,
                Double finalIntervalJoules,
                Double totalEnergyJoules,
                String utilizationBasis) {
            this.status = status;
            this.reason = reason;
            this.lastUpdateSeconds = lastUpdateSeconds;
            this.endSeconds = endSeconds;
            this.accumulatedEnergyJoules = accumulatedEnergyJoules;
            this.finalIntervalSeconds = finalIntervalSeconds;
            this.utilization = utilization;
            this.powerWatts = powerWatts;
            this.finalIntervalJoules = finalIntervalJoules;
            this.totalEnergyJoules = totalEnergyJoules;
            this.utilizationBasis = utilizationBasis;
        }

        static EnergyFinalization complete(
                double lastUpdateSeconds,
                double endSeconds,
                double accumulatedEnergyJoules,
                double finalIntervalSeconds,
                double utilization,
                double powerWatts,
                double finalIntervalJoules,
                double totalEnergyJoules,
                String utilizationBasis) {
            return new EnergyFinalization(
                    "COMPLETE",
                    null,
                    lastUpdateSeconds,
                    endSeconds,
                    accumulatedEnergyJoules,
                    finalIntervalSeconds,
                    utilization,
                    powerWatts,
                    finalIntervalJoules,
                    totalEnergyJoules,
                    utilizationBasis);
        }

        static EnergyFinalization incomplete(
                double lastUpdateSeconds,
                double endSeconds,
                double accumulatedEnergyJoules,
                double utilization,
                String reason) {
            return new EnergyFinalization(
                    "INCOMPLETE",
                    reason,
                    lastUpdateSeconds,
                    endSeconds,
                    accumulatedEnergyJoules,
                    null,
                    utilization,
                    null,
                    null,
                    null,
                    null);
        }
    }
}
