package com.fogflow.ifogsim.adapter;

import org.cloudbus.cloudsim.UtilizationModelFull;
import org.fog.entities.Tuple;

final class ObservationTuple extends Tuple {
    final String observationId;
    final String observationSource;
    final double observationValue;
    final String observationUnit;
    final String observationTimestamp;

    ObservationTuple(
            String appId,
            int tupleId,
            long workLength,
            long payloadBytes,
            String observationId,
            String observationSource,
            double observationValue,
            String observationUnit,
            String observationTimestamp) {
        super(
                appId,
                tupleId,
                Tuple.UP,
                workLength,
                1,
                payloadBytes,
                3,
                new UtilizationModelFull(),
                new UtilizationModelFull(),
                new UtilizationModelFull());
        this.observationId = observationId;
        this.observationSource = observationSource;
        this.observationValue = observationValue;
        this.observationUnit = observationUnit;
        this.observationTimestamp = observationTimestamp;
    }
}
