"""Shared monitor dependencies and view helpers.

The helpers used to be closures inside ``create_app``; they now take
an explicit :class:`AppDeps`. Route modules bind them with
``functools.partial`` so handler bodies are unchanged.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
)
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from events.schema import (
    AGENT_HUMAN,
    AGENT_MONITOR,
    AGENT_ORCHESTRATOR,
    SUBJECTS,
    make_event,
)
from monitor.dashboard import (
    TaskQuery,
    dashboard_view,
    failure_label,
    project_navigation,
)
from monitor.files import (
    changed_file_views,
    receipt_path,
    task_repo,
    task_worktree,
    worktree_entries,
)
from monitor.flow import build_flow
from monitor.human import (
    decision_for,
    latest_decision,
    latest_request,
)
from monitor.index import EventIndex
from monitor.project_delete import local_target
from monitor.render import flow_view
from monitor.runs import RunManager
from monitor.sidecars import read_sidecar
from orchestrator.apply import (
    ApplyError,
    HumanApproval,
    Receipt,
    apply_changes,
    incomplete_apply_tasks,
    load_receipt,
)
from orchestrator.changeset import changeset_hash
from orchestrator.evidence import verified_seal
from orchestrator.nats_client import connect_js, publish_event

FACTORY_ROOT = Path(__file__).resolve().parent.parent

CONTROL_SUBJECTS = {
    SUBJECTS["factory.task.cancelled"],
    SUBJECTS["factory.task.paused"],
    SUBJECTS["factory.task.resumed"],
}
HUMAN_SUBJECTS = {SUBJECTS["factory.human.decision"]}


@dataclass
class AppDeps:
    app: FastAPI
    index: EventIndex
    runs: RunManager
    templates: Jinja2Templates
    root: Path
    sidecar_roots: list[Path]
    nats_url: str


async def publish_run_event(deps: AppDeps, task_id: str, subject: str, payload: dict) -> None:
    if subject in CONTROL_SUBJECTS:
        agent = AGENT_MONITOR
    elif subject in HUMAN_SUBJECTS:
        agent = AGENT_HUMAN
    else:
        agent = AGENT_ORCHESTRATOR
    nc, js = await connect_js(deps.nats_url)
    try:
        start = time.monotonic()
        await publish_event(js, make_event(task_id, agent, subject, payload))
        deps.index.metrics.publish.append(time.monotonic()-start)
    finally:
        await nc.close()


def ctx(deps: AppDeps, **extra):
    repos = deps.runs.repos()
    if dashboard := extra.get("dashboard"):
        extra["nav_projects"] = project_navigation(
            dashboard["all_tasks"],
            [repo.name for repo in repos],
            selected_repo=dashboard["query"].repo,
        )
    return {
        "nats_ok": deps.index.nats_ok,
        "repos": repos,
        "deletable_projects": {
            repo.name for repo in repos if repo.path == local_target(deps.runs, repo.name)
        } if extra.get("nav_projects") else set(),
        "command_token": deps.app.state.command_token,
        "control_token": deps.app.state.control_token,
        "now_clock": time.strftime("%H:%M:%S", time.localtime()),
        **extra,
    }


def navigation(deps: AppDeps, *, current_task_id: str) -> list[dict]:
    """Task pages show all projects, independent of dashboard filters."""
    return project_navigation(
        deps.index.tasks(),
        [repo.name for repo in deps.runs.repos()],
        current_task_id=current_task_id,
    )


def examples(deps: AppDeps, ) -> list[dict]:
    """Example ticket names shipped with the repo (texts served statically)."""
    out: list[dict] = []
    examples_dir = FACTORY_ROOT / "examples"
    try:
        paths = sorted(examples_dir.glob("*.md"))
    except OSError:
        return out
    for path in paths[:8]:
        out.append({"name": path.name})
    return out


def repair_ids(deps: AppDeps, tasks) -> dict[str, bool]:
    """Tasks the list may offer a repair action for (known, finished)."""
    result: dict[str, bool] = {}
    for task in tasks or []:
        handle = deps.runs.get(task.task_id)
        result[task.task_id] = bool(
            handle is not None
            and not handle.active
            and handle.ticket_path.is_file()
        )
    return result


def can_delete(deps: AppDeps, task_id: str) -> bool:
    """Settled runs only: a live process or unfinished CLI run stays."""
    handle = deps.runs.get(task_id)
    if handle is not None:
        return not handle.active
    summary = deps.index.summary(task_id)
    if summary is None:
        return False
    return summary.completed or summary.cancelled


def delete_ids(deps: AppDeps, tasks) -> dict[str, bool]:
    return {task.task_id: can_delete(deps, task.task_id) for task in tasks or []}


def event_rows(deps: AppDeps, events: list[dict]) -> str:
    template = deps.templates.get_template("partials/event_row.html")
    return "".join(template.render({"event": event}) for event in events)


def flow(deps: AppDeps, task_id: str) -> dict:
    flow = build_flow(
        deps.index.events(task_id), worktree_root=deps.root, summary=deps.index.summary(task_id)
    )
    return flow_view(flow, now=datetime.now(timezone.utc))


def completed(deps: AppDeps, events: list[dict]) -> bool:
    return any(event.get("type") in {"factory.task.completed", "factory.task.cancelled"} for event in events)


def sidecars(deps: AppDeps, events: list[dict]) -> dict:
    has_research = any(event.get("type") == "factory.research.published" for event in events)
    return {
        "ticket": read_sidecar("ticket", events, deps.root, ticket_roots=deps.sidecar_roots),
        "plan": read_sidecar("plan", events, deps.root),
        "research": read_sidecar("research", events, deps.root) if has_research else None,
        "has_research": has_research,
        "run_completed": completed(deps, events),
    }


def apply_block_reason(deps: AppDeps, 
    summary,
    *,
    worktree: Path | None,
    repo: Path | None,
    receipt_exists: bool,
) -> str:
    if summary is None:
        return "No task summary available."
    if summary.incomplete:
        return "Incomplete evidence: apply blocked."
    if not summary.completed:
        return "Apply is available after the run completes."
    if summary.awaiting_human:
        return "Waiting for a human decision on the reviewer's request."
    if summary.human == "invalid":
        return "The decision does not match the sealed changeset or review."
    if summary.human == "rejected":
        return "A human rejected this run. Apply stays blocked."
    if summary.gate == "passed" and summary.review in {"passed", "needs_human"} and not summary.merge_allowed:
        return "No matching seal for the recorded gate and review."
    if not summary.merge_allowed:
        return f"Apply is blocked until gate and review both pass (gate {summary.gate}, review {summary.review})."
    if worktree is None:
        return "The recorded worktree is not available under the configured worktree root."
    if repo is None:
        return "The recorded target repo is missing from the run context."
    if not receipt_exists:
        return "The sealed receipt for this run was not found."
    return ""


def decision_receipt(root: Path, task_id: str, events: list[dict]) -> Receipt:
    """Bind both the displayed request and the posted response to the same seal."""
    seal = verified_seal(events)
    try:
        receipt = load_receipt(receipt_path(root, task_id))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ApplyError("invalid review receipt") from exc
    if (
        not seal
        or receipt.task_id != task_id
        or receipt.review_verdict != "needs_human"
        or seal.get("reviewVerdict") != receipt.review_verdict
        or seal.get("reviewEventId") != receipt.review_event_id
        or seal.get("gateEventId") != receipt.gate_event_id
        or seal.get("changesetHash") != receipt.changeset_hash
        or receipt.review_changeset_hash != receipt.changeset_hash
        or changeset_hash(receipt.files) != receipt.changeset_hash
    ):
        raise ApplyError("receipt does not match the sealed review and changeset")
    return receipt


def human_view(deps: AppDeps,
    task_id: str,
    *,
    notice: str = "",
    notice_tone: str = "muted",
    reason_value: str = "",
) -> dict:
    events = deps.index.events(task_id)
    summary = deps.index.summary(task_id)
    request = latest_request(events)
    decision = decision_for(request, latest_decision(events))
    if request is None:
        return {"human": None, "human_notice": notice, "human_notice_tone": notice_tone}
    can_decide = bool(
        summary is not None
        and summary.awaiting_human
        and decision is None
    )
    worktree = task_worktree(deps.root, events)
    repo = task_repo(events)
    file_count = len(worktree_entries(worktree) or ()) if worktree is not None else 0
    digest = ""
    if can_decide:
        try:
            digest = decision_receipt(deps.root, task_id, events).changeset_hash
        except ApplyError as exc:
            can_decide = False
            notice = notice or f"Cannot bind a decision: {exc}"
            notice_tone = "fail"
    return {
        "human": {
            "request": request,
            "decision": decision,
            "can_decide": can_decide,
            "awaiting": can_decide,
            "summary_human": summary.human if summary else "missing",
            "file_count": file_count,
            "repo_label": Path(repo).name if repo else "",
            "changeset_short": digest[:12],
            "changeset_hash": digest,
        },
        "human_notice": notice,
        "human_notice_tone": notice_tone,
        "human_reason_value": reason_value,
    }


def changes_view(deps: AppDeps, task_id: str, *, include_diff: bool = True) -> dict:
    events = deps.index.events(task_id)
    summary = deps.index.summary(task_id)
    worktree = task_worktree(deps.root, events)
    repo = task_repo(events)
    receipt_file = receipt_path(deps.root, task_id)
    receipt_exists = receipt_file.is_file()
    entries = worktree_entries(worktree) if worktree is not None else None
    files = (changed_file_views(worktree, entries)
             if include_diff and worktree is not None and entries is not None else [])
    binding_error = ""
    if (
        summary is not None
        and summary.review == "needs_human"
        and summary.human == "approved"
        and receipt_exists
    ):
        request = latest_request(events)
        decision = decision_for(request, latest_decision(events))
        if decision is None:
            binding_error = "The human approval is missing from the stream."
        else:
            try:
                receipt = load_receipt(receipt_file)
            except ApplyError as exc:
                binding_error = str(exc)
            else:
                if decision.changeset_hash != receipt.changeset_hash:
                    binding_error = "The human approval does not match the sealed changeset."
                elif decision.review_event_id != receipt.review_event_id:
                    binding_error = "The human approval does not match the sealed review event."
    reason = binding_error or apply_block_reason(deps, 
        summary,
        worktree=worktree,
        repo=repo,
        receipt_exists=receipt_exists,
    )
    changeset_short = ""
    receipt_target_ok = False
    matches = False
    recovery = False
    if receipt_exists:
        try:
            loaded = load_receipt(receipt_file)
            changeset_short = str(loaded.changeset_hash or "")[:12]
            matches = entries is not None and changeset_hash(entries) == loaded.changeset_hash
            receipt_target_ok = bool(
                repo is not None
                and Path(loaded.target).resolve() == Path(repo).resolve()
            )
        except (ApplyError, OSError, ValueError):
            changeset_short = ""
    if receipt_target_ok and repo is not None:
        try:
            recovery = task_id in incomplete_apply_tasks(repo)
        except OSError:
            reason = reason or "Unable to read the apply journal."
    if recovery:
        reason = "Recovery required. Check the target and use orchestrator.apply --recover before retrying."
    elif not reason:
        if not receipt_target_ok:
            reason = "Cannot verify the sealed receipt and target."
        elif entries is None:
            reason = "Unable to read worktree changes."
        elif not matches:
            reason = "Worktree differs from the sealed changeset."
    if summary and summary.incomplete:
        reason = "Incomplete evidence: approval and apply are blocked."
    available = summary is not None and summary.merge_allowed and not reason
    gate_v = summary.gate if summary else "pending"
    review_v = summary.review if summary else "missing"
    human_v = summary.human if summary else "missing"
    checklist = [
        {"label": "Gate passed", "ok": gate_v == "passed", "detail": gate_v},
        {
            "label": "Review passed or human-approved",
            "ok": bool(summary and summary.merge_allowed),
            "detail": review_v if review_v != "needs_human" else f"needs_human · human {human_v}",
        },
        {
            "label": "Receipt sealed",
            "ok": bool(changeset_short),
            "detail": f"changeset {changeset_short}" if changeset_short else ("unreadable" if receipt_exists else "missing"),
        },
        {
            "label": "Worktree available",
            "ok": worktree is not None,
            "detail": str(worktree) if worktree else "not recorded",
        },
        {
            "label": "Worktree matches sealed changeset",
            "ok": matches,
            "detail": "verified" if matches else "not verified",
        },
        {
            "label": "Target repo matches receipt",
            "ok": receipt_target_ok,
            "detail": str(repo) if repo else "not recorded",
        },
    ]
    if review_v == "needs_human":
        checklist.insert(
            2,
            {
                "label": "Human decision bound to receipt",
                "ok": human_v == "approved" and bool(changeset_short) and not binding_error,
                "detail": binding_error or human_v,
            },
        )
    return {
        "completed": bool(summary.completed) if summary else False,
        "merge_allowed": bool(summary.merge_allowed) if summary else False,
        "gate": gate_v,
        "review": review_v,
        "human_state": human_v,
        "awaiting_human": bool(summary.awaiting_human) if summary else False,
        "worktree": str(worktree) if worktree else "",
        "repo": str(repo) if repo else "",
        "receipt_exists": receipt_exists,
        "changeset_short": changeset_short,
        "checklist": checklist,
        "additions": sum(int(f.get("additions") or 0) for f in files),
        "deletions": sum(int(f.get("deletions") or 0) for f in files),
        "available": available,
        "recovery_required": recovery,
        "output_terminal": bool(summary and summary.output_terminal),
        "output_strategy": bool(summary and summary.output_strategy),
        "reason": reason,
        "files": files,
        "file_count": len(files),
        "apply_token": deps.app.state.apply_token,
    }


async def execute_apply(deps: AppDeps, 
    task_id: str, *, dry_run: bool
) -> tuple[dict, str, str, str]:
    """Run receipt-bound apply and return view + result fields."""
    events = deps.index.events(task_id)
    worktree = task_worktree(deps.root, events)
    repo = task_repo(events)
    receipt_file = receipt_path(deps.root, task_id)
    view = changes_view(deps, task_id)
    if not view["available"]:
        return view, f"Cannot apply: {view['reason']}", "fail", ""
    # apply_block_reason(deps, ) rejects missing worktree/repo before availability.
    assert worktree is not None and repo is not None
    approval = None
    try:
        receipt = load_receipt(receipt_file)
        if Path(receipt.target).resolve() != Path(repo).resolve():
            raise ApplyError("receipt target does not match the recorded repo")
        if receipt.review_verdict == "needs_human":
            request = latest_request(events)
            decision = decision_for(request, latest_decision(events))
            if decision is not None:
                approval = HumanApproval(
                    decision=decision.decision,
                    event_id=decision.event_id,
                    changeset_hash=decision.changeset_hash,
                    review_event_id=decision.review_event_id,
                )
        applied = await run_in_threadpool(
            apply_changes,
            worktree,
            repo,
            receipt,
            dry_run=dry_run,
            human_approval=approval,
        )
    except (ApplyError, OSError, ValueError) as exc:
        return view, f"Apply failed: {exc}", "fail", ""
    action = "would apply" if dry_run else "applied"
    noun = "file" if len(applied) == 1 else "files"
    message = f"Dry run ok: {action} {len(applied)} {noun}." if dry_run else (
        f"{action.capitalize()} {len(applied)} {noun} to {repo}."
    )
    return view, message, "ok", "\n".join(applied)


def token_matches(deps: AppDeps, form, token: str) -> bool:
    supplied = str(form.get("token") or "")
    return secrets.compare_digest(supplied, token)


def run_view(deps: AppDeps, 
    task_id: str,
    *,
    completed: bool = False,
    notice: str = "",
    notice_tone: str = "muted",
) -> dict:
    handle = deps.runs.get(task_id)
    if handle is None:
        return {"run": None}
    can_repair = not handle.active and handle.ticket_path.is_file()
    return {
        "run": {
            "task_id": handle.task_id,
            "run_title": handle.run_title,
            "status": handle.status(),
            "state": handle.state,
            "active": handle.active,
            "paused": handle.paused,
            "queued": handle.state == "queued",
            "completed": completed,
            "exit_code": handle.exit_code,
            "pid": handle.pid,
            "cancel_reason": handle.cancel_reason,
            "repair_of": handle.repair_of or "",
            "can_cancel": handle.active,
            "can_pause": handle.active
            and not handle.paused
            and handle.state != "queued",
            "can_resume": handle.paused,
            "can_repair": can_repair,
            "notice": notice,
            "notice_tone": notice_tone,
            "started": time.strftime(
                "%H:%M:%S", time.localtime(handle.started_at)
            ),
            "repo": str(handle.repo),
            "ticket": str(handle.ticket_path),
            "log_path": str(handle.log_path),
            "preflight_warnings": handle.extra.get("preflightWarnings") or [],
            "tail": deps.runs.tail(task_id),
        }
    }


def next_action(deps: AppDeps, task_id: str, changes: dict) -> dict | None:
    """One primary next step for the operator, derived from evidence."""
    summary = deps.index.summary(task_id)
    if summary is None:
        return None
    run = run_view(deps, task_id, completed=completed(deps, deps.index.events(task_id))).get("run")
    if summary.incomplete:
        return {"tone":"fail","text":"Incomplete evidence. Approval and apply are blocked.","links":[]}
    if summary.completed and not summary.cancelled and summary.triage_action:
        return {"tone": "fail", "text": summary.triage_action, "links": []}
    if summary.apply_failed:
        return {"tone": "fail", "text": f"Apply failed. {summary.reason}", "links": []}
    if summary.awaiting_human:
        return {
            "tone": "run",
            "text": "Waiting for your decision — the reviewer asked for a human.",
            "links": [{"href": "#human-decision", "label": "Decide now", "primary": True}],
        }
    if run and run.get("paused"):
        return {
            "tone": "run",
            "text": "Run paused — resume or cancel it in the console.",
            "links": [{"href": "#run-console", "label": "Open console", "primary": True}],
        }
    if not summary.completed and (run is None or run.get("active")):
        if run and run.get("queued"):
            text = "Queued — waiting for the worker to pick up the run."
        elif summary.stage == "queued":
            text = "Waiting for the next stage."
        else:
            text = f"Running in stage {summary.stage}"
            progress = summary.progress
            if progress.get("stale"):
                text += (
                    f" · no new events for {progress['idle_duration']}"
                    " — agent may be thinking or stuck"
                )
            text += "."
        actions = [{"href": "#flow", "label": "View flow", "primary": True}]
        if run:
            actions.append({"href": "#run-console", "label": "Console", "primary": False})
        return {"tone": "run", "text": text, "links": actions}
    if summary.output_terminal:
        return {"tone": "ok", "text": "Output ready. This strategy does not apply changes.",
                "links": [{"href": "#sources", "label": "View sources", "primary": True}]}
    if summary.merge_allowed and changes.get("available"):
        return {
            "tone": "ok",
            "text": "Checks passed. Review the sealed changes and run a dry run before applying.",
            "links": [{"href": "#changes", "label": "Review & apply", "primary": True}],
        }
    if summary.merge_allowed:
        return {
            "tone": "run",
            "text": f"Checks passed, but apply is not available: {changes.get('reason') or 'see Changes & apply'}.",
            "links": [{"href": "#changes", "label": "Open Changes & apply", "primary": True}],
        }
    if summary.completed or summary.cancelled:
        blocked = failure_label(summary)
        links = [{"href": "#flow", "label": "See flow result", "primary": True}]
        if run and run.get("can_repair"):
            links = [{"href": "#run-console", "label": "Repair as new run", "primary": True}]
        message = "Cancelled" if summary.cancelled else f"Run finished · {blocked}"
        return {
            "tone": "fail",
            "text": f"{message}. Inspect the flow for details.",
            "links": links,
        }
    return {
        "tone": "run",
        "text": "Starting — events will appear in the flow below.",
        "links": [{"href": "#flow", "label": "View flow", "primary": True}],
    }


def console_view(deps: AppDeps, 
    request: Request,
    task_id: str,
    *,
    notice: str = "",
    notice_tone: str = "muted",
    status_code: int = 200,
) -> HTMLResponse:
    return deps.templates.TemplateResponse(
        request,
        "partials/run_console.html",
        ctx(deps, 
            task_id=task_id,
            notice=notice,
            notice_tone=notice_tone,
            **run_view(deps, 
                task_id,
                completed=completed(deps, deps.index.events(task_id)),
                notice=notice,
                notice_tone=notice_tone,
            ),
        ),
        status_code=status_code,
    )


def run_form(deps: AppDeps, form) -> dict:
    return {
        "ticket": str(form.get("ticket") or ""),
        "name": str(form.get("name") or ""),
        "run_title": str(form.get("run_title") or ""),
        "repo": str(form.get("repo") or ""),
        "review_mode": str(form.get("review_mode") or "strict"),
        "strategy": str(form.get("strategy") or "auto"),
        "max_turns": str(form.get("max_turns") or ""),
        "timeout": str(form.get("timeout") or ""),
        "research_mode": str(form.get("research_mode") or "auto"),
        "researcher": str(form.get("researcher") or "") in {"on", "true", "1"},
    }


def dashboard_data(deps: AppDeps, request: Request) -> dict:
    query = TaskQuery.from_mapping(request.query_params)
    start = time.monotonic()
    tasks = deps.index.tasks()
    rows = [
        replace(task, display_title=title) if (title := deps.runs.display_title(task.task_id)) else task
        for task in tasks
    ]
    data = dashboard_view(rows, query)
    deps.index.metrics.dashboard.append(time.monotonic()-start)
    data['health'] = deps.index.health(tasks)
    return data


def _sse_message(index: int, html: str) -> str:
    data = html.replace("\r", "").replace("\n", "")
    return f"id: {index}\nevent: factory.event\ndata: {data}\n\n"


def _last_event_id(request: Request, after: int | None) -> int:
    header_val = -1
    header = request.headers.get("last-event-id")
    if header not in (None, ""):
        try:
            header_val = int(header)
        except ValueError:
            header_val = -1
    if after is None:
        return header_val
    return max(after, header_val)
