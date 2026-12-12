import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { MatSnackBar } from '@angular/material/snack-bar';
import { provideRouter } from '@angular/router';
import { Observable, of, throwError } from 'rxjs';
import { vi } from 'vitest';

import { Task } from '../../core/task.model';
import { TaskService } from '../../core/task.service';
import { TaskListComponent } from './task-list.component';

const sampleTask: Task = {
  id: 1,
  title: 'Milch kaufen',
  description: null,
  status: 'offen',
  dueDate: '2026-12-20',
  createdAt: '2026-12-12T10:00:00Z',
  updatedAt: '2026-12-12T10:00:00Z',
};

describe('TaskListComponent', () => {
  let fixture: ComponentFixture<TaskListComponent>;
  let getTasks: ReturnType<typeof vi.fn>;

  async function setup(result: Observable<Task[]>) {
    getTasks = vi.fn().mockReturnValue(result);
    await TestBed.configureTestingModule({
      imports: [TaskListComponent],
      providers: [
        provideRouter([]),
        provideNoopAnimations(),
        { provide: TaskService, useValue: { getTasks } },
        { provide: MatSnackBar, useValue: { open: vi.fn() } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(TaskListComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('zeigt geladene Aufgaben mit deutschem Status-Label', async () => {
    await setup(of([sampleTask]));
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Milch kaufen');
    expect(text).toContain('Offen');
    expect(text).toContain('20.12.2026');
  });

  it('zeigt den Leerzustand „Noch keine Aufgaben", wenn die Liste leer ist', async () => {
    await setup(of([]));
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Noch keine Aufgaben');
  });

  it('zeigt den Fehlerzustand mit „Erneut versuchen", wenn das Laden fehlschlägt', async () => {
    await setup(throwError(() => new Error('Netzwerkfehler')));
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('konnten nicht geladen werden');
    expect(text).toContain('Erneut versuchen');
  });
});
