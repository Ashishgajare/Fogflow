package com.fogflow.ifogsim.adapter;

import java.util.List;

public final class MetricSerializerTest {
    private MetricSerializerTest() {}

    public static void main(String[] args) {
        String actual = JsonSupport.stringify(JsonSupport.object(
                "finite", 1.25,
                "nested", List.of(Double.NaN, Double.POSITIVE_INFINITY, 2.0)));
        String expected = "{\"finite\":1.25,\"nested\":[null,null,2.0]}";
        if (!expected.equals(actual)) {
            throw new AssertionError("Expected " + expected + " but got " + actual);
        }
        System.out.println("Metric serializer tests passed.");
    }
}
