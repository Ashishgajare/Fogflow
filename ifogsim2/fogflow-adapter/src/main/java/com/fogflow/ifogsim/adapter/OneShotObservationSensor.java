package com.fogflow.ifogsim.adapter;

import org.cloudbus.cloudsim.core.CloudSim;
import org.cloudbus.cloudsim.core.SimEvent;
import org.fog.application.AppEdge;
import org.fog.entities.Sensor;
import org.fog.utils.FogEvents;
import org.fog.utils.FogUtils;
import org.fog.utils.TimeKeeper;
import org.fog.utils.distribution.DeterministicDistribution;

final class OneShotObservationSensor extends Sensor {
    private final Experiment.TaskSpec task;

    OneShotObservationSensor(
            String name,
            String tupleType,
            int userId,
            String appId,
            int gatewayDeviceId,
            Experiment.TaskSpec task) {
        super(name, tupleType, userId, appId, new DeterministicDistribution(1));
        this.task = task;
        setSensorName(tupleType);
        setGatewayDeviceId(gatewayDeviceId);
        setLatency(0.0);
    }

    @Override
    public void startEntity() {
        send(getGatewayDeviceId(), CloudSim.getMinTimeBetweenEvents(), FogEvents.SENSOR_JOINED, getGeoLocation());
        send(getId(), CloudSim.getMinTimeBetweenEvents() * 2, FogEvents.EMIT_TUPLE);
    }

    @Override
    public void processEvent(SimEvent event) {
        if (event.getTag() == FogEvents.EMIT_TUPLE) {
            transmit();
        } else if (event.getTag() != FogEvents.TUPLE_ACK) {
            super.processEvent(event);
        }
    }

    @Override
    public void transmit() {
        AppEdge edge = getApp().getEdges().stream()
                .filter(candidate -> candidate.getSource().equals(getTupleType()))
                .findFirst()
                .orElseThrow(() -> new IllegalStateException(
                        "No application edge exists for sensor tuple " + getTupleType()));
        long workLength = (long) Math.ceil(edge.getTupleCpuLength());
        long payloadBytes = (long) Math.ceil(edge.getTupleNwLength());
        ObservationTuple tuple = new ObservationTuple(
                getAppId(),
                FogUtils.generateTupleId(),
                workLength,
                payloadBytes,
                task.observationId,
                task.observationSource,
                task.inputValue,
                task.inputUnit,
                task.inputTimestamp);
        tuple.setUserId(getUserId());
        tuple.setTupleType(getTupleType());
        tuple.setDestModuleName(edge.getDestination());
        tuple.setSrcModuleName(getSensorName());
        tuple.setDestinationDeviceId(getGatewayDeviceId());
        tuple.setActualTupleId(updateTimings(getSensorName(), tuple.getDestModuleName()));
        send(getGatewayDeviceId(), getLatency(), FogEvents.TUPLE_ARRIVAL, tuple);
    }
}
