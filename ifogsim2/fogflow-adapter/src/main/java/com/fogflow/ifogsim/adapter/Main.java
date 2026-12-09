package com.fogflow.ifogsim.adapter;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import org.json.simple.parser.JSONParser;
import org.json.simple.parser.ParseException;

public final class Main {
    private static final int MAX_REQUEST_CHARS = 8 * 1024 * 1024;
    private static final java.io.PrintStream PROTOCOL_OUT = System.out;

    private Main() {}

    public static void main(String[] args) {
        System.setOut(System.err);
        Map<String, Object> response;
        int exitCode = 0;
        try {
            if (args.length != 0) {
                throw new IllegalArgumentException("This adapter accepts its request through stdin and takes no command-line arguments.");
            }
            String input = readRequest();
            Object parsed;
            try {
                parsed = new JSONParser().parse(new StringReader(input));
            } catch (ParseException exception) {
                throw new IllegalArgumentException("stdin does not contain valid JSON.", exception);
            }
            Experiment experiment = Experiment.parse(parsed);
            response = new FogFlowSimulation(experiment).run();
        } catch (IllegalArgumentException exception) {
            response = errorResponse("INVALID_REQUEST", exception.getMessage());
            exitCode = 2;
        } catch (Exception exception) {
            exception.printStackTrace(System.err);
            response = errorResponse("SIMULATION_FAILED", safeMessage(exception));
            exitCode = 1;
        }

        PROTOCOL_OUT.println(JsonSupport.stringify(response));
        PROTOCOL_OUT.flush();
        if (exitCode != 0) {
            System.exit(exitCode);
        }
    }

    private static String readRequest() throws Exception {
        StringBuilder input = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            char[] buffer = new char[8192];
            int count;
            while ((count = reader.read(buffer)) != -1) {
                input.append(buffer, 0, count);
                if (input.length() > MAX_REQUEST_CHARS) {
                    throw new IllegalArgumentException("Request exceeds the 8 MiB character limit.");
                }
            }
        }
        if (input.toString().isBlank()) {
            throw new IllegalArgumentException("stdin is empty; provide one JSON experiment object.");
        }
        return input.toString();
    }

    private static Map<String, Object> errorResponse(String code, String message) {
        return JsonSupport.object(
                "schema_version", Experiment.SCHEMA_VERSION,
                "engine", "ifogsim2",
                "status", "error",
                "simulation", JsonSupport.object("executed", false),
                "placements", List.of(),
                "tasks", List.of(),
                "metrics", Map.of(),
                "metric_availability", Map.of(),
                "events", List.of(),
                "errors", List.of(JsonSupport.object(
                        "code", code,
                        "message", message == null || message.isBlank() ? "Unspecified adapter error." : message)));
    }

    private static String safeMessage(Exception exception) {
        String message = exception.getMessage();
        return message == null || message.isBlank()
                ? exception.getClass().getSimpleName()
                : message;
    }
}
