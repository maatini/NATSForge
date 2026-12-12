import { Component, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar } from '@angular/material/snack-bar';
import { RouterLink } from '@angular/router';
import { debounceTime, distinctUntilChanged } from 'rxjs';

import { TaskService } from '../../core/task.service';
import { formatDateDe, statusLabel, Task, TaskStatus } from '../../core/task.model';

@Component({
  selector: 'app-task-list',
  imports: [
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    ReactiveFormsModule,
    RouterLink,
  ],
  templateUrl: './task-list.component.html',
  styleUrl: './task-list.component.scss',
})
export class TaskListComponent implements OnInit {
  private readonly taskService = inject(TaskService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly tasks = signal<Task[]>([]);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly togglingId = signal<number | null>(null);
  protected readonly formatDateDe = formatDateDe;
  protected readonly statusLabel = statusLabel;

  protected readonly searchControl = new FormControl('', { nonNullable: true });
  protected readonly statusControl = new FormControl<TaskStatus | ''>('', { nonNullable: true });

  get hasFilter(): boolean {
    return !!this.statusControl.value || this.searchControl.value.trim().length > 0;
  }

  ngOnInit(): void {
    this.load();
    this.searchControl.valueChanges
      .pipe(debounceTime(300), distinctUntilChanged(), takeUntilDestroyed(this.destroyRef))
      .subscribe(() => this.load());
    this.statusControl.valueChanges
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe(() => this.load());
  }

  load(): void {
    this.loading.set(true);
    this.error.set(null);
    this.taskService.getTasks(this.statusControl.value, this.searchControl.value).subscribe({
      next: (tasks) => {
        this.tasks.set(tasks);
        this.loading.set(false);
      },
      error: () => {
        this.tasks.set([]);
        this.error.set('Die Aufgaben konnten nicht geladen werden. Bitte erneut versuchen.');
        this.loading.set(false);
      },
    });
  }

  resetFilter(): void {
    this.searchControl.setValue('');
    this.statusControl.setValue('');
  }

  toggleStatus(task: Task): void {
    const next: TaskStatus = task.status === 'erledigt' ? 'offen' : 'erledigt';
    this.togglingId.set(task.id);
    this.taskService.updateStatus(task.id, next).subscribe({
      next: (updated) => {
        this.tasks.update((tasks) => tasks.map((t) => (t.id === updated.id ? updated : t)));
        this.togglingId.set(null);
        this.snackBar.open(
          next === 'erledigt' ? 'Aufgabe wurde als erledigt markiert.' : 'Aufgabe wurde wieder geöffnet.',
          'Schließen',
          { duration: 3000 },
        );
      },
      error: () => {
        this.togglingId.set(null);
        this.snackBar.open('Der Status konnte nicht geändert werden. Bitte erneut versuchen.', 'Schließen', {
          duration: 5000,
        });
      },
    });
  }
}
