package de.natsforge.examples.webapp.task;

import java.util.Locale;

public enum TaskStatus {
    OFFEN("offen"),
    ERLEDIGT("erledigt");

    private final String jsonValue;

    TaskStatus(String jsonValue) {
        this.jsonValue = jsonValue;
    }

    public String getJsonValue() {
        return jsonValue;
    }

    public static TaskStatus fromJsonValue(String value) {
        if (value == null) {
            throw new IllegalArgumentException("status ist erforderlich");
        }
        String normalized = value.trim().toLowerCase(Locale.ROOT);
        for (TaskStatus status : values()) {
            if (status.jsonValue.equals(normalized)) {
                return status;
            }
        }
        throw new IllegalArgumentException("Unbekannter Status: " + value);
    }
}
