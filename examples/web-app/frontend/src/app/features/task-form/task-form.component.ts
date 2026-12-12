import { Component, ElementRef, inject, OnInit, signal, viewChild } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatDatepickerModule, MatDatepickerInputEvent } from '@angular/material/datepicker';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar } from '@angular/material/snack-bar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { filter } from 'rxjs';

import { TaskInput } from '../../core/task.model';
import { TaskService } from '../../core/task.service';
import {
  ConfirmDeleteDialogComponent,
  ConfirmDialogData,
} from '../../shared/confirm-delete-dialog/confirm-delete-dialog.component';

@Component({
  selector: 'app-task-form',
  imports: [
    MatButtonModule,
    MatCardModule,
    MatDatepickerModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    ReactiveFormsModule,
    RouterLink,
  ],
  templateUrl: './task-form.component.html',
  styleUrl: './task-form.component.scss',
})
export class TaskFormComponent implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly formBuilder = inject(FormBuilder);
  private readonly taskService = inject(TaskService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);

  protected readonly loading = signal(false);
  protected readonly saving = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly formError = signal<string | null>(null);
  protected readonly editId = signal<number | null>(null);

  protected readonly form = this.formBuilder.nonNullable.group({
    title: ['', [Validators.required, Validators.maxLength(200)]],
    description: ['', [Validators.maxLength(2000)]],
    dueDate: this.formBuilder.control<Date | null>(null),
  });

  private readonly titleInput = viewChild<ElementRef<HTMLInputElement>>('titleInput');
  private readonly descriptionInput = viewChild<ElementRef<HTMLTextAreaElement>>('descriptionInput');

  get isEdit(): boolean {
    return this.editId() !== null;
  }

  ngOnInit(): void {
    const idParam = this.route.snapshot.paramMap.get('id');
    if (idParam) {
      const id = Number(idParam);
      this.editId.set(id);
      this.loading.set(true);
      this.form.disable();
      this.taskService.getTask(id).subscribe({
        next: (task) => {
          this.form.patchValue({
            title: task.title,
            description: task.description ?? '',
            dueDate: task.dueDate ? this.parseLocalDate(task.dueDate) : null,
          });
          this.form.enable();
          this.loading.set(false);
        },
        error: () => {
          this.loadError.set('Die Aufgabe konnte nicht geladen werden. Bitte erneut versuchen.');
          this.loading.set(false);
          this.snackBar.open('Die Aufgabe konnte nicht geladen werden. Bitte erneut versuchen.', 'Schließen', {
            duration: 5000,
          });
        },
      });
    }
  }

  reload(): void {
    this.loadError.set(null);
    void this.router.navigateByUrl(this.router.url);
  }

  onDateChange(event: MatDatepickerInputEvent<Date | null>): void {
    this.form.controls.dueDate.setValue(event.value);
  }

  submit(): void {
    this.formError.set(null);
    this.form.markAllAsTouched();
    if (this.form.invalid || this.saving()) {
      this.focusFirstInvalid();
      return;
    }
    const raw = this.form.getRawValue();
    const input: TaskInput = {
      title: raw.title.trim(),
      description: raw.description.trim() ? raw.description : null,
      dueDate: raw.dueDate ? this.toIsoDate(raw.dueDate) : null,
    };
    this.saving.set(true);
    this.form.disable();
    const request$ = this.isEdit
      ? this.taskService.updateTask(this.editId()!, input)
      : this.taskService.createTask(input);
    request$.subscribe({
      next: (task) => {
        this.saving.set(false);
        this.snackBar.open(
          this.isEdit ? 'Die Aufgabe wurde gespeichert.' : 'Die Aufgabe wurde angelegt.',
          'Schließen',
          { duration: 3000 },
        );
        void this.router.navigate(['/tasks', task.id]);
      },
      error: (error: unknown) => {
        this.saving.set(false);
        this.form.enable();
        this.applyServerErrors(error);
      },
    });
  }

  cancel(): void {
    if (!this.form.dirty) {
      void this.router.navigate(['/']);
      return;
    }
    const data: ConfirmDialogData = {
      title: 'Änderungen verwerfen',
      message: 'Möchten Sie die Änderungen verwerfen? Ihre Eingaben gehen dabei verloren.',
      confirmLabel: 'Verwerfen',
      destructive: true,
    };
    this.dialog
      .open<ConfirmDeleteDialogComponent, ConfirmDialogData, boolean>(ConfirmDeleteDialogComponent, {
        data,
        restoreFocus: true,
      })
      .afterClosed()
      .pipe(filter((confirmed) => confirmed === true))
      .subscribe(() => void this.router.navigate(['/']));
  }

  private applyServerErrors(error: unknown): void {
    const body = (error as { error?: { detail?: string; errors?: Record<string, string> } })?.error;
    const fieldErrors = body?.errors ?? {};
    let firstInvalid: 'title' | 'description' | null = null;
    if (fieldErrors['title']) {
      this.form.controls.title.setErrors({ server: fieldErrors['title'] });
      firstInvalid = 'title';
    }
    if (fieldErrors['description']) {
      this.form.controls.description.setErrors({ server: fieldErrors['description'] });
      firstInvalid ??= 'description';
    }
    if (fieldErrors['dueDate']) {
      this.form.controls.dueDate.setErrors({ server: fieldErrors['dueDate'] });
      firstInvalid ??= 'title';
    }
    if (body?.detail) {
      this.formError.set(body.detail);
    } else if (Object.keys(fieldErrors).length === 0) {
      this.formError.set('Die Aufgabe konnte nicht gespeichert werden. Bitte erneut versuchen.');
    }
    this.snackBar.open(
      this.formError() ?? 'Die Aufgabe konnte nicht gespeichert werden. Bitte prüfen Sie die Eingaben.',
      'Schließen',
      { duration: 5000 },
    );
    this.focusFirstInvalid(firstInvalid);
  }

  private focusFirstInvalid(force?: 'title' | 'description' | null): void {
    const target = force ?? (this.form.controls.title.invalid ? 'title' : this.form.controls.description.invalid ? 'description' : null);
    if (target === 'title') {
      this.titleInput()?.nativeElement.focus();
    } else if (target === 'description') {
      this.descriptionInput()?.nativeElement.focus();
    }
  }

  private parseLocalDate(value: string): Date | null {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
    return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
  }

  private toIsoDate(date: Date): string {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const day = String(date.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
  }
}
