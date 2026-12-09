package com.fogflow.ifogsim.adapter;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.json.simple.JSONValue;

final class JsonSupport {
    private JsonSupport() {}

    static String stringify(Object value) {
        return JSONValue.toJSONString(finiteJsonValue(value));
    }

    static Map<String, Object> object(Object... keyValues) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (int index = 0; index < keyValues.length; index += 2) {
            result.put((String) keyValues[index], keyValues[index + 1]);
        }
        return result;
    }

    static Object finiteMetric(Double value) {
        return value != null && Double.isFinite(value) ? value : null;
    }

    private static Object finiteJsonValue(Object value) {
        if (value instanceof Double number) {
            return Double.isFinite(number) ? number : null;
        }
        if (value instanceof Float number) {
            return Float.isFinite(number) ? number : null;
        }
        if (value instanceof Map<?, ?> source) {
            Map<String, Object> result = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : source.entrySet()) {
                result.put(String.valueOf(entry.getKey()), finiteJsonValue(entry.getValue()));
            }
            return result;
        }
        if (value instanceof Iterable<?> source) {
            List<Object> result = new ArrayList<>();
            for (Object item : source) {
                result.add(finiteJsonValue(item));
            }
            return result;
        }
        return value;
    }
}
