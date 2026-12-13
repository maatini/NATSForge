"""EventIndex is a rebuildable projection of stream FACTORY."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.index import EventIndex
from orchestrator.nats_client import connect_js, publish_event


def fake_stream(messages=0):
    info = SimpleNamespace(created='test',state=SimpleNamespace(messages=messages, first_seq=1,last_seq=messages))
    return SimpleNamespace(stream_info=AsyncMock(return_value=info))


def test_drop_removes_task_and_bumps_revision():
    index = EventIndex()
    index.ingest(make_event("keep", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(make_event("gone", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event("gone", AGENT_ORCHESTRATOR, SUBJECTS["factory.agent.started"], {"role": "planner"})
    )
    rev = index._rev
    index.drop("gone")
    assert not index.known("gone")
    assert index.events("gone") == []
    assert index.summary("gone") is None
    assert index.known("keep")
    assert index._rev == rev + 1
    index.drop("gone")
    assert index._rev == rev + 1


async def test_rebuild_after_purge_does_not_resurrect_dropped_task(monkeypatch):
    index = EventIndex()
    gone = make_event(
        "gone", AGENT_ORCHESTRATOR, SUBJECTS["factory.command.requested"], {}
    )
    keep = make_event(
        "keep", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}
    )
    index.ingest(gone)
    index.ingest(keep)
    index.drop("gone")

    async def replay(js, **kwargs):
        # purge_task removed scoped events and matching command.requested.
        yield 1, keep

    monkeypatch.setattr("monitor.index.snapshot_rows", replay)
    await index.rebuild(fake_stream(1))
    assert not index.known("gone")
    assert index.known("keep")


def test_ingest_groups_by_task():
    index = EventIndex()
    older = make_event(
        "old",
        AGENT_ORCHESTRATOR,
        SUBJECTS["factory.task.created"],
        timestamp="2026-01-01T00:00:00+00:00",
    )
    newer = make_event(
        "new",
        AGENT_ORCHESTRATOR,
        SUBJECTS["factory.task.created"],
        timestamp="2026-01-02T00:00:00+00:00",
    )
    index.ingest(older)
    index.ingest(newer)
    index.ingest(
        make_event("old", AGENT_ORCHESTRATOR, SUBJECTS["factory.agent.started"], {"role": "planner"})
    )
    assert index.known("old")
    assert index.known("new")
    assert not index.known("missing")
    assert [e["type"] for e in index.events("old")] == [
        "factory.task.created",
        "factory.agent.started",
    ]
    assert [s.task_id for s in index.tasks()] == ["new", "old"]
    assert index.summary("old") is not None
    assert index.summary("old").event_count == 2


async def test_rebuild_loads_stream(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        await publish_event(
            js, make_event("t1", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
        )
        await publish_event(
            js, make_event("t2", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
        )
        index = EventIndex()
        await index.rebuild(js)
        assert index.known("t1")
        assert index.known("t2")
        assert {s.task_id for s in index.tasks()} == {"t1", "t2"}
    finally:
        await nc.close()


async def test_rebuild_keeps_existing_until_replay_returns(monkeypatch):
    index = EventIndex()
    index.ingest(make_event("keep-me", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_replay(js, **kwargs):
        started.set()
        await release.wait()
        yield 1, make_event("new", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})

    monkeypatch.setattr("monitor.index.snapshot_rows", slow_replay)
    task = asyncio.create_task(index.rebuild(fake_stream(1)))
    await started.wait()
    assert index.known("keep-me")
    release.set()
    await task
    assert not index.known("keep-me")


async def test_rebuild_failure_keeps_existing(monkeypatch):
    index = EventIndex()
    index.ingest(make_event("keep-me", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))

    async def boom(js, **kwargs):
        yield 1, make_event("partial", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
        raise RuntimeError("nats down")

    monkeypatch.setattr("monitor.index.snapshot_rows", boom)
    try:
        await index.rebuild(fake_stream(2))
    except RuntimeError:
        pass
    else:
        raise AssertionError("rebuild should raise")
    assert index.known("keep-me")
    assert not index.known("partial")


async def test_follow_appends(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        index = EventIndex()
        await index.rebuild(js)
        follower = asyncio.create_task(index.follow(js))
        await asyncio.sleep(0.2)
        await publish_event(
            js, make_event("live", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})
        )
        event = await asyncio.wait_for(index.wait_for_event("live", after=-1), timeout=5)
        assert event["type"] == "factory.task.created"
        assert index.summary("live").event_count == 1
        follower.cancel()
        try:
            await follower
        except asyncio.CancelledError:
            pass
    finally:
        await nc.close()


async def test_prefetched_rebuild_rejects_gaps_and_keeps_old_projection(monkeypatch):
    import pytest

    from events.schema import event_json
    from orchestrator.stream_reader import IncompleteReplay

    index = EventIndex()
    index.ingest(make_event('old', 'orchestrator', 'factory.task.created', {}))
    monkeypatch.setenv("FACTORY_REPLAY_BATCH", "2")
    js = fake_stream(3)
    js.stream_info.return_value.config = SimpleNamespace(retention="limits")
    sub = SimpleNamespace(unsubscribe=AsyncMock())
    js.delete_consumer = AsyncMock()

    async def subscribe(*args, cb, config, **kwargs):
        assert config.max_ack_pending == 2
        assert config.ack_policy == "all"
        config.name = 'rebuild'

        async def send():
            for seq in (1, 3, 4):
                await cb(SimpleNamespace(
                    data=event_json(make_event('new', 'orchestrator', 'factory.task.created', {})),
                    metadata=SimpleNamespace(sequence=SimpleNamespace(stream=seq)), ack=AsyncMock(),
                ))
        sub.producer = asyncio.create_task(send())
        return sub

    js.subscribe = subscribe
    with pytest.raises(IncompleteReplay, match='sequence'):
        await index.rebuild(js)
    assert index.known('old') and not index.known('new')
    sub.unsubscribe.assert_awaited_once()
    js.delete_consumer.assert_awaited_once()
