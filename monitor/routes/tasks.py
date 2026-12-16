"""Monitor routes: tasks (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
)

from monitor.deps import (
    AppDeps,
    can_delete,
    changes_view,
    completed,
    ctx,
    dashboard_data,
    delete_ids,
    event_rows,
    examples,
    flow,
    human_view,
    navigation,
    next_action,
    repair_ids,
    run_form,
    run_view,
    sidecars,
    token_matches,
)
from monitor.project_environments import ENVIRONMENT_LABELS
from monitor.runs import RunRequestError
from monitor.scaffolding import STACK_LABELS, TARGET_STACKS


def _project_form(form) -> dict:
    return {
        "name": str(form.get("name") or "").strip(),
        "stack": str(form.get("stack") or "python").strip(),
        "environment": str(form.get("environment", "none")),
    }


def _project_stacks() -> list[tuple[str, str]]:
    return [(key, STACK_LABELS[key]) for key in TARGET_STACKS]


async def _create_task(
    deps: AppDeps, request: Request, form
) -> HTMLResponse | RedirectResponse:
    if not token_matches(deps, form, deps.app.state.command_token):
        return HTMLResponse("invalid command token", status_code=400)
    submitted = run_form(deps, form)
    try:
        handle = await deps.runs.start(
            ticket=submitted["ticket"],
            ticket_name=submitted["name"],
            run_title=submitted["run_title"],
            repo=submitted["repo"],
            researcher=submitted["researcher"],
            research_mode=submitted.get("research_mode", "auto"),
            review_mode=submitted["review_mode"],
            strategy=submitted["strategy"],
            max_turns=submitted["max_turns"],
            timeout=submitted["timeout"],
        )
    except RunRequestError as exc:
        return _index_page(deps, request, submitted, str(exc))
    return RedirectResponse(url=f"/tasks/{handle.task_id}", status_code=303)


def _create_project(
    deps: AppDeps, request: Request, form
) -> HTMLResponse | RedirectResponse:
    if not token_matches(deps, form, deps.app.state.command_token):
        return HTMLResponse("invalid command token", status_code=400)
    submitted = _project_form(form)
    try:
        repo = deps.runs.create_project(
            submitted["name"], submitted["stack"], environment=submitted["environment"]
        )
    except RunRequestError as exc:
        return _index_page(
            deps, request, project_submitted=submitted, project_error=str(exc)
        )
    return RedirectResponse(
        url="/?" + urlencode({"created": repo.name}), status_code=303
    )


def _index_page(
    deps: AppDeps,
    request: Request,
    submitted: dict | None = None,
    error: str | None = None,
    *,
    project_submitted: dict | None = None,
    project_error: str | None = None,
) -> HTMLResponse:
    dashboard = dashboard_data(deps, request)
    tasks = dashboard.get("tasks")
    project_notice = ""
    panel = str(request.query_params.get("panel") or "").strip()
    created = str(request.query_params.get("created") or "").strip()
    project = next((r for r in deps.runs.repos() if r.name == created), None) if created else None
    if project is not None:
        project_notice = (
            f"Created project targets/{created}. Choose it under New run."
        )
        if (project.path / "DEVELOPMENT.md").is_file():
            project_notice += " See DEVELOPMENT.md for local setup."
        if submitted is None:
            submitted = {"repo": created}
    return deps.templates.TemplateResponse(
        request,
        "index.html",
        ctx(
            deps,
            dashboard=dashboard,
            run_form=submitted,
            run_error=error,
            project_form=project_submitted or {},
            project_error=project_error,
            project_notice=project_notice,
            run_open=bool(project_notice) or panel == "run",
            project_open=panel == "project" or project_error is not None,
            project_stacks=_project_stacks(),
            project_environments=ENVIRONMENT_LABELS.items(),
            examples=examples(deps),
            repair_ids=repair_ids(deps, tasks),
            delete_ids=delete_ids(deps, tasks),
        ),
        status_code=400 if error is not None or project_error is not None else 200,
    )


def _actions_fragment(deps: AppDeps, request: Request, task_id: str) -> HTMLResponse:
    summary = deps.index.summary(task_id)
    if summary is None:
        return HTMLResponse("not found", status_code=404)
    changes = changes_view(deps, task_id, include_diff=False) if summary.completed else {}
    return deps.templates.TemplateResponse(
        request, "partials/run_actions.html",
        ctx(deps, task_id=task_id, next_action=next_action(deps, task_id, changes),
            **human_view(deps, task_id)),
    )


def build_tasks_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    idx = deps.index
    run_manager = deps.runs
    templates = deps.templates
    _ctx = partial(ctx, deps)
    _repair_ids = partial(repair_ids, deps)
    _can_delete = partial(can_delete, deps)
    _delete_ids = partial(delete_ids, deps)
    _event_rows = partial(event_rows, deps)
    _flow = partial(flow, deps)
    _completed = partial(completed, deps)
    _sidecars = partial(sidecars, deps)
    _human_view = partial(human_view, deps)
    _changes_view = partial(changes_view, deps)
    _token_matches = partial(token_matches, deps)
    _run_view = partial(run_view, deps)
    _next_action = partial(next_action, deps)
    _dashboard = partial(dashboard_data, deps)

    @router.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return _index_page(deps, request)

    @router.post("/projects")
    async def project_create(request: Request):
        return _create_project(deps, request, await request.form())

    @router.post("/tasks")
    async def task_create(request: Request):
        return await _create_task(deps, request, await request.form())

    @router.get("/partials/tasks", response_class=HTMLResponse)
    async def task_partial(request: Request) -> HTMLResponse:
        dashboard = _dashboard(request)
        return templates.TemplateResponse(
            request,
            "partials/task_table.html",
            _ctx(
                dashboard=dashboard,
                refresh_projects=True,
                repair_ids=_repair_ids(dashboard.get("tasks")),
                delete_ids=_delete_ids(dashboard.get("tasks")),
            ),
        )

    @router.get("/tasks/{task_id}", response_class=HTMLResponse)
    async def task_page(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            if not run_manager.knows(task_id):
                return templates.TemplateResponse(
                    request,
                    "not_found.html",
                    _ctx(nav_projects=navigation(deps, current_task_id=task_id)),
                    status_code=404,
                )
            return templates.TemplateResponse(
                request,
                "starting.html",
                _ctx(
                    task_id=task_id,
                    can_delete=_can_delete(task_id),
                    nav_projects=navigation(deps, current_task_id=task_id),
                    **_run_view(task_id),
                ),
            )
        events = idx.events(task_id)
        summary = idx.summary(task_id)
        changes = _changes_view(task_id)
        return templates.TemplateResponse(
            request,
            "task.html",
            _ctx(
                summary=summary,
                events=events,
                view=_flow(task_id),
                task_id=task_id,
                nav_projects=navigation(deps, current_task_id=task_id),
                next_action=_next_action(task_id, changes),
                can_delete=_can_delete(task_id),
                **_sidecars(events),
                **_human_view(task_id),
                **changes,
                **_run_view(task_id, completed=_completed(events)),
            ),
        )

    @router.get("/tasks/{task_id}/actions", response_class=HTMLResponse)
    async def task_actions(request: Request, task_id: str) -> HTMLResponse:
        return _actions_fragment(deps, request, task_id)

    @router.get("/tasks/{task_id}/flow", response_class=HTMLResponse)
    async def task_flow(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/flow.html",
            _ctx(view=_flow(task_id), task_id=task_id),
        )

    @router.get("/tasks/{task_id}/summary", response_class=HTMLResponse)
    async def task_summary(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        events = idx.events(task_id)
        return templates.TemplateResponse(
            request,
            "partials/task_header.html",
            _ctx(
                summary=idx.summary(task_id),
                task_id=task_id,
                run_completed=_completed(events),
            ),
        )

    @router.get("/tasks/{task_id}/sources", response_class=HTMLResponse)
    async def task_sources(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/sources.html",
            _ctx(task_id=task_id, **_sidecars(idx.events(task_id))),
        )

    @router.get("/tasks/{task_id}/events", response_class=HTMLResponse)
    async def task_events(task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return HTMLResponse(_event_rows(idx.events(task_id)))

    @router.get("/tasks/{task_id}/console", response_class=HTMLResponse)
    async def task_console(request: Request, task_id: str) -> HTMLResponse:
        if run_manager.get(task_id) is None:
            return HTMLResponse("not found", status_code=404)
        events = idx.events(task_id)
        return templates.TemplateResponse(
            request,
            "partials/run_console.html",
            _ctx(
                task_id=task_id,
                **_run_view(task_id, completed=_completed(events)),
            ),
        )

    return router
