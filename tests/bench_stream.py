"""Opt-in, isolated JetStream load matrix: python -m pytest -s tests/bench_stream.py."""

import asyncio
import json
from statistics import quantiles
from time import perf_counter

import httpx
import pytest

from events.schema import STREAM_NAME, make_event
from monitor.app import create_app
from monitor.index import EventIndex
from orchestrator.nats_client import connect_js, publish_event, replay_task_events


def p95(samples):
    return round(1000 * quantiles(samples, n=100, method="inclusive")[94], 2)


def sample(n, per_task):
    offset = n % per_task
    kind = (
        "task.created"
        if not offset
        else "task.completed"
        if offset == per_task - 1
        else "tool.call"
    )
    return make_event(
        f"job{n // per_task}",
        "builder",
        "factory." + kind,
        {"tool": "Read", "input": "src/example.py", "n": n},
    )


@pytest.mark.parametrize(
    "tasks,total",
    [(20, 2000), (100, 20000), (500, 100000), (1000, 500000), (5000, 1000000)],
)
async def test_load(nats_url, tasks, total, monkeypatch):
    monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", str(total + 100))
    monkeypatch.setenv("FACTORY_STREAM_MAX_BYTES", str(2**31))
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "100")
    per = total // tasks
    nc, js = await connect_js(nats_url)
    try:
        publish = []
        for n in range(100):
            started = perf_counter()
            await publish_event(js, sample(n, per))
            publish.append(perf_counter() - started)
        for start in range(100, total, 200):
            await asyncio.gather(
                *(
                    publish_event(js, sample(n, per))
                    for n in range(start, min(start + 200, total))
                )
            )
        info = await js.stream_info(STREAM_NAME)
        assert info.state.messages == total
        idx = EventIndex()
        await idx.rebuild(js)
        assert (
            sum(t.event_count for t in idx.tasks()) == total
            and len(idx.tasks()) == tasks
        )
        assert len(idx._cache.events) <= 100
        async with idx.details("job0"):
            assert len(idx.events("job0")) == per
        replay, dashboard = [], []
        transport = httpx.ASGITransport(app=create_app(index=idx))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.get("/partials/tasks")
            for i in range(20):
                started = perf_counter()
                events = await replay_task_events(js, f"job{i}")
                replay.append(perf_counter() - started)
                assert len(events) == per
                started = perf_counter()
                assert (await client.get("/partials/tasks")).status_code == 200
                dashboard.append(perf_counter() - started)
        started = perf_counter()
        await publish_event(js, sample(total, per))
        await idx.synchronize(js)
        assert idx.known(f"job{tasks}")
        import sys

        peak_mib = None
        if sys.platform.startswith("linux"):
            import resource

            peak_mib = round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
            )
        print(
            json.dumps(
                dict(
                    peak_process_mib=peak_mib,
                    tasks=tasks,
                    events=total,
                    stored_bytes=info.state.bytes,
                    rebuild_s=round(idx.replay_seconds, 3),
                    publish_p95_ms=p95(publish),
                    task_p95_ms=p95(replay),
                    dashboard_p95_ms=p95(dashboard),
                    catchup_ms=round((perf_counter() - started) * 1000, 2),
                )
            ),
            flush=True,
        )
    finally:
        await nc.close()
