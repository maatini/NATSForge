"""Monitor routes: control (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    Response,
)

from monitor.deps import AppDeps, console_view, token_matches
from monitor.runs import RunRequestError
from orchestrator.nats_client import connect_js, purge_task


def build_control_router(deps: AppDeps) -> APIRouter:  # noqa: C901 -- factory holds 5 handlers; baseline
    router = APIRouter()
    idx = deps.index
    run_manager = deps.runs
    app = deps.app
    _token_matches = partial(token_matches, deps)
    _console = partial(console_view, deps)

    @router.post("/tasks/{task_id}/cancel", response_class=HTMLResponse)
    async def task_cancel(request: Request, task_id: str) -> HTMLResponse:
        if not run_manager.knows(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        try:
            await run_manager.cancel(task_id, reason=str(form.get("reason") or ""))
        except RunRequestError as exc:
            # htmx only swaps 2xx responses; show the reason in place.
            return _console(request, task_id, notice=str(exc), notice_tone="fail")
        return _console(request, task_id, notice="Run cancelled.")

    @router.post("/tasks/{task_id}/pause", response_class=HTMLResponse)
    async def task_pause(request: Request, task_id: str) -> HTMLResponse:
        if not run_manager.knows(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        try:
            await run_manager.pause(task_id)
        except RunRequestError as exc:
            # htmx only swaps 2xx responses; show the reason in place.
            return _console(request, task_id, notice=str(exc), notice_tone="fail")
        return _console(request, task_id, notice="Run paused.")

    @router.post("/tasks/{task_id}/resume", response_class=HTMLResponse)
    async def task_resume(request: Request, task_id: str) -> HTMLResponse:
        if not run_manager.knows(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        try:
            await run_manager.resume(task_id)
        except RunRequestError as exc:
            # htmx only swaps 2xx responses; show the reason in place.
            return _console(request, task_id, notice=str(exc), notice_tone="fail")
        return _console(request, task_id, notice="Run resumed.")

    @router.post("/tasks/{task_id}/repair")
    async def task_repair(request: Request, task_id: str):
        if not run_manager.knows(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        try:
            handle = await run_manager.repair(
                task_id, reason=str(form.get("reason") or "")
            )
        except RunRequestError as exc:
            # htmx only swaps 2xx responses; show the reason in place.
            return _console(request, task_id, notice=str(exc), notice_tone="fail")
        return Response(
            status_code=204,
            headers={"HX-Redirect": f"/tasks/{handle.task_id}"},
        )

    @router.post("/tasks/{task_id}/delete")
    async def task_delete(request: Request, task_id: str):
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        if not idx.known(task_id) and not run_manager.knows(task_id):
            return HTMLResponse("not found", status_code=404)
        if not idx.nats_ok:
            return HTMLResponse(
                "NATS is disconnected; cannot delete evidence.",
                status_code=503,
            )
        handle = run_manager.get(task_id)
        if handle is not None and handle.active:
            return HTMLResponse("Cancel the run before deleting it.", status_code=400)
        summary = idx.summary(task_id)
        if (
            handle is None
            and summary is not None
            and not summary.completed
            and not summary.cancelled
        ):
            return HTMLResponse("Cancel the run before deleting it.", status_code=400)
        try:
            nc, js = await connect_js(app.state.nats_url)
        except Exception:
            return HTMLResponse(
                "NATS is disconnected; cannot delete evidence.",
                status_code=503,
            )
        try:
            await purge_task(js, task_id)
        except ValueError as exc:
            return HTMLResponse(str(exc), status_code=400)
        except Exception as exc:
            return HTMLResponse(f"Could not purge evidence: {exc}", status_code=503)
        finally:
            await nc.close()
        idx.drop(task_id)
        try:
            run_manager.forget(task_id)
        except RunRequestError as exc:
            return HTMLResponse(str(exc), status_code=400)
        return Response(status_code=204, headers={"HX-Redirect": "/"})

    return router
