"""Monitor routes: decision (extracted from create_app, plan Phase 3B)."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    Response,
)

from events.schema import (
    SUBJECTS,
)
from monitor.deps import (
    AppDeps,
    ctx,
    decision_receipt,
    human_view,
    publish_run_event,
    token_matches,
)
from monitor.human import (
    DECISIONS,
    decision_for,
    latest_decision,
    latest_request,
    validate_reason,
)
from orchestrator.apply import ApplyError


def build_decision_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    idx = deps.index
    run_manager = deps.runs
    templates = deps.templates
    app = deps.app
    root = deps.root
    _publish_run_event = partial(publish_run_event, deps)
    _ctx = partial(ctx, deps)
    _human_view = partial(human_view, deps)
    _token_matches = partial(token_matches, deps)

    @router.post("/tasks/{task_id}/decision", response_class=HTMLResponse)
    async def task_decision(request: Request, task_id: str) -> Response:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        form = await request.form()
        if not _token_matches(form, app.state.control_token):
            return HTMLResponse("invalid control token", status_code=400)
        decision = str(form.get("decision") or "")
        try:
            reason = validate_reason(str(form.get("reason") or ""))
        except ValueError as exc:
            return templates.TemplateResponse(
                request,
                "partials/human_decision.html",
                _ctx(
                    task_id=task_id,
                    **_human_view(
                        task_id,
                        notice=str(exc),
                        notice_tone="fail",
                        reason_value=str(form.get("reason") or ""),
                    ),
                ),
            )
        if decision not in DECISIONS:
            return templates.TemplateResponse(
                request,
                "partials/human_decision.html",
                _ctx(
                    task_id=task_id,
                    **_human_view(
                        task_id,
                        notice="Decision must be approved or rejected.",
                        notice_tone="fail",
                        reason_value=reason,
                    ),
                ),
            )
        events = idx.events(task_id)
        summary = idx.summary(task_id)
        review_request = latest_request(events)
        existing = decision_for(review_request, latest_decision(events))
        if (
            summary is None
            or review_request is None
            or (not summary.awaiting_human and existing is None)
        ):
            return templates.TemplateResponse(
                request,
                "partials/human_decision.html",
                _ctx(
                    task_id=task_id,
                    **_human_view(
                        task_id,
                        notice="This run has no open human decision request.",
                        notice_tone="fail",
                    ),
                ),
            )
        if existing is not None:
            return templates.TemplateResponse(
                request,
                "partials/human_decision.html",
                _ctx(
                    task_id=task_id,
                    **_human_view(
                        task_id,
                        notice=f"A decision ({existing.decision}) is already recorded.",
                        notice_tone="fail",
                    ),
                ),
            )
        try:
            receipt = decision_receipt(root, task_id, events)
            if (
                form.get("reviewEventId") != receipt.review_event_id
                or form.get("changesetHash") != receipt.changeset_hash
            ):
                raise ApplyError("review or changeset changed. Reload the task and check the diff.")
        except ApplyError as exc:
            return templates.TemplateResponse(
                request,
                "partials/human_decision.html",
                _ctx(
                    task_id=task_id,
                    **_human_view(
                        task_id,
                        notice=f"Cannot bind a decision: {exc}",
                        notice_tone="fail",
                        reason_value=reason,
                    ),
                ),
            )
        publish = run_manager.publisher or _publish_run_event
        await publish(
            task_id,
            SUBJECTS["factory.human.decision"],
            {
                "decision": decision,
                "reason": reason,
                "reviewEventId": receipt.review_event_id,
                "changesetHash": receipt.changeset_hash,
                "source": "monitor",
            },
        )
        return Response(status_code=204, headers={"HX-Refresh": "true"})

    return router
