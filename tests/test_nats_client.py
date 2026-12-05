"""NATS JetStream: FACTORY stream, retrying publish, task-scoped replay."""

from __future__ import annotations

import asyncio

import nats
from nats.js.api import RetentionPolicy

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    SUBJECTS,
    make_event,
)
from orchestrator.nats_client import (
    connect_js,
    ensure_stream,
    publish_event,
    replay_all_events,
    replay_task_events,
)


async def test_ensure_stream_creates_factory_with_limits(nats_url: str):
    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)
        info = await js.stream_info(STREAM_NAME)
        assert info.config.retention == RetentionPolicy.LIMITS
        assert info.config.max_msgs == STREAM_MAX_MSGS
        assert info.config.max_age == STREAM_MAX_AGE_SECONDS
        assert "factory.>" in (info.config.subjects or [])
        # Second call must be a no-op, not an error.
        await ensure_stream(js)
    finally:
        await nc.close()


async def test_publish_and_replay_filters_by_task_id(nats_url: str):
    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)
        keep = make_event("task-keep", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {"n": 1})
        other = make_event("task-other", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"n": 2})
        later = make_event("task-keep", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"n": 3})
        await publish_event(js, keep)
        await publish_event(js, other)
        await publish_event(js, later)
        events = await replay_task_events(js, "task-keep")
        types = [e["type"] for e in events]
        assert types == ["factory.task.created", "factory.agent.started"]
        assert all(e["taskId"] == "task-keep" for e in events)
    finally:
        await nc.close()


async def test_publish_event_retries_then_succeeds(nats_url: str, monkeypatch):
    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)
        calls = {"n": 0}
        original = js.publish

        async def flaky(subject, payload, **kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise nats.errors.Error("transient")
            return await original(subject, payload, **kwargs)

        monkeypatch.setattr(js, "publish", flaky)
        event = make_event("t", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"tool": "Read"})
        await publish_event(js, event, retries=5, retry_delay=0.01)
        events = await replay_task_events(js, "t")
        assert len(events) == 1
        assert calls["n"] == 3
    finally:
        await nc.close()


async def test_publish_event_raises_after_retries_exhausted(nats_url: str, monkeypatch):
    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)

        async def always_fail(subject, payload, **kwargs):
            raise nats.errors.Error("down")

        monkeypatch.setattr(js, "publish", always_fail)
        event = make_event("t", AGENT_BUILDER, SUBJECTS["factory.agent.finished"], {"status": "error"})
        try:
            await publish_event(js, event, retries=2, retry_delay=0.01)
            assert False, "expected publish to fail"
        except nats.errors.Error:
            pass
    finally:
        await nc.close()


async def test_replay_all_events_returns_every_task(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        await publish_event(js, make_event("t1", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
        await publish_event(js, make_event("t2", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
        events = await replay_all_events(js)
        assert [e["taskId"] for e in events] == ["t1", "t2"]
    finally:
        await nc.close()
