package com.fogflow.ifogsim.adapter;

import java.util.Map;
import java.util.function.Consumer;

import org.cloudbus.cloudsim.core.CloudSim;
import org.cloudbus.cloudsim.core.SimEvent;
import org.fog.entities.Actuator;
import org.fog.entities.Tuple;
import org.fog.utils.FogEvents;
import org.fog.utils.TimeKeeper;

final class CompletionActuator extends Actuator {
    private final String taskId;
    private final Consumer<TaskCompletion> completionConsumer;

    CompletionActuator(
            String name,
            int userId,
            String appId,
            String actuatorType,
            int gatewayDeviceId,
            String taskId,
            Consumer<TaskCompletion> completionConsumer) {
        super(name, userId, appId, actuatorType);
        this.taskId = taskId;
        this.completionConsumer = completionConsumer;
        setGatewayDeviceId(gatewayDeviceId);
        setLatency(0);
    }

    @Override
    public void processEvent(SimEvent event) {
        if (event.getTag() != FogEvents.TUPLE_ARRIVAL) {
            super.processEvent(event);
            return;
        }

        Tuple tuple = (Tuple) event.getData();
        Map<Integer, Double> emitTimes = TimeKeeper.getInstance().getEmitTimes();
        Double startedAt = emitTimes.get(tuple.getActualTupleId());
        super.processEvent(event);
        if (startedAt != null) {
            completionConsumer.accept(new TaskCompletion(
                    taskId, startedAt, CloudSim.clock(), CloudSim.clock() - startedAt));
        }
    }

    static final class TaskCompletion {
        final String taskId;
        final double startedAtSeconds;
        final double completedAtSeconds;
        final double loopDelaySeconds;

        TaskCompletion(String taskId, double startedAtSeconds, double completedAtSeconds, double loopDelaySeconds) {
            this.taskId = taskId;
            this.startedAtSeconds = startedAtSeconds;
            this.completedAtSeconds = completedAtSeconds;
            this.loopDelaySeconds = loopDelaySeconds;
        }
    }
}
