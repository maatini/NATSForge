"""Monitor routes: control (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from monitor.deps import AppDeps, console_view, ctx, navigation, token_matches
from monitor.project_delete import erase_local, local_target, plan_deletion
from monitor.runs import RunRequestError
from orchestrator.nats_client import connect_js, purge_task


async def _project_delete(deps: AppDeps, request: Request, name: str):
    runs, index = deps.runs, deps.index
    form = None
    if request.method == "POST":
        form = await request.form()
        if not token_matches(deps, form, deps.app.state.control_token):
            return PlainTextResponse("Invalid control token.", 400)
        if form.get("confirm") != name:
            return PlainTextResponse(
                "Type the exact project name to confirm deletion.", 400
            )
    target = local_target(runs, name)
    if target is None:
        return PlainTextResponse("Local project not found.", 404)
    try:
        await index.refresh_for_action()
    except Exception:
        return PlainTextResponse(
            "JetStream unavailable. No project data was deleted.", 503
        )
    try:
        plan = plan_deletion(runs, index, target)
    except RunRequestError as exc:
        return PlainTextResponse(str(exc), 409)
    except (ValueError, OSError):
        return PlainTextResponse("Could not verify local run metadata.", 409)
    if form is None:
        return deps.templates.TemplateResponse(
            request,
            "delete_project.html",
            ctx(
                deps,
                plan=plan,
                nav_projects=navigation(deps, current_task_id=""),
            ),
        )
    if form.get("revision") != plan.revision:
        return PlainTextResponse("Project changed. Review the deletion again.", 409)
    try:
        nc, js = await connect_js(deps.nats_url)
        try:
            for key in plan.task_ids:
                await purge_task(js, key)
        finally:
            await nc.close()
    except Exception:
        return PlainTextResponse(
            "Evidence deletion incomplete. Some events may have been removed. "
            "Local project files were kept. Review and retry.",
            503,
        )
    try:
        if (
            local_target(runs, name) != target
            or plan_deletion(runs, index, target) != plan
        ):
            return PlainTextResponse(
                "Project changed during evidence deletion. Local files kept.", 409
            )
        erase_local(runs, index, plan)
    except (RunRequestError, ValueError, OSError):
        return PlainTextResponse(
            "Evidence deleted, but local cleanup is incomplete. Check files and retry.",
            500,
        )
    return RedirectResponse("/", status_code=303)


def build_control_router(deps: AppDeps) -> APIRouter:  # noqa: C901 -- factory holds 5 handlers; baseline
    router = APIRouter()
    idx = deps.index
    run_manager = deps.runs
    app = deps.app
    _token_matches = partial(token_matches, deps)
    _console = partial(console_view, deps)

    @router.get("/projects/{name}/delete", response_class=HTMLResponse)
    @router.post("/projects/{name}/delete")
    async def project_delete(request: Request, name: str):
        return await _project_delete(deps, request, name)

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
