"""Monitor routes: tasks (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial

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
    next_action,
    repair_ids,
    run_form,
    run_view,
    sidecars,
    token_matches,
)
from monitor.runs import RunRequestError


def _index_page(
    deps: AppDeps, request: Request, submitted: dict | None = None, error: str | None = None
) -> HTMLResponse:
    dashboard = dashboard_data(deps, request)
    tasks = dashboard.get("tasks")
    return deps.templates.TemplateResponse(
        request,
        "index.html",
        ctx(deps, dashboard=dashboard, run_form=submitted, run_error=error,
            examples=examples(deps), repair_ids=repair_ids(deps, tasks),
            delete_ids=delete_ids(deps, tasks)),
        status_code=400 if error is not None else 200,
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
    app = deps.app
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
    _run_form = partial(run_form, deps)
    _dashboard = partial(dashboard_data, deps)

    @router.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return _index_page(deps, request)

    @router.post("/tasks")
    async def task_create(request: Request):
        form = await request.form()
        if not _token_matches(form, app.state.command_token):
            return HTMLResponse("invalid command token", status_code=400)
        submitted = _run_form(form)
        try:
            handle = await run_manager.start(
                ticket=submitted["ticket"],
                ticket_name=submitted["name"],
                repo=submitted["repo"],
                researcher=submitted["researcher"],
                research_mode=submitted.get("research_mode", "auto"),
                review_mode=submitted["review_mode"],
                strategy=submitted["strategy"],
                max_turns=submitted["max_turns"],
                timeout=submitted["timeout"],
                create_repo=submitted["create_repo"],
                new_repo_name=submitted["new_repo"],
            )
        except RunRequestError as exc:
            return _index_page(deps, request, submitted, str(exc))
        return RedirectResponse(url=f"/tasks/{handle.task_id}", status_code=303)

    @router.get("/partials/tasks", response_class=HTMLResponse)
    async def task_partial(request: Request) -> HTMLResponse:
        dashboard = _dashboard(request)
        return templates.TemplateResponse(
            request,
            "partials/task_table.html",
            _ctx(
                dashboard=dashboard,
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
                    _ctx(),
                    status_code=404,
                )
            return templates.TemplateResponse(
                request,
                "starting.html",
                _ctx(
                    task_id=task_id,
                    can_delete=_can_delete(task_id),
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
