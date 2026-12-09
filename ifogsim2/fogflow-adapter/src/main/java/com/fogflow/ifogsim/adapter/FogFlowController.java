package com.fogflow.ifogsim.adapter;

import java.util.List;

import org.cloudbus.cloudsim.core.CloudSim;
import org.cloudbus.cloudsim.core.SimEvent;
import org.fog.entities.Actuator;
import org.fog.entities.FogDevice;
import org.fog.entities.Sensor;
import org.fog.placement.Controller;
import org.fog.utils.FogEvents;

final class FogFlowController extends Controller {
    private final List<FogFlowFogDevice> energyTrackedDevices;

    FogFlowController(
            String name,
            List<FogDevice> devices,
            List<Sensor> sensors,
            List<Actuator> actuators,
            List<FogFlowFogDevice> energyTrackedDevices) {
        super(name, devices, sensors, actuators);
        this.energyTrackedDevices = energyTrackedDevices;
    }

    @Override
    public void processEvent(SimEvent event) {
        if (event.getTag() == FogEvents.STOP_SIMULATION) {
            return;
        }
        super.processEvent(event);
    }

    @Override
    public void shutdownEntity() {
        double simulationEndSeconds = CloudSim.clock();
        for (FogFlowFogDevice device : energyTrackedDevices) {
            device.finalizeEnergyAt(simulationEndSeconds);
        }
        super.shutdownEntity();
    }
}
