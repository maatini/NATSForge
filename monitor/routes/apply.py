"""Monitor routes: apply (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    StreamingResponse,
)

from monitor.deps import (
    AppDeps,
    _last_event_id,
    _sse_message,
    changes_view,
    ctx,
    execute_apply,
    token_matches,
)


def build_apply_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    idx = deps.index
    templates = deps.templates
    app = deps.app
    _ctx = partial(ctx, deps)
    _changes_view = partial(changes_view, deps)
    _execute_apply = partial(execute_apply, deps)
    _token_matches = partial(token_matches, deps)

    @router.get("/tasks/{task_id}/changes", response_class=HTMLResponse)
    async def task_changes(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/changes.html",
            _ctx(**_changes_view(task_id), task_id=task_id),
        )

    @router.post("/tasks/{task_id}/apply", response_class=HTMLResponse)
    async def task_apply(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.apply_token):
            return HTMLResponse("invalid apply token", status_code=400)
        view, message, tone, detail = await _execute_apply(task_id, dry_run=False)
        return templates.TemplateResponse(
            request,
            "partials/changes.html",
            _ctx(
                **view,
                result_message=message,
                result_tone=tone,
                result_detail=detail,
                task_id=task_id,
            ),
        )

    @router.post("/tasks/{task_id}/apply/dry-run", response_class=HTMLResponse)
    async def task_apply_dry_run(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.apply_token):
            return HTMLResponse("invalid apply token", status_code=400)
        view, message, tone, detail = await _execute_apply(task_id, dry_run=True)
        return templates.TemplateResponse(
            request,
            "partials/changes.html",
            _ctx(
                **view,
                result_message=message,
                result_tone=tone,
                result_detail=detail,
                task_id=task_id,
            ),
        )

    @router.get("/tasks/{task_id}/events/live")
    async def task_live(request: Request, task_id: str, after: int | None = None):
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        last = _last_event_id(request, after)
        row_template = templates.get_template("partials/event_row.html")

        async def generate():
            events = idx.events(task_id)
            cursor = last
            for index, event in enumerate(events):
                if index <= last:
                    continue
                yield _sse_message(index, row_template.render({"event": event}))
                cursor = index
                if event.get("type") == "factory.task.completed":
                    yield "event: done\ndata:\n\n"
                    return
            while True:
                event = await idx.wait_for_event(task_id, cursor)
                if event is None:
                    return
                cursor += 1
                yield _sse_message(cursor, row_template.render({"event": event}))
                if event.get("type") == "factory.task.completed":
                    yield "event: done\ndata:\n\n"
                    return

        return StreamingResponse(generate(), media_type="text/event-stream")

    return router
