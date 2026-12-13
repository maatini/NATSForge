"""Opt-in, isolated JetStream load matrix: mise run bench:stream."""

import asyncio
import json
import sys
from statistics import quantiles
from time import perf_counter

import httpx
import pytest

from events.schema import (
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_BYTES,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    make_event,
)
from monitor.app import create_app
from monitor.index import EventIndex
from orchestrator.nats_client import connect_js, publish_event, replay_task_events

TASKS_PER_DAY = 60
BURST = 1.25
SIZES = {"small": 256, "typical": 4096, "large": 128 * 1024}
MIX = ["small"] * 5 + ["typical"] * 4 + ["large"]


def retention(*, tasks, events, stored_bytes):
    """Project steady-state reach under production defaults, never test overrides."""
    messages = events * TASKS_PER_DAY / tasks
    size = stored_bytes * TASKS_PER_DAY / tasks
    age = STREAM_MAX_AGE_SECONDS / 86400
    by_count, by_size = STREAM_MAX_MSGS / messages, STREAM_MAX_BYTES / size
    capacity = min(by_count, by_size)
    return dict(
        daily_messages=messages,
        daily_bytes=size,
        message_days=round(by_count, 2),
        byte_days=round(by_size, 2),
        days=round(min(age, capacity), 2),
        burst_days=round(min(age, capacity / BURST), 2),
    )


def peak_mib():
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        import resource

        unit = 1024**2 if sys.platform == "darwin" else 1024
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / unit, 1)
    return None


def p95(samples):
    return round(1000 * quantiles(samples, n=100, method="inclusive")[94], 3)


def sample(n, per_task, profile=None):
    task, offset = divmod(n, per_task)
    if profile and offset % 10 == 8:
        size = SIZES[MIX[task % 10] if profile == "mixed" else profile]
        return make_event(
            f"job{task}", "builder", "factory.agent.finished",
            {"role": "builder", "status": "ok", "output": "x" * size},
        )
    kind = (
        "task.created"
        if not offset
        else "task.completed"
        if offset == per_task - 1
        else "tool.call"
    )
    return make_event(
        f"job{task}",
        "builder",
        "factory." + kind,
        {"tool": "Read", "input": "src/example.py", "n": n},
    )


def settings(monkeypatch, total):
    monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", str(total + 100))
    monkeypatch.setenv("FACTORY_STREAM_MAX_BYTES", str(STREAM_MAX_BYTES))
    monkeypatch.setenv("FACTORY_STREAM_MAX_AGE_DAYS", "30")
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "100")
    monkeypatch.setenv("FACTORY_MONITOR_HISTORY_PAGE_SIZE", "50")
    monkeypatch.setenv("FACTORY_REPLAY_BATCH", "256")


async def fill(js, total, per, profile):
    publish = []

    async def parallel(start, stop):
        await asyncio.gather(*(
            publish_event(js, sample(n, per, profile))
            for n in range(start, stop)
        ))

    # Spread the 100 timed publishes across ten tasks for the mixed profile.
    groups, width, timed = (10, per, 10) if profile else (1, 100, 100)
    for group in range(groups):
        start = group * width
        for n in range(start, start + timed):
            started = perf_counter()
            await publish_event(js, sample(n, per, profile))
            publish.append(perf_counter() - started)
        if timed < width:
            await parallel(start + timed, start + width)
    for start in range(groups * width, total, 200):
        await parallel(start, min(start + 200, total))
    return p95(publish)


async def responses(js, idx, per):
    replay, warm, dashboard = [], [], []
    transport = httpx.ASGITransport(app=create_app(index=idx))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        await client.get("/partials/tasks")
        for i in range(20):
            task = f"job{i}"
            started = perf_counter()
            events = await replay_task_events(js, task)
            replay.append(perf_counter() - started)
            assert len(events) == per
            async with idx.details(task):
                assert idx.events(task) == events
            started = perf_counter()
            async with idx.details(task):
                rows = idx.events(task)
            warm.append(perf_counter() - started)
            assert rows == events
            started = perf_counter()
            assert (await client.get("/partials/tasks")).status_code == 200
            dashboard.append(perf_counter() - started)
    return dict(
        task_p95_ms=p95(replay),
        warm_p95_ms=p95(warm),
        dashboard_p95_ms=p95(dashboard),
    )


async def reconnect(nats_url, idx, total, per, profile):
    writer, source = await connect_js(nats_url)
    try:
        # The monitor is offline throughout this entire task.
        await asyncio.gather(*(
            publish_event(source, sample(n, per, profile))
            for n in range(total, total + per)
        ))
    finally:
        await writer.close()

    started = perf_counter()
    nc, js = await connect_js(nats_url)
    try:
        connected = perf_counter()
        await idx.synchronize(js)
        caught_up = perf_counter()
        task = f"job{total // per}"
        assert len(idx.events(task)) == per
        assert idx.events(task) == await replay_task_events(js, task)
        metrics = dict(
            reconnect_ms=round((connected - started) * 1000, 3),
            catchup_ms=round((caught_up - connected) * 1000, 3),
            peak_process_mib=peak_mib(),
        )
        # The second index exists only for verification, outside the timed interval.
        fresh = EventIndex()
        await fresh.rebuild(js)
        assert fresh.tasks() == idx.tasks()
        assert fresh.events(task) == idx.events(task)
        return metrics
    finally:
        await nc.close()


async def measure(nats_url, tasks, total, profile=None):
    per = total // tasks
    nc, js = await connect_js(nats_url)
    try:
        publish = await fill(js, total, per, profile)
        info = await js.stream_info(STREAM_NAME)
        assert info.state.messages == total
        idx = EventIndex()
        await idx.rebuild(js)
        assert sum(t.event_count for t in idx.tasks()) == total and len(idx.tasks()) == tasks
        assert len(idx._cache.events) <= 100
        metrics = dict(
            tasks=tasks,
            events=total,
            stored_bytes=info.state.bytes,
            rebuild_s=round(idx.replay_seconds, 3),
            publish_p95_ms=publish,
            **await responses(js, idx, per),
            **retention(tasks=tasks, events=total, stored_bytes=info.state.bytes),
        )
        if profile is None:
            started = perf_counter()
            await publish_event(js, sample(total, per))
            await idx.synchronize(js)
            assert idx.known(f"job{tasks}")
            metrics["catchup_ms"] = round((perf_counter() - started) * 1000, 3)
            metrics["peak_process_mib"] = peak_mib()
    finally:
        await nc.close()
    if profile:
        metrics.update(await reconnect(nats_url, idx, total, per, profile))
    return metrics


@pytest.mark.parametrize(
    "tasks,total",
    [(20, 2000), (100, 20000), (500, 100000), (1000, 500000), (5000, 1000000)],
)
async def test_load(nats_url, tasks, total, monkeypatch):
    settings(monkeypatch, total)
    print(json.dumps(await measure(nats_url, tasks, total)), flush=True)


@pytest.mark.parametrize("repeat", [1, 2])
@pytest.mark.parametrize("profile", [*SIZES, "mixed"])
async def test_payload(nats_url, monkeypatch, profile, repeat):
    settings(monkeypatch, 12_000)
    metrics = await measure(nats_url, 120, 12_000, profile)
    print(json.dumps(dict(profile=profile, repeat=repeat, **metrics)), flush=True)
