"""NATS JetStream: FACTORY stream, retrying publish, task-scoped replay."""

from __future__ import annotations

import asyncio

import nats
import pytest
from nats.js.api import RetentionPolicy

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    SUBJECTS,
    event_json,
    make_event,
)
from orchestrator.nats_client import (
    connect_js,
    ensure_stream,
    follow_task_events,
    publish_event,
    replay_all_events,
    replay_task_events,
)


@pytest.mark.parametrize("limit", [None, 200_000])
async def test_ensure_stream_creates_factory_with_limits(nats_url: str, monkeypatch, limit):
    monkeypatch.delenv("FACTORY_STREAM_MAX_AGE_DAYS", raising=False)
    if limit is None:
        monkeypatch.delenv("FACTORY_STREAM_MAX_MSGS", raising=False)
    else:
        monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", str(limit))
    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)
        info = await js.stream_info(STREAM_NAME)
        assert info.config.retention == RetentionPolicy.LIMITS
        assert info.config.max_msgs == (STREAM_MAX_MSGS if limit is None else limit)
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


async def test_follow_does_not_drop_event_published_during_history(nats_url: str):
    from orchestrator.nats_client import follow_task_events

    nc, js = await connect_js(nats_url)
    task_id = "follow-race"
    try:
        for index in range(8):
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.task.created"],
                    {"n": index},
                ),
            )

        received: list[int] = []

        async def consume() -> None:
            async for event in follow_task_events(js, task_id, include_history=True):
                received.append(int(event["payload"]["n"]))
                if len(received) >= 20:
                    break

        async def produce() -> None:
            for index in range(8, 20):
                await publish_event(
                    js,
                    make_event(
                        task_id,
                        AGENT_BUILDER,
                        SUBJECTS["factory.agent.started"],
                        {"n": index},
                    ),
                )
                await asyncio.sleep(0.01)

        await asyncio.wait_for(asyncio.gather(consume(), produce()), timeout=10)
        assert received == list(range(20))
    finally:
        await nc.close()


async def test_publish_duplicate_event_id_is_deduped(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        event = make_event(
            "dup-task",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"n": 1},
            event_id="same-event-id",
        )
        await publish_event(js, event)
        await publish_event(js, event)
        events = await replay_task_events(js, "dup-task")
        assert len(events) == 1
    finally:
        await nc.close()


async def test_ensure_stream_warns_on_mismatch(nats_url: str, caplog, monkeypatch):
    import logging

    nc = await nats.connect(nats_url)
    try:
        js = nc.jetstream()
        await ensure_stream(js)
        original = js.stream_info

        async def mismatched(name):
            info = await original(name)
            info.config.max_msgs = 1
            return info

        monkeypatch.setattr(js, "stream_info", mismatched)
        with caplog.at_level(logging.WARNING):
            await ensure_stream(js)
        assert "mismatch" in caplog.text.lower()
    finally:
        await nc.close()


async def test_publish_uses_task_scoped_subject(nats_url: str, monkeypatch):
    nc, js = await connect_js(nats_url)
    try:
        seen: dict[str, str] = {}
        original = js.publish

        async def capture(subject, payload, **kwargs):
            seen["subject"] = subject
            return await original(subject, payload, **kwargs)

        monkeypatch.setattr(js, "publish", capture)
        event = make_event("task-1", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"tool": "Read"})
        await publish_event(js, event)
        assert seen["subject"] == "factory.task-1.tool.call"
    finally:
        await nc.close()


async def test_replay_task_events_reads_legacy_global_subject(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        event = make_event(
            "legacy-task",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"legacy": True},
        )
        await js.publish(
            "factory.task.created",
            event_json(event),
            headers={
                "Factory-Task-Id": "legacy-task",
                "Nats-Msg-Id": event["eventId"],
            },
        )
        events = await replay_task_events(js, "legacy-task")
        assert [e["eventId"] for e in events] == [event["eventId"]]
        assert events[0]["type"] == "factory.task.created"
    finally:
        await nc.close()


async def test_follow_task_events_reads_legacy_history(nats_url: str):
    from orchestrator.nats_client import follow_task_events

    nc, js = await connect_js(nats_url)
    try:
        event = make_event(
            "legacy-follow",
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"legacy": True},
        )
        await js.publish(
            "factory.task.created",
            event_json(event),
            headers={
                "Factory-Task-Id": "legacy-follow",
                "Nats-Msg-Id": event["eventId"],
            },
        )

        async def consume() -> list[dict]:
            async for candidate in follow_task_events(js, "legacy-follow", include_history=True):
                return [candidate]
            return []

        received = await asyncio.wait_for(consume(), timeout=10)
        assert [e["eventId"] for e in received] == [event["eventId"]]
    finally:
        await nc.close()


async def test_replay_task_events_isolates_nested_parallel_tasks(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        await publish_event(
            js, make_event("task-a", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {"n": 1})
        )
        await publish_event(
            js, make_event("task-b", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {"n": 1})
        )
        await publish_event(
            js, make_event("task-a", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"n": 2})
        )
        await publish_event(
            js, make_event("task-b", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"n": 2})
        )

        events_a = await replay_task_events(js, "task-a")
        events_b = await replay_task_events(js, "task-b")

        assert [e["payload"]["n"] for e in events_a] == [1, 2]
        assert [e["payload"]["n"] for e in events_b] == [1, 2]
        assert all(e["taskId"] == "task-a" for e in events_a)
        assert all(e["taskId"] == "task-b" for e in events_b)
        assert {e["eventId"] for e in events_a}.isdisjoint({e["eventId"] for e in events_b})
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


async def test_follow_replays_then_receives_live_event(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        await publish_event(
            js,
            make_event("live", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        )

        async def produce() -> None:
            await asyncio.sleep(0.3)
            await publish_event(
                js,
                make_event("live", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
            )

        async def consume() -> list:
            collected = []
            async for event in follow_task_events(js, "live", include_history=True):
                collected.append(event["type"])
                if len(collected) >= 2:
                    break
            return collected

        producer = asyncio.create_task(produce())
        types = await asyncio.wait_for(consume(), timeout=8)
        await producer
        assert types == ["factory.task.created", "factory.agent.started"]
    finally:
        await nc.close()
