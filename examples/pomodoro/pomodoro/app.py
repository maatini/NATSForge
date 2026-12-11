"""FastAPI + HTMX HTTP layer for the Pomodoro timer."""

import math
import time
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from pomodoro.timer import Timer

BASE_DIR = Path(__file__).resolve().parent

PHASE_LABELS = {
    "focus": "Fokus",
    "short_break": "Kurze Pause",
    "long_break": "Lange Pause",
}

RING_RADIUS = 52
RING_CIRCUMFERENCE = 2 * math.pi * RING_RADIUS


def _entry_minutes(entry):
    if isinstance(entry, dict):
        return entry.get("minutes", 0)
    return getattr(entry, "minutes", 0)


def create_app(clock=time.monotonic):
    timer = Timer()
    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

    app = FastAPI(title="Pomodoro")
    app.mount(
        "/static",
        StaticFiles(directory=str(BASE_DIR / "static")),
        name="static",
    )

    def _view(now):
        remaining = timer.remaining_at(now)
        progress = timer.progress_at(now)
        history = [
            {"minutes": _entry_minutes(e)}
            for e in list(reversed(timer.history))[:10]
        ]
        return {
            "phase": timer.phase,
            "phase_label": PHASE_LABELS[timer.phase],
            "running": timer.running,
            "running_str": "true" if timer.running else "false",
            "remaining": remaining,
            "time_display": f"{remaining // 60:02d}:{remaining % 60:02d}",
            "round_no": timer.round,
            "completed": timer.completed,
            "progress": progress,
            "preset": timer.preset,
            "history": history,
            "ring_radius": RING_RADIUS,
            "ring_circumference": RING_CIRCUMFERENCE,
            "ring_offset": RING_CIRCUMFERENCE * (1.0 - progress),
        }

    def _render_fragment(request):
        now = clock()
        timer.tick(now)
        return templates.TemplateResponse(
            request, "partials/timer.html", _view(now)
        )

    def _render_index(request):
        now = clock()
        timer.tick(now)
        return templates.TemplateResponse(request, "index.html", _view(now))

    @app.get("/")
    def index(request: Request):
        return _render_index(request)

    @app.get("/timer")
    def get_timer(request: Request):
        return _render_fragment(request)

    @app.post("/timer/start")
    def start(request: Request):
        timer.start(clock())
        return _render_fragment(request)

    @app.post("/timer/pause")
    def pause(request: Request):
        now = clock()
        timer.tick(now)
        timer.pause(now)
        return _render_fragment(request)

    @app.post("/timer/reset")
    def reset(request: Request):
        timer.reset()
        return _render_fragment(request)

    @app.post("/timer/skip")
    def skip(request: Request):
        now = clock()
        timer.tick(now)
        timer.skip()
        return _render_fragment(request)

    @app.post("/timer/preset")
    async def preset(request: Request):
        body = await request.body()
        parsed = parse_qs(body.decode("utf-8", errors="ignore"))
        values = parsed.get("preset") or []
        name = values[0] if values else None
        now = clock()
        timer.tick(now)
        if name:
            timer.set_preset(name)
        return _render_fragment(request)

    return app
