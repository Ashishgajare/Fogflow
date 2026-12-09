package com.fogflow.ifogsim.adapter;

import org.cloudbus.cloudsim.UtilizationModelFull;
import org.cloudbus.cloudsim.core.CloudSim;
import org.cloudbus.cloudsim.core.SimEntity;
import org.cloudbus.cloudsim.core.SimEvent;
import org.fog.application.AppEdge;
import org.fog.application.Application;
import org.fog.entities.Tuple;
import org.fog.utils.FogEvents;
import org.fog.utils.FogUtils;
import org.fog.utils.TimeKeeper;

final class OneShotSyntheticWorkloadSource extends SimEntity {
    private final String appId;
    private final String tupleType;
    private final int userId;
    private final int gatewayDeviceId;
    private final Application application;

    OneShotSyntheticWorkloadSource(
            String name,
            String appId,
            String tupleType,
            int userId,
            int gatewayDeviceId,
            Application application) {
        super(name);
        this.appId = appId;
        this.tupleType = tupleType;
        this.userId = userId;
        this.gatewayDeviceId = gatewayDeviceId;
        this.application = application;
    }

    @Override
    public void startEntity() {
        send(getId(), CloudSim.getMinTimeBetweenEvents() * 2, FogEvents.EMIT_TUPLE);
    }

    @Override
    public void processEvent(SimEvent event) {
        if (event.getTag() != FogEvents.EMIT_TUPLE) {
            return;
        }
        AppEdge edge = application.getEdges().stream()
                .filter(candidate -> candidate.getSource().equals(tupleType))
                .findFirst()
                .orElseThrow(() -> new IllegalStateException(
                        "No application edge exists for synthetic tuple " + tupleType));
        long workLength = (long) Math.ceil(edge.getTupleCpuLength());
        long payloadBytes = (long) Math.ceil(edge.getTupleNwLength());
        Tuple tuple = new Tuple(
                appId,
                FogUtils.generateTupleId(),
                Tuple.UP,
                workLength,
                1,
                payloadBytes,
                3,
                new UtilizationModelFull(),
                new UtilizationModelFull(),
                new UtilizationModelFull());
        tuple.setUserId(userId);
        tuple.setTupleType(tupleType);
        tuple.setDestModuleName(edge.getDestination());
        tuple.setSrcModuleName(tupleType);
        tuple.setDestinationDeviceId(gatewayDeviceId);
        int actualTupleId = FogUtils.generateTupleId();
        tuple.setActualTupleId(actualTupleId);
        TimeKeeper.getInstance().getEmitTimes().put(actualTupleId, CloudSim.clock());
        send(gatewayDeviceId, 0.0, FogEvents.TUPLE_ARRIVAL, tuple);
    }

    @Override
    public void shutdownEntity() {
    }
}
