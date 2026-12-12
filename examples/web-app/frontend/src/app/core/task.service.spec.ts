import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { TaskService } from './task.service';

describe('TaskService', () => {
  let service: TaskService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting(), TaskService],
    });
    service = TestBed.inject(TaskService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('lädt die Aufgabenliste über GET /api/tasks', () => {
    service.getTasks().subscribe((tasks) => expect(tasks).toEqual([]));
    const req = httpMock.expectOne('/api/tasks');
    expect(req.request.method).toBe('GET');
    expect(req.request.params.has('status')).toBe(false);
    expect(req.request.params.has('q')).toBe(false);
    req.flush([]);
  });

  it('übergibt Status- und Suchfilter als Query-Parameter', () => {
    service.getTasks('erledigt', 'milch').subscribe();
    const req = httpMock.expectOne((r) => r.url === '/api/tasks');
    expect(req.request.params.get('status')).toBe('erledigt');
    expect(req.request.params.get('q')).toBe('milch');
    req.flush([]);
  });

  it('lädt eine einzelne Aufgabe über GET /api/tasks/{id}', () => {
    service.getTask(7).subscribe();
    const req = httpMock.expectOne('/api/tasks/7');
    expect(req.request.method).toBe('GET');
    req.flush({ id: 7 });
  });

  it('legt eine Aufgabe über POST /api/tasks an', () => {
    service.createTask({ title: 'Neu', description: null, dueDate: null }).subscribe();
    const req = httpMock.expectOne('/api/tasks');
    expect(req.request.method).toBe('POST');
    expect(req.request.body.title).toBe('Neu');
    req.flush({ id: 1, title: 'Neu' });
  });

  it('aktualisiert eine Aufgabe über PUT /api/tasks/{id}', () => {
    service.updateTask(3, { title: 'Aktualisiert', description: 'Text', dueDate: '2026-12-20' }).subscribe();
    const req = httpMock.expectOne('/api/tasks/3');
    expect(req.request.method).toBe('PUT');
    expect(req.request.body.dueDate).toBe('2026-12-20');
    req.flush({ id: 3 });
  });

  it('ändert den Status über PATCH /api/tasks/{id}/status', () => {
    service.updateStatus(3, 'erledigt').subscribe();
    const req = httpMock.expectOne('/api/tasks/3/status');
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ status: 'erledigt' });
    req.flush({ id: 3, status: 'erledigt' });
  });

  it('löscht eine Aufgabe über DELETE /api/tasks/{id}', () => {
    service.deleteTask(3).subscribe();
    const req = httpMock.expectOne('/api/tasks/3');
    expect(req.request.method).toBe('DELETE');
    req.flush(null);
  });

  it('gibt Serverfehler (404) an den Aufrufer weiter', () => {
    let receivedStatus: number | undefined;
    service.getTask(999).subscribe({
      error: (error: { status: number }) => {
        receivedStatus = error.status;
      },
    });
    httpMock.expectOne('/api/tasks/999').flush({ title: 'Nicht gefunden' }, { status: 404, statusText: 'Not Found' });
    expect(receivedStatus).toBe(404);
  });

  it('gibt Netzwerkfehler an den Aufrufer weiter', () => {
    let failed = false;
    service.getTasks().subscribe({
      error: () => {
        failed = true;
      },
    });
    httpMock.expectOne('/api/tasks').error(new ProgressEvent('error'));
    expect(failed).toBe(true);
  });
});
