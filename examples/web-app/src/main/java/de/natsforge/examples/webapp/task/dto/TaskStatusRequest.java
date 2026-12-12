package de.natsforge.examples.webapp.task.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;

public record TaskStatusRequest(
        @NotBlank(message = "Bitte einen Status angeben.")
        @Pattern(regexp = "offen|erledigt", message = "Der Status muss „offen“ oder „erledigt“ sein.")
        String status) {
}
