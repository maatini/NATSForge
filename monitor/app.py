"""Localhost HTMX UI for FACTORY evidence and sealed apply actions.

Requests are limited to trusted ``Host`` headers (loopback names, the test
client, or an explicit override) to block DNS-rebinding attacks. Ticket
sidecars are only read from a small set of allowed roots.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
from collections.abc import Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from nats.errors import Error as NATSError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from monitor.deps import AppDeps, publish_run_event
from monitor.files import (
    read_task_artifact,
)
from monitor.flow import format_duration, format_relative
from monitor.index import EventIndex
from monitor.render import render_event, role_label
from monitor.routes.apply import build_apply_router
from monitor.routes.control import build_control_router
from monitor.routes.decision import build_decision_router
from monitor.routes.tasks import build_tasks_router
from monitor.runs import RunManager
from orchestrator.nats_client import connect_js
from orchestrator.stream_reader import IncompleteReplay

logger = logging.getLogger(__name__)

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
                    await idx.synchronize(js)
                    idx.nats_ok = True
                    await idx.follow(js)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    idx.nats_ok = False
                    logger.warning("NATS disconnected: %s", exc)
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


async def _serialize_writes(request: Request):
    """Do not race project removal with a monitor launch, apply or repair."""
    if request.method == "POST":
        async with request.app.state.write_lock:
            yield
    else:
        yield


async def _load_detail(request: Request):
    task = request.path_params.get("task_id")
    if not task:
        yield
        return
    idx = request.app.state.index
    guarded = request.method == "POST" and request.url.path.endswith(
        ("/decision", "/apply", "/apply/dry-run")
    )
    try:
        if guarded:
            await idx.refresh_for_action()
        async with idx.details(task):
            if guarded and (row := idx.summary(task)) and row.incomplete:
                raise HTTPException(409, "Incomplete evidence")
            yield
    except (NATSError, TimeoutError, IncompleteReplay) as exc:
        raise HTTPException(503, "JetStream history unavailable") from exc


def create_app(  # noqa: C901 -- baseline; split in plan Phase 3B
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
    templates.env.filters["event_action_text"] = lambda event: (
        render_event(event).text if isinstance(event, dict) else ""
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
        app.mount(
            "/examples", StaticFiles(directory=str(examples_dir)), name="examples"
        )
    app.state.write_lock = asyncio.Lock()
    app.state.index = idx
    app.state.injected_index = injected
    app.state.worktree_root = root
    app.state.ticket_roots = sidecar_roots
    app.state.nats_url = nats_url or os.environ.get("NATS_URL", "nats://127.0.0.1:4222")
    app.state.templates = templates
    app.state.apply_token = secrets.token_urlsafe(16)
    app.state.command_token = secrets.token_urlsafe(16)
    app.state.control_token = secrets.token_urlsafe(16)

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
    deps = AppDeps(
        app=app,
        index=idx,
        runs=run_manager,
        templates=templates,
        root=root,
        sidecar_roots=sidecar_roots,
        nats_url=app.state.nats_url,
    )
    app.state.deps = deps
    if run_manager.publisher is None:
        run_manager.publisher = partial(publish_run_event, deps)

    for router in (
        build_tasks_router(deps),
        build_control_router(deps),
        build_decision_router(deps),
        build_apply_router(deps),
    ):
        app.include_router(router, dependencies=[Depends(_serialize_writes), Depends(_load_detail)])
    return app


# Module-level ASGI app for `uvicorn monitor.app:app` (see monitor/serve.py).
app = create_app()
