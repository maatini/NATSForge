package de.natsforge.examples.webapp.task.dto;

import java.time.LocalDate;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

public record TaskCreateRequest(
        @NotBlank(message = "Bitte einen Titel angeben.")
        @Size(max = 200, message = "Der Titel darf höchstens 200 Zeichen lang sein.")
        String title,

        @Size(max = 2000, message = "Die Beschreibung darf höchstens 2.000 Zeichen lang sein.")
        String description,

        LocalDate dueDate) {
}
