package de.natsforge.examples.webapp.task;

import java.util.List;

import org.springframework.data.jpa.repository.JpaRepository;

public interface TaskRepository extends JpaRepository<Task, Long> {

    List<Task> findByStatusOrderByCreatedAtAsc(TaskStatus status);

    List<Task> findByTitleContainingIgnoreCaseOrderByCreatedAtAsc(String titlePart);

    List<Task> findByStatusAndTitleContainingIgnoreCaseOrderByCreatedAtAsc(TaskStatus status, String titlePart);
}
