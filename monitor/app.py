"""Localhost HTMX UI for FACTORY evidence and sealed apply actions.

Requests are limited to trusted ``Host`` headers (loopback names, the test
client, or an explicit override) to block DNS-rebinding attacks. Ticket
sidecars are only read from a small set of allowed roots.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import time
from collections.abc import Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from events.schema import (
    AGENT_HUMAN,
    AGENT_MONITOR,
    AGENT_ORCHESTRATOR,
    SUBJECTS,
    make_event,
)
from monitor.dashboard import TaskQuery, dashboard_view
from monitor.files import (
    changed_file_views,
    read_task_artifact,
    receipt_path,
    task_repo,
    task_worktree,
)
from monitor.flow import build_flow, format_duration, format_relative
from monitor.human import (
    DECISIONS,
    decision_for,
    latest_decision,
    latest_request,
    validate_reason,
)
from monitor.index import EventIndex
from monitor.render import flow_view, role_label
from monitor.runs import RunManager, RunRequestError
from monitor.sidecars import read_sidecar
from orchestrator.apply import ApplyError, HumanApproval, apply_changes, load_receipt
from orchestrator.nats_client import connect_js, publish_event, purge_task

load_dotenv()

_RETRY_SECONDS = 2.0

MONITOR_DIR = Path(__file__).resolve().parent
FACTORY_ROOT = MONITOR_DIR.parent
DEFAULT_WORKTREE_ROOT = FACTORY_ROOT / ".factory-worktrees"
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]", "testserver")


def _default_ticket_roots(worktree_root: Path) -> list[Path]:
    """Worktree tickets plus example tickets, plus FACTORY_TICKET_ROOTS."""
    roots = [worktree_root, FACTORY_ROOT / "examples"]
    raw = os.environ.get("FACTORY_TICKET_ROOTS", "")
    for entry in raw.split(os.pathsep):
        entry = entry.strip()
        if not entry:
            continue
        try:
            candidate = Path(entry).expanduser().resolve()
        except OSError:
            continue
        if candidate.is_dir():
            roots.append(candidate)
    return roots


def _allowed_hosts(override: Sequence[str] | None) -> list[str]:
    """Explicit override, else FACTORY_ALLOWED_HOSTS, else the loopback defaults."""
    if override is not None:
        return [host for host in override if host]
    raw = os.environ.get("FACTORY_ALLOWED_HOSTS", "")
    hosts = [entry.strip() for entry in raw.split(",") if entry.strip()]
    return hosts or list(DEFAULT_ALLOWED_HOSTS)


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


@asynccontextmanager
async def _lifespan(app: FastAPI):
    idx: EventIndex = app.state.index
    tasks: list[asyncio.Task] = []
    if not app.state.injected_index:

        async def _run() -> None:
            while True:
                nc = None
                try:
                    nc, js = await connect_js(app.state.nats_url)
                    await idx.rebuild(js)
                    idx.nats_ok = True
                    await idx.follow(js)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    idx.nats_ok = False
                    print(f"NATS disconnected: {exc}", file=sys.stderr)
                finally:
                    if nc is not None:
                        try:
                            await nc.close()
                        except Exception:
                            pass
                await asyncio.sleep(_RETRY_SECONDS)

        tasks.append(asyncio.create_task(_run()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


def create_app(
    *,
    nats_url: str | None = None,
    worktree_root: Path | None = None,
    index: EventIndex | None = None,
    runs: RunManager | None = None,
    repo_extra: str | None = None,
    launcher: str | None = None,
    ticket_roots: Sequence[Path] | None = None,
    allowed_hosts: Sequence[str] | None = None,
) -> FastAPI:
    injected = index is not None
    app = FastAPI(title="NATSForge monitor", lifespan=_lifespan)
    idx: EventIndex = index if index is not None else EventIndex()
    if not injected:
        idx.nats_ok = False
    root = Path(
        worktree_root
        or os.environ.get("FACTORY_WORKTREE_ROOT", str(DEFAULT_WORKTREE_ROOT))
    )
    sidecar_roots = (
        list(ticket_roots) if ticket_roots is not None else _default_ticket_roots(root)
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=_allowed_hosts(allowed_hosts),
        www_redirect=False,
    )
    templates = Jinja2Templates(directory=str(MONITOR_DIR / "templates"))
    templates.env.filters["event_payload"] = lambda payload: json.dumps(
        payload or {}, indent=2, ensure_ascii=False
    )
    templates.env.globals["format_duration"] = format_duration
    templates.env.globals["relative_time"] = format_relative
    templates.env.globals["role_label"] = role_label
    templates.env.globals["artifact_text"] = lambda raw: read_task_artifact(root, raw)
    static_dir = MONITOR_DIR / "static"
    static_dir.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    examples_dir = FACTORY_ROOT / "examples"
    if examples_dir.is_dir():
        app.mount("/examples", StaticFiles(directory=str(examples_dir)), name="examples")
    app.state.index = idx
    app.state.injected_index = injected
    app.state.worktree_root = root
    app.state.ticket_roots = sidecar_roots
    app.state.nats_url = nats_url or os.environ.get("NATS_URL", "nats://127.0.0.1:4222")
    app.state.templates = templates
    app.state.apply_token = secrets.token_urlsafe(16)
    app.state.command_token = secrets.token_urlsafe(16)
    app.state.control_token = secrets.token_urlsafe(16)

    _control_subjects = {
        SUBJECTS["factory.task.cancelled"],
        SUBJECTS["factory.task.paused"],
        SUBJECTS["factory.task.resumed"],
    }
    _human_subjects = {SUBJECTS["factory.human.decision"]}

    async def _publish_run_event(task_id: str, subject: str, payload: dict) -> None:
        if subject in _control_subjects:
            agent = AGENT_MONITOR
        elif subject in _human_subjects:
            agent = AGENT_HUMAN
        else:
            agent = AGENT_ORCHESTRATOR
        nc, js = await connect_js(app.state.nats_url)
        try:
            await publish_event(js, make_event(task_id, agent, subject, payload))
        finally:
            await nc.close()

    run_manager = runs or RunManager(
        factory_root=FACTORY_ROOT,
        worktree_root=root,
        nats_url=app.state.nats_url,
        repo_extra=repo_extra
        if repo_extra is not None
        else os.environ.get("FACTORY_UI_REPOS"),
        launcher=launcher
        if launcher is not None
        else os.environ.get("FACTORY_RUN_LAUNCHER", "subprocess"),
    )
    if run_manager.publisher is None:
        run_manager.publisher = _publish_run_event
    app.state.runs = run_manager

    def _ctx(**extra):
        return {
            "nats_ok": idx.nats_ok,
            "repos": run_manager.repos(),
            "command_token": app.state.command_token,
            "control_token": app.state.control_token,
            "now_clock": time.strftime("%H:%M:%S", time.localtime()),
            **extra,
        }

    def _examples() -> list[dict]:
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

    def _repair_ids(tasks) -> dict[str, bool]:
        """Tasks the list may offer a repair action for (known, finished)."""
        result: dict[str, bool] = {}
        for task in tasks or []:
            handle = run_manager.get(task.task_id)
            result[task.task_id] = bool(
                handle is not None
                and not handle.active
                and handle.ticket_path.is_file()
            )
        return result

    def _can_delete(task_id: str) -> bool:
        """Settled runs only: a live process or unfinished CLI run stays."""
        handle = run_manager.get(task_id)
        if handle is not None:
            return not handle.active
        summary = idx.summary(task_id)
        if summary is None:
            return False
        return summary.completed or summary.cancelled

    def _delete_ids(tasks) -> dict[str, bool]:
        return {task.task_id: _can_delete(task.task_id) for task in tasks or []}

    def _event_rows(events: list[dict]) -> str:
        template = templates.get_template("partials/event_row.html")
        return "".join(template.render({"event": event}) for event in events)

    def _flow(task_id: str) -> dict:
        flow = build_flow(idx.events(task_id), worktree_root=root)
        return flow_view(flow, now=datetime.now(timezone.utc))

    def _completed(events: list[dict]) -> bool:
        return any(event.get("type") == "factory.task.completed" for event in events)

    def _sidecars(events: list[dict]) -> dict:
        has_research = any(event.get("type") == "factory.research.published" for event in events)
        return {
            "ticket": read_sidecar("ticket", events, root, ticket_roots=sidecar_roots),
            "plan": read_sidecar("plan", events, root),
            "research": read_sidecar("research", events, root) if has_research else None,
            "has_research": has_research,
            "run_completed": _completed(events),
        }

    def _apply_block_reason(
        summary,
        *,
        worktree: Path | None,
        repo: Path | None,
        receipt_exists: bool,
    ) -> str:
        if summary is None:
            return "No task summary available."
        if not summary.completed:
            return "Apply is available after the run completes."
        if summary.review == "needs_human":
            if summary.human == "missing":
                return "Waiting for a human decision on the reviewer's request."
            if summary.human != "approved":
                return "A human rejected this run; apply stays blocked."
        if not summary.merge_allowed:
            return f"Apply is blocked until gate and review both pass (gate {summary.gate}, review {summary.review})."
        if worktree is None:
            return "The recorded worktree is not available under the configured worktree root."
        if repo is None:
            return "The recorded target repo is missing from the run context."
        if not receipt_exists:
            return "The sealed receipt for this run was not found."
        return ""

    def _human_view(
        task_id: str,
        *,
        notice: str = "",
        notice_tone: str = "muted",
        reason_value: str = "",
    ) -> dict:
        events = idx.events(task_id)
        summary = idx.summary(task_id)
        request = latest_request(events)
        decision = decision_for(request, latest_decision(events))
        if request is None:
            return {"human": None, "human_notice": notice, "human_notice_tone": notice_tone}
        can_decide = bool(
            summary is not None
            and summary.review == "needs_human"
            and decision is None
        )
        worktree = task_worktree(root, events)
        repo = task_repo(events)
        file_count = len(changed_file_views(worktree)) if worktree is not None else 0
        changeset_short = ""
        try:
            changeset_short = str(
                load_receipt(receipt_path(root, task_id)).changeset_hash or ""
            )[:12]
        except (ApplyError, OSError, ValueError):
            changeset_short = ""
        return {
            "human": {
                "request": request,
                "decision": decision,
                "can_decide": can_decide,
                "awaiting": can_decide,
                "summary_human": summary.human if summary else "missing",
                "file_count": file_count,
                "repo_label": Path(repo).name if repo else "",
                "changeset_short": changeset_short,
            },
            "human_notice": notice,
            "human_notice_tone": notice_tone,
            "human_reason_value": reason_value,
        }

    def _changes_view(task_id: str) -> dict:
        events = idx.events(task_id)
        summary = idx.summary(task_id)
        worktree = task_worktree(root, events)
        repo = task_repo(events)
        receipt_file = receipt_path(root, task_id)
        receipt_exists = receipt_file.is_file()
        files = changed_file_views(worktree) if worktree is not None else []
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
        reason = binding_error or _apply_block_reason(
            summary,
            worktree=worktree,
            repo=repo,
            receipt_exists=receipt_exists,
        )
        available = summary is not None and summary.merge_allowed and reason == ""
        changeset_short = ""
        receipt_target_ok = False
        if receipt_exists:
            try:
                loaded = load_receipt(receipt_file)
                changeset_short = str(loaded.changeset_hash or "")[:12]
                receipt_target_ok = bool(
                    repo is not None
                    and Path(loaded.target).resolve() == Path(repo).resolve()
                )
            except (ApplyError, OSError, ValueError):
                changeset_short = ""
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
                "ok": receipt_exists,
                "detail": f"changeset {changeset_short}" if changeset_short else ("sealed" if receipt_exists else "missing"),
            },
            {
                "label": "Worktree available",
                "ok": worktree is not None,
                "detail": str(worktree) if worktree else "not recorded",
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
                    "ok": human_v == "approved" and not binding_error,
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
            "reason": reason,
            "files": files,
            "file_count": len(files),
            "apply_token": app.state.apply_token,
        }

    async def _execute_apply(
        task_id: str, *, dry_run: bool
    ) -> tuple[dict, str, str, str]:
        """Run receipt-bound apply and return view + result fields."""
        events = idx.events(task_id)
        worktree = task_worktree(root, events)
        repo = task_repo(events)
        receipt_file = receipt_path(root, task_id)
        view = _changes_view(task_id)
        if not view["available"]:
            return view, f"Cannot apply: {view['reason']}", "fail", ""
        # _apply_block_reason() rejects missing worktree/repo before availability.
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

    def _token_matches(form, token: str) -> bool:
        supplied = str(form.get("token") or "")
        return secrets.compare_digest(supplied, token)

    def _run_view(
        task_id: str,
        *,
        completed: bool = False,
        notice: str = "",
        notice_tone: str = "muted",
    ) -> dict:
        handle = run_manager.get(task_id)
        if handle is None:
            return {"run": None}
        can_repair = not handle.active and handle.ticket_path.is_file()
        return {
            "run": {
                "task_id": handle.task_id,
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
                "tail": run_manager.tail(task_id),
            }
        }

    def _next_action(task_id: str, changes: dict) -> dict | None:
        """One primary next step for the operator, derived from evidence."""
        summary = idx.summary(task_id)
        if summary is None:
            return None
        run = _run_view(task_id, completed=_completed(idx.events(task_id))).get("run")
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
        if run and run.get("active"):
            if run.get("queued"):
                text = "Queued — waiting for the worker to pick up the run."
            else:
                text = f"Running in stage {summary.stage}"
                duration_label = format_duration(summary.duration_s)
                if duration_label:
                    text += f" · {duration_label} elapsed"
                progress = summary.progress
                if progress.get("stale"):
                    text += (
                        f" · no new events for {progress['idle_duration']}"
                        " — agent may be thinking or stuck"
                    )
                text += "."
            return {
                "tone": "run",
                "text": text,
                "links": [
                    {"href": "#flow", "label": "View flow", "primary": True},
                    {"href": "#run-console", "label": "Console", "primary": False},
                ],
            }
        if summary.merge_allowed and changes.get("available"):
            return {
                "tone": "ok",
                "text": "Ready to apply — gate and review passed and the receipt is sealed.",
                "links": [{"href": "#changes", "label": "Review & apply", "primary": True}],
            }
        if summary.merge_allowed:
            return {
                "tone": "run",
                "text": f"Merge allowed, but apply is not available yet: {changes.get('reason') or 'see Changes & apply'}.",
                "links": [{"href": "#changes", "label": "Open Changes & apply", "primary": True}],
            }
        if summary.completed or summary.cancelled:
            if summary.gate != "passed":
                blocked = f"gate {summary.gate}"
            elif summary.review != "passed":
                blocked = f"review {summary.review}"
            else:
                blocked = "blocked"
            links = [{"href": "#flow", "label": "See flow result", "primary": True}]
            if run and run.get("can_repair"):
                links = [{"href": "#run-console", "label": "Repair as new run", "primary": True}]
            verb = "Cancelled" if summary.cancelled else "Run finished"
            return {
                "tone": "fail",
                "text": f"{verb} blocked ({blocked}). Repair it as a new run with a reason, or inspect the flow.",
                "links": links,
            }
        return {
            "tone": "run",
            "text": "Starting — events will appear in the flow below.",
            "links": [{"href": "#flow", "label": "View flow", "primary": True}],
        }

    def _console(
        request: Request,
        task_id: str,
        *,
        notice: str = "",
        notice_tone: str = "muted",
        status_code: int = 200,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/run_console.html",
            _ctx(
                task_id=task_id,
                notice=notice,
                notice_tone=notice_tone,
                **_run_view(
                    task_id,
                    completed=_completed(idx.events(task_id)),
                    notice=notice,
                    notice_tone=notice_tone,
                ),
            ),
            status_code=status_code,
        )

    def _run_form(form) -> dict:
        return {
            "ticket": str(form.get("ticket") or ""),
            "name": str(form.get("name") or ""),
            "repo": str(form.get("repo") or ""),
            "review_mode": str(form.get("review_mode") or "strict"),
            "strategy": str(form.get("strategy") or "auto"),
            "max_turns": str(form.get("max_turns") or ""),
            "timeout": str(form.get("timeout") or ""),
            "research_mode": str(form.get("research_mode") or "auto"),
            "researcher": str(form.get("researcher") or "") in {"on", "true", "1"},
            "create_repo": str(form.get("create_repo") or "") in {"on", "true", "1"},
            "new_repo": str(form.get("new_repo") or ""),
        }

    def _dashboard(request: Request) -> dict:
        query = TaskQuery.from_mapping(request.query_params)
        return dashboard_view(idx.tasks(), query)

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        dashboard = _dashboard(request)
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(
                dashboard=dashboard,
                run_form=None,
                run_error=None,
                examples=_examples(),
                repair_ids=_repair_ids(dashboard.get("tasks")),
                delete_ids=_delete_ids(dashboard.get("tasks")),
            ),
        )

    @app.post("/tasks")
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
            dashboard = _dashboard(request)
            return templates.TemplateResponse(
                request,
                "index.html",
                _ctx(
                    dashboard=dashboard,
                    run_form=submitted,
                    run_error=str(exc),
                    examples=_examples(),
                    repair_ids=_repair_ids(dashboard.get("tasks")),
                    delete_ids=_delete_ids(dashboard.get("tasks")),
                ),
                status_code=400,
            )
        return RedirectResponse(url=f"/tasks/{handle.task_id}", status_code=303)

    @app.get("/partials/tasks", response_class=HTMLResponse)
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

    @app.get("/tasks/{task_id}", response_class=HTMLResponse)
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

    @app.get("/tasks/{task_id}/flow", response_class=HTMLResponse)
    async def task_flow(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/flow.html",
            _ctx(view=_flow(task_id), task_id=task_id),
        )

    @app.get("/tasks/{task_id}/summary", response_class=HTMLResponse)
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

    @app.get("/tasks/{task_id}/sources", response_class=HTMLResponse)
    async def task_sources(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/sources.html",
            _ctx(task_id=task_id, **_sidecars(idx.events(task_id))),
        )

    @app.get("/tasks/{task_id}/events", response_class=HTMLResponse)
    async def task_events(task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return HTMLResponse(_event_rows(idx.events(task_id)))

    @app.get("/tasks/{task_id}/console", response_class=HTMLResponse)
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

    @app.post("/tasks/{task_id}/cancel", response_class=HTMLResponse)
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

    @app.post("/tasks/{task_id}/pause", response_class=HTMLResponse)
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

    @app.post("/tasks/{task_id}/resume", response_class=HTMLResponse)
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

    @app.post("/tasks/{task_id}/repair")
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

    @app.post("/tasks/{task_id}/delete")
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

    @app.post("/tasks/{task_id}/decision", response_class=HTMLResponse)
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
        if summary is None or summary.review != "needs_human" or review_request is None:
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
        existing = decision_for(review_request, latest_decision(events))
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
        receipt_file = receipt_path(root, task_id)
        try:
            receipt = load_receipt(receipt_file)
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
                "reviewEventId": review_request.event_id,
                "changesetHash": receipt.changeset_hash,
                "source": "monitor",
            },
        )
        return Response(status_code=204, headers={"HX-Refresh": "true"})

    @app.get("/tasks/{task_id}/changes", response_class=HTMLResponse)
    async def task_changes(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return HTMLResponse("not found", status_code=404)
        return templates.TemplateResponse(
            request,
            "partials/changes.html",
            _ctx(**_changes_view(task_id), task_id=task_id),
        )

    @app.post("/tasks/{task_id}/apply", response_class=HTMLResponse)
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

    @app.post("/tasks/{task_id}/apply/dry-run", response_class=HTMLResponse)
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

    @app.get("/tasks/{task_id}/events/live")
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

    return app


app = create_app()
