import { Routes } from '@angular/router';

import { TaskDetailComponent } from './features/task-detail/task-detail.component';
import { TaskFormComponent } from './features/task-form/task-form.component';
import { TaskListComponent } from './features/task-list/task-list.component';

export const routes: Routes = [
  { path: '', component: TaskListComponent, title: 'Aufgaben' },
  { path: 'tasks/new', component: TaskFormComponent, title: 'Neue Aufgabe' },
  { path: 'tasks/:id', component: TaskDetailComponent, title: 'Aufgabe' },
  { path: 'tasks/:id/edit', component: TaskFormComponent, title: 'Aufgabe bearbeiten' },
  { path: '**', redirectTo: '' },
];
