package de.natsforge.examples.webapp.task;

import java.time.Instant;
import java.util.Comparator;
import java.util.List;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import de.natsforge.examples.webapp.task.dto.TaskCreateRequest;
import de.natsforge.examples.webapp.task.dto.TaskResponse;
import de.natsforge.examples.webapp.task.dto.TaskUpdateRequest;

@Service
@Transactional(readOnly = true)
public class TaskService {

    private final TaskRepository taskRepository;

    public TaskService(TaskRepository taskRepository) {
        this.taskRepository = taskRepository;
    }

    public List<TaskResponse> list(String statusFilter, String q) {
        TaskStatus status = null;
        if (statusFilter != null && !statusFilter.isBlank()) {
            // Throws IllegalArgumentException for unknown values -> mapped to 400.
            status = TaskStatus.fromJsonValue(statusFilter);
        }
        boolean hasQuery = q != null && !q.isBlank();
        List<Task> tasks;
        if (status != null && hasQuery) {
            tasks = taskRepository.findByStatusAndTitleContainingIgnoreCaseOrderByCreatedAtAsc(status, q.trim());
        } else if (status != null) {
            tasks = taskRepository.findByStatusOrderByCreatedAtAsc(status);
        } else if (hasQuery) {
            tasks = taskRepository.findByTitleContainingIgnoreCaseOrderByCreatedAtAsc(q.trim());
        } else {
            tasks = taskRepository.findAll();
            tasks.sort(Comparator
                    .comparing(Task::getCreatedAt, Comparator.nullsLast(Comparator.naturalOrder()))
                    .thenComparing(Task::getId, Comparator.nullsLast(Comparator.naturalOrder())));
        }
        return tasks.stream().map(TaskService::toResponse).toList();
    }

    public TaskResponse getById(Long id) {
        return toResponse(findTask(id));
    }

    @Transactional
    public TaskResponse create(TaskCreateRequest request) {
        Task task = new Task();
        task.setTitle(request.title());
        task.setDescription(request.description());
        task.setDueDate(request.dueDate());
        task.setStatus(TaskStatus.OFFEN);
        Instant now = Instant.now();
        task.setCreatedAt(now);
        task.setUpdatedAt(now);
        return toResponse(taskRepository.save(task));
    }

    @Transactional
    public TaskResponse update(Long id, TaskUpdateRequest request) {
        Task task = findTask(id);
        task.setTitle(request.title());
        task.setDescription(request.description());
        task.setDueDate(request.dueDate());
        task.setUpdatedAt(Instant.now());
        return toResponse(taskRepository.save(task));
    }

    @Transactional
    public TaskResponse changeStatus(Long id, String statusValue) {
        Task task = findTask(id);
        task.setStatus(TaskStatus.fromJsonValue(statusValue));
        task.setUpdatedAt(Instant.now());
        return toResponse(taskRepository.save(task));
    }

    @Transactional
    public void delete(Long id) {
        Task task = findTask(id);
        taskRepository.delete(task);
    }

    private Task findTask(Long id) {
        return taskRepository.findById(id).orElseThrow(() -> new TaskNotFoundException(id));
    }

    static TaskResponse toResponse(Task task) {
        return new TaskResponse(
                task.getId(),
                task.getTitle(),
                task.getDescription(),
                task.getStatus() == null ? null : task.getStatus().getJsonValue(),
                task.getDueDate(),
                task.getCreatedAt(),
                task.getUpdatedAt());
    }
}
