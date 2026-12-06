"""Localhost HTMX UI for FACTORY evidence. Read-only."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from monitor.flow import build_flow, format_duration
from monitor.index import EventIndex
from monitor.render import flow_view, role_label
from monitor.sidecars import read_sidecar
from orchestrator.nats_client import connect_js

load_dotenv()

_RETRY_SECONDS = 2.0

MONITOR_DIR = Path(__file__).resolve().parent
FACTORY_ROOT = MONITOR_DIR.parent
DEFAULT_WORKTREE_ROOT = FACTORY_ROOT / ".factory-worktrees"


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
) -> FastAPI:
    injected = index is not None
    app = FastAPI(title="NATSForge monitor", lifespan=_lifespan)
    idx = index if injected else EventIndex()
    if not injected:
        idx.nats_ok = False
    root = Path(
        worktree_root
        or os.environ.get("FACTORY_WORKTREE_ROOT", str(DEFAULT_WORKTREE_ROOT))
    )
    templates = Jinja2Templates(directory=str(MONITOR_DIR / "templates"))
    templates.env.filters["event_payload"] = lambda payload: json.dumps(
        payload or {}, indent=2, ensure_ascii=False
    )
    templates.env.globals["format_duration"] = format_duration
    templates.env.globals["role_label"] = role_label
    static_dir = MONITOR_DIR / "static"
    static_dir.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    app.state.index = idx
    app.state.injected_index = injected
    app.state.worktree_root = root
    app.state.nats_url = nats_url or os.environ.get("NATS_URL", "nats://127.0.0.1:4222")
    app.state.templates = templates

    def _ctx(**extra):
        return {"nats_ok": idx.nats_ok, **extra}

    def _event_rows(events: list[dict]) -> str:
        template = templates.get_template("partials/event_row.html")
        return "".join(template.render({"event": event}) for event in events)

    def _flow(task_id: str) -> dict:
        flow = build_flow(idx.events(task_id), worktree_root=root)
        return flow_view(flow)

    def _completed(events: list[dict]) -> bool:
        return any(event.get("type") == "factory.task.completed" for event in events)

    def _sidecars(events: list[dict]) -> dict:
        has_research = any(event.get("type") == "factory.research.published" for event in events)
        return {
            "ticket": read_sidecar("ticket", events, root),
            "plan": read_sidecar("plan", events, root),
            "research": read_sidecar("research", events, root) if has_research else None,
            "has_research": has_research,
            "run_completed": _completed(events),
        }

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(tasks=idx.tasks()),
        )

    @app.get("/partials/tasks", response_class=HTMLResponse)
    async def task_partial(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/task_table.html",
            _ctx(tasks=idx.tasks()),
        )

    @app.get("/tasks/{task_id}", response_class=HTMLResponse)
    async def task_page(request: Request, task_id: str) -> HTMLResponse:
        if not idx.known(task_id):
            return templates.TemplateResponse(
                request,
                "not_found.html",
                _ctx(),
                status_code=404,
            )
        events = idx.events(task_id)
        summary = idx.summary(task_id)
        return templates.TemplateResponse(
            request,
            "task.html",
            _ctx(
                summary=summary,
                events=events,
                view=_flow(task_id),
                task_id=task_id,
                **_sidecars(events),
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
