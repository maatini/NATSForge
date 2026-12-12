package de.natsforge.examples.webapp.task;

public class TaskNotFoundException extends RuntimeException {

    public TaskNotFoundException(Long id) {
        super("Aufgabe mit der ID " + id + " wurde nicht gefunden.");
    }
}
