import { Component, ElementRef, inject, OnInit, signal, viewChild } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { filter } from 'rxjs';

import { formatDateDe, formatDateTimeDe, statusLabel, Task, TaskStatus } from '../../core/task.model';
import { TaskService } from '../../core/task.service';
import {
  ConfirmDeleteDialogComponent,
  ConfirmDialogData,
} from '../../shared/confirm-delete-dialog/confirm-delete-dialog.component';

@Component({
  selector: 'app-task-detail',
  imports: [
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    MatIconModule,
    MatProgressSpinnerModule,
    RouterLink,
  ],
  templateUrl: './task-detail.component.html',
  styleUrl: './task-detail.component.scss',
})
export class TaskDetailComponent implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly taskService = inject(TaskService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  protected readonly task = signal<Task | null>(null);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly formatDateDe = formatDateDe;
  protected readonly formatDateTimeDe = formatDateTimeDe;
  protected readonly statusLabel = statusLabel;

  private readonly deleteButton = viewChild<ElementRef<HTMLButtonElement>>('deleteButton');

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    const id = Number(this.route.snapshot.paramMap.get('id'));
    this.loading.set(true);
    this.error.set(null);
    this.taskService.getTask(id).subscribe({
      next: (task) => {
        this.task.set(task);
        this.loading.set(false);
      },
      error: () => {
        this.error.set('Die Aufgabe konnte nicht geladen werden. Bitte erneut versuchen.');
        this.loading.set(false);
      },
    });
  }

  toggleStatus(): void {
    const task = this.task();
    if (!task || this.busy()) {
      return;
    }
    const next: TaskStatus = task.status === 'erledigt' ? 'offen' : 'erledigt';
    this.busy.set(true);
    this.taskService.updateStatus(task.id, next).subscribe({
      next: (updated) => {
        this.task.set(updated);
        this.busy.set(false);
        this.snackBar.open(
          next === 'erledigt' ? 'Aufgabe wurde als erledigt markiert.' : 'Aufgabe wurde wieder geöffnet.',
          'Schließen',
          { duration: 3000 },
        );
      },
      error: () => {
        this.busy.set(false);
        this.snackBar.open('Der Status konnte nicht geändert werden. Bitte erneut versuchen.', 'Schließen', {
          duration: 5000,
        });
      },
    });
  }

  deleteTask(): void {
    const task = this.task();
    if (!task || this.busy()) {
      return;
    }
    const data: ConfirmDialogData = {
      title: 'Aufgabe löschen',
      message: `Möchten Sie die Aufgabe „${task.title}“ wirklich löschen? Diese Aktion kann nicht rückgängig gemacht werden.`,
      confirmLabel: 'Löschen',
      destructive: true,
    };
    const dialogRef = this.dialog.open<ConfirmDeleteDialogComponent, ConfirmDialogData, boolean>(
      ConfirmDeleteDialogComponent,
      { data, restoreFocus: true },
    );
    dialogRef
      .afterClosed()
      .pipe(filter((confirmed) => confirmed === true))
      .subscribe(() => {
        this.busy.set(true);
        this.taskService.deleteTask(task.id).subscribe({
          next: () => {
            this.busy.set(false);
            this.snackBar.open('Die Aufgabe wurde gelöscht.', 'Schließen', { duration: 3000 });
            void this.router.navigate(['/']);
          },
          error: () => {
            this.busy.set(false);
            this.snackBar.open('Die Aufgabe konnte nicht gelöscht werden. Bitte erneut versuchen.', 'Schließen', {
              duration: 5000,
            });
            this.deleteButton()?.nativeElement.focus();
          },
        });
      });
  }
}
