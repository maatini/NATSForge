"""Bounded replay, retention and monitor hot paths."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

import monitor.cache as index_mod
from events.schema import STREAM_NAME, event_json, make_event
from monitor.app import create_app
from monitor.dashboard import task_status
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view
from orchestrator import nats_client as bus
from tests.monitor_events import seal_events


def event(task="a", kind="task.created"):
    return make_event(task, "orchestrator", "factory." + kind, {})


def awaiting_events(task="a"):
    return seal_events([
        event(task),
        event(task, "gate.passed"),
        event(task, "review.needs_human"),
        event(task, "task.completed"),
    ])


def message(seq, item):
    return NS(data=event_json(item), metadata=NS(sequence=NS(stream=seq)))


def fake_bus(count, last, batches):
    state = NS(
        first_seq=1,
        last_seq=last,
        messages=count,
        subjects={"factory.a.task.created": count},
    )
    sub = NS(fetch=AsyncMock(side_effect=batches), unsubscribe=AsyncMock())

    async def subscribe(*a, config, **kw):
        config.name = "temporary"
        return sub

    return NS(
        stream_info=AsyncMock(return_value=NS(state=state)),
        pull_subscribe=AsyncMock(side_effect=subscribe),
        delete_consumer=AsyncMock(),
    ), sub


async def test_exact_snapshot_sparse_partial_batches(monkeypatch):
    monkeypatch.setenv("FACTORY_REPLAY_BATCH", "2")
    rows = [event(), event(), event()]
    js, sub = fake_bus(
        3, 10, [[message(1, rows[0])], [message(4, rows[1]), message(9, rows[2])]]
    )
    assert await bus.replay_task_events(js, "a") == rows
    assert [c.args[0] for c in sub.fetch.await_args_list] == [2, 2]
    sub.unsubscribe.assert_awaited_once()
    js.delete_consumer.assert_awaited_once()


@pytest.mark.parametrize(
    "bad", [TimeoutError(), [], [message(11, event())], [message(1, event())]]
)
async def test_snapshot_fails_closed_on_timeout_or_sequence_change(bad):
    js, sub = fake_bus(2, 10, [[message(1, event())], bad])
    with pytest.raises(RuntimeError, match="incomplete"):
        await bus.replay_all_events(js)
    sub.unsubscribe.assert_awaited_once()


async def test_empty_snapshot_needs_no_consumer():
    js, _ = fake_bus(0, 0, [])
    assert await bus.replay_task_events(js, "a", include_legacy=False) == []
    js.pull_subscribe.assert_not_awaited()


async def test_stream_overrides_and_invalid_limits(monkeypatch):
    from nats.js.errors import NotFoundError

    js = NS(stream_info=AsyncMock(side_effect=NotFoundError()), add_stream=AsyncMock())
    monkeypatch.setenv("FACTORY_STREAM_MAX_AGE_DAYS", "17")
    monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", "20000")
    monkeypatch.setenv("FACTORY_STREAM_MAX_BYTES", "20000000")
    await bus.ensure_stream(js)
    cfg = js.add_stream.await_args.args[0]
    assert (cfg.max_age, cfg.max_msgs, cfg.max_bytes) == (17 * 86400, 20000, 20000000)
    for value in ("0", "-1", "none"):
        monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", value)
        with pytest.raises(ValueError, match="FACTORY_STREAM_MAX_MSGS"):
            await bus.ensure_stream(js)


def test_incremental_summary_cache(monkeypatch):
    spy = Mock(wraps=index_mod.summarize)
    monkeypatch.setattr(index_mod, "summarize", spy)
    idx = EventIndex()
    idx.ingest(event())
    idx.ingest(event("b"))
    idx.tasks()
    idx.tasks()
    idx.summary("a")
    assert spy.call_count == 2
    idx.ingest(event("a", "task.completed"))
    assert idx.summary("a").event_count == 2
    idx.tasks()
    assert spy.call_count == 3
    idx.drop("b")
    assert [s.task_id for s in idx.tasks()] == ["a"]


def test_paged_history_retains_scope_and_totals(monkeypatch):
    monkeypatch.setenv("FACTORY_MONITOR_HISTORY_PAGE_SIZE", "2")
    idx = EventIndex()
    for n in range(5):
        idx.ingest(event(f"job{n}"))
        idx.ingest(event(f"job{n}", "task.cancelled"))
    client = TestClient(create_app(index=idx))
    html = client.get("/?status=cancelled&q=job&page=2").text
    assert html.count('class="open-run"') == 2
    assert "Page 2 of 3" in html and "page=3" in html and "q=job" in html
    assert 'data-number="5"' in html
    assert "Page 3 of 3" in client.get("/partials/tasks?page=9000").text
    assert "Page 1 of 3" in client.get("/?page=oops").text


async def test_race_resume_and_deletion(nats_url):
    import asyncio
    from contextlib import suppress

    nc, js = await bus.connect_js(nats_url)
    try:
        idx = EventIndex()
        await bus.publish_event(js, event())
        await idx.rebuild(js)
        await bus.publish_event(js, event("a", "tool.call"))
        pump = asyncio.create_task(idx.follow(js))
        try:
            await asyncio.wait_for(idx.wait_for_event("a", 0), 2)
        finally:
            pump.cancel()
            with suppress(asyncio.CancelledError):
                await pump
        await bus.publish_event(js, event("b"))
        await idx.synchronize(js)
        await idx.synchronize(js)
        assert len(idx.events("a")) == 2 and len(idx.events("b")) == 1
        await js.delete_msg(STREAM_NAME, 2)
        await idx.synchronize(js)
        assert len(idx.events("a")) == 1
        await js.purge_stream(STREAM_NAME)
        await idx.synchronize(js)
        assert not idx.tasks()
    finally:
        await nc.close()


async def test_bounded_cold_reload_and_retention(nats_url, monkeypatch):
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "1")
    nc, js = await bus.connect_js(nats_url)
    try:
        for task in ("a", "b", "c"):
            events = awaiting_events(task) if task == "c" else [event(task), event(task, "task.completed")]
            for item in events:
                await bus.publish_event(js, item)
        idx = EventIndex()
        await idx.rebuild(js)
        assert len(idx.tasks()) == 3 and idx.summary("a").completed
        assert idx.events("c") and len(idx._cache.events) == 2
        async with idx.details("a"):
            assert len(idx.events("a")) == 2
        assert len(idx._cache.events) == 2
        await js.delete_msg(STREAM_NAME, 1)
        await idx.synchronize(js)
        assert idx.summary("a").incomplete
        assert not idx.summary("a").merge_allowed
    finally:
        await nc.close()


@pytest.mark.parametrize("case", ["output", "failed", "approved"])
async def test_monitor_decision_after_eviction_reconnect_and_replay(nats_url, monkeypatch, case):
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "1")
    if case == "approved":
        rows = awaiting_events()
        seal = rows[-2]["payload"]
        rows.append(make_event("a", "human", "factory.human.decision", {
            "decision": "approved", "reviewEventId": seal["reviewEventId"],
            "changesetHash": seal["changesetHash"],
        }))
    else:
        rows = [
            event(),
            make_event("a", "orchestrator", "factory.triage.decided",
                       {"outcome": "run", "strategyId": "test-only"}),
            make_event("a", "orchestrator", "factory.task.completed", {
                "strategyId": "test-only", "gate": "rejected", "review": "missing",
                "reason": "tester timeout" if case == "failed" else "",
                "outputArtifacts": [{"role": role, "path": role, "sha256": "a" * 64}
                                    for role in ("tester", "tester-lock")] if case == "output" else [],
            }),
        ]
    idx = EventIndex()

    async def projection():
        async with idx.details("a"):
            assert idx.events("a") == rows
            summary = idx.summary("a")
            view = flow_view(build_flow(idx.events("a")))
            assert summary.merge_allowed == view["outcome"]["merge_allowed"] == (case == "approved")
            assert task_status(summary) == ("failed" if case == "failed" else "done")
            return summary, view["progress"], view["outcome"]

    nc, js = await bus.connect_js(nats_url)
    try:
        for item in rows:
            await bus.publish_event(js, item)
        await idx.rebuild(js)
        original = await projection()
        await bus.publish_event(js, event("b"))
        await bus.publish_event(js, event("b", "task.completed"))
        await idx.synchronize(js)
        assert not idx.events("a")
        assert await projection() == original
    finally:
        await nc.close()

    nc, js = await bus.connect_js(nats_url)
    try:
        await idx.synchronize(js)
        assert await projection() == original
        await idx.rebuild(js)
        assert await projection() == original
    finally:
        await nc.close()


async def test_seal_refuses_evicted_origin(tmp_path):
    from orchestrator.pipeline import Pipeline
    from orchestrator.stages_review import ReviewStageMixin

    p = Mock(spec=Pipeline)
    p.task_id = "stale"
    p.js, _ = fake_bus(1, 1, [[message(1, event("stale", "run.sealed"))]])
    p.state = NS(gate="passed", review="passed")
    p._apply_sealed = AsyncMock()
    assert not await ReviewStageMixin._seal_apply(p)
    assert "incomplete" in p.state.reason
    p._apply_sealed.assert_not_awaited()


async def test_rebuild_stays_bounded_and_reload_preserves_command(monkeypatch):
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "1")
    items = [
        event("a", "command.requested"),
        event(),
        event("a", "task.completed"),
        event("b"),
        event("b", "task.completed"),
    ]
    batch = [message(n, e) for n, e in enumerate(items, 1)]
    js, sub = fake_bus(5, 5, [batch, batch[1:3]])
    js.stream_info.return_value.created = "now"
    js.stream_info.return_value.state.subjects = {"factory.a.task.created": 2}
    js.get_msg = AsyncMock(return_value=NS(data=batch[0].data, seq=1))
    idx = EventIndex()
    await idx.rebuild(js)
    assert idx.events("a") == []
    async with idx.details("a"):
        assert idx.events("a") == items[:3]
    assert len(idx._cache.events) == 1
    assert idx.summary("b").event_count == 2


@pytest.mark.parametrize("limit", [None, 200_000])
async def test_retention_migration_is_explicit(monkeypatch, limit):
    from orchestrator.stream_config import migrate_limits, stream_config

    for key in ("FACTORY_STREAM_MAX_MSGS", "FACTORY_STREAM_MAX_AGE_DAYS", "FACTORY_STREAM_MAX_BYTES"):
        monkeypatch.delenv(key, raising=False)
    if limit is not None:
        monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", str(limit))
    expected = 500_000 if limit is None else limit
    cfg = stream_config().evolve(max_msgs=10000, max_age=604800, max_bytes=-1)
    js = NS(
        stream_info=AsyncMock(return_value=NS(config=cfg, state=NS(bytes=3))),
        update_stream=AsyncMock(),
    )
    planned = await migrate_limits(js, execute=False)
    assert planned["max_msgs"] == [10000, expected]
    js.update_stream.assert_not_called()
    await migrate_limits(js, execute=True)
    assert js.update_stream.await_args.kwargs["config"].max_msgs == expected
    for k in (
        "FACTORY_STREAM_MAX_MSGS",
        "FACTORY_STREAM_MAX_AGE_DAYS",
        "FACTORY_STREAM_MAX_BYTES",
    ):
        with monkeypatch.context() as m:
            m.setenv(k, "1")
            with pytest.raises(ValueError):
                await migrate_limits(js, execute=True)
    assert js.update_stream.await_count == 1


async def test_partial_live_history_does_not_authorize_decision():
    import httpx

    items = [event("a", "review.needs_human"), event("a", "task.completed")]
    js, _ = fake_bus(2, 4, [[message(3, items[0]), message(4, items[1])]])
    js.stream_info.return_value.created = "now"
    idx = EventIndex()
    await idx.rebuild(js)
    app = create_app(index=idx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        assert "Incomplete evidence" in (await client.get("/tasks/a")).text
        assert (
            await client.post(
                "/tasks/a/decision", data={"token": app.state.control_token}
            )
        ).status_code == 409


async def test_health_and_missing_seal_references(nats_url):
    nc, js = await bus.connect_js(nats_url)
    try:
        for item in seal_events([
            event(), event("a", "gate.passed"), event("a", "review.passed"), event("a", "task.completed")
        ]):
            await bus.publish_event(js, item)
        idx = EventIndex()
        await idx.synchronize(js)
        assert idx.summary("a").merge_allowed
        assert idx.health()["messages"] == 5
        assert idx.health()["lag"] == 0
        assert idx.health()["oldest"] is not None
        await js.delete_msg(STREAM_NAME, 2)
        await idx.synchronize(js)
        assert idx.summary("a").incomplete
        assert idx.health()["incomplete"] == 1
    finally:
        await nc.close()


async def test_real_migration_preserves_rows_and_metadata(nats_url, monkeypatch):
    from orchestrator.stream_config import migrate_limits

    monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", "8")
    nc, js = await bus.connect_js(nats_url)
    try:
        row = event()
        await bus.publish_event(js, row)
        old = await js.stream_info(STREAM_NAME)
        monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", "17")
        await migrate_limits(js)
        assert (await js.stream_info(STREAM_NAME)).config.max_msgs == 8
        await migrate_limits(js, execute=True)
        new = await js.stream_info(STREAM_NAME)
        assert new.config.max_msgs == 17 and old.created == new.created
        assert new.config.subjects == old.config.subjects
        assert await bus.replay_all_events(js) == [row]
    finally:
        await nc.close()


async def test_automatic_expiry_with_open_approval(nats_url, monkeypatch):
    monkeypatch.setenv("FACTORY_STREAM_MAX_MSGS", "5")
    nc, js = await bus.connect_js(nats_url)
    try:
        idx = EventIndex()
        for item in awaiting_events():
            await bus.publish_event(js, item)
        await idx.rebuild(js)
        assert idx.summary("a").awaiting_human
        await bus.publish_event(js, event("new"))
        await idx.refresh_for_action()
        assert idx.summary("a").incomplete
        assert not idx.summary("a").awaiting_human
        assert "Incomplete evidence" in TestClient(create_app(index=idx)).get("/").text
    finally:
        await nc.close()


def test_system_health_is_read_only_and_marks_unknown_metrics():
    idx = EventIndex()
    idx.ingest(event())
    client = TestClient(create_app(index=idx))
    assert "System health" in client.get("/").text
    assert "Dashboard p95" in client.get("/partials/tasks").text
    assert idx.health()["messages"] is None
    assert idx.health()["cached_events"] == 1


async def test_two_simultaneous_cold_detail_pages(nats_url, monkeypatch):
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "1")
    nc, js = await bus.connect_js(nats_url)
    try:
        idx = EventIndex()
        for task in "abc":
            await bus.publish_event(js, event(task))
            await bus.publish_event(js, event(task, "task.completed"))
        await idx.rebuild(js)
        async with idx.details("a"):
            async with idx.details("b"):
                assert len(idx.events("a")) == len(idx.events("b")) == 2
                await bus.publish_event(js, event("d"))
                await idx.synchronize(js)
                assert idx.events("d") and idx.events("a") and idx.events("b")
            assert idx.events("a") and not idx.events("b")
        assert len(idx._cache.events) == 2
    finally:
        await nc.close()


def test_memory_sample_is_optional():
    from monitor.metrics import resident_mib

    rss = resident_mib()
    assert rss is None or rss > 0
    assert "Process RSS" in TestClient(create_app(index=EventIndex())).get("/").text


@pytest.mark.parametrize("limit", ["max_msgs", "max_bytes", "max_age"])
async def test_retention_during_disconnect_blocks_partial_tasks(nats_url, monkeypatch, limit):
    """Expire four interleaved origins while the monitor is disconnected."""
    import asyncio

    def reviewed(task):
        return seal_events([
            event(task), event(task, "gate.passed"), event(task, "review.passed"),
            event(task, "task.completed"),
        ])

    # Exercise bounded prefetch during both the initial and fresh rebuild.
    monkeypatch.setenv("FACTORY_REPLAY_BATCH", "3")
    # A sealed run with its completion still held back and a complete positive control.
    pending = reviewed("pend")
    completion = pending.pop()
    hashes = bus.history_hashes(pending)
    runs = [
        [event("live"), event("live", "agent.started")],
        awaiting_events("open"),
        pending,
        reviewed("done"),
    ]
    monkeypatch.setenv("FACTORY_MONITOR_EVENT_CACHE_TASKS", "1")
    monitor, js = await bus.connect_js(nats_url)
    writer = await bus.connect(nats_url)
    source = writer.jetstream()
    try:
        # Keep the other two limits well outside this dataset. Ages are seconds
        # on the throwaway server. The operator setting accepts whole days only.
        cfg = (await js.stream_info(STREAM_NAME)).config
        cfg = cfg.evolve(max_msgs=1000, max_bytes=1_000_000, max_age=86400)
        if limit == "max_age":
            cfg = cfg.evolve(max_age=2, duplicate_window=0.1)
        await js.update_stream(config=cfg)
        for rows in runs:
            await bus.publish_event(js, rows[0])
        if limit == "max_age":
            await asyncio.sleep(1.3)
        for rows in runs:
            for item in rows[1:]:
                await bus.publish_event(js, item)
        idx = EventIndex()
        await idx.rebuild(js)
        assert not idx.summary("live").completed
        assert idx.summary("open").awaiting_human
        assert not idx.summary("pend").completed
        bus.verify_history(idx.events("pend"), hashes)
        assert idx.summary("done").merge_allowed
        await monitor.close()

        if limit == "max_age":
            async with asyncio.timeout(5):
                while (await source.stream_info(STREAM_NAME)).state.first_seq < 5:
                    await asyncio.sleep(0.025)
        else:
            state = (await source.stream_info(STREAM_NAME)).state
            cap = state.bytes if limit == "max_bytes" else state.messages
            await source.update_stream(config=cfg.evolve(**{limit: cap}))
            # Same encoded length as each of the four displaced origins.
            for task in ("new1", "new2", "new3", "new4"):
                await bus.publish_event(source, event(task))

        assert (await source.stream_info(STREAM_NAME)).state.first_seq == 5
        monitor = await bus.connect(nats_url)
        js = monitor.jetstream()
        await idx.synchronize(js)
        fresh = EventIndex()
        await fresh.rebuild(js)
        assert idx.tasks() == fresh.tasks()
        for rows in runs:
            task = rows[0]["taskId"]
            summary = idx.summary(task)
            assert summary.incomplete and not summary.merge_allowed and not summary.awaiting_human
            async with idx.details(task), fresh.details(task):
                assert idx.events(task) == fresh.events(task) == rows[1:]
        history = await bus.replay_task_events(js, completion["taskId"])
        assert not bus.completion_present(history, completion)
        with pytest.raises(ValueError, match="incomplete"):
            bus.verify_history(history, hashes)
    finally:
        await monitor.close()
        await writer.close()


def test_retention_reaches_first_limit_with_burst_reserve():
    from tests.bench_stream import retention

    # 120 tasks = two days. Size hits the limit at 16 days, or 12.8 with reserve.
    sizing = retention(tasks=120, events=12_000, stored_bytes=2**28)
    assert sizing["daily_messages"] == 6000
    assert sizing["daily_bytes"] == 2**27
    assert sizing["days"] == 16
    assert sizing["burst_days"] == 12.8
    assert retention(tasks=120, events=12_000, stored_bytes=2**20)["burst_days"] == 30
    assert retention(tasks=120, events=50_000, stored_bytes=2**25)["days"] == 20


def test_mixed_profile_measures_ten_outputs_per_task():
    from tests.bench_stream import sample

    for task, size in enumerate([256] * 5 + [4096] * 4 + [131072]):
        rows = [sample(task * 100 + offset, 100, "mixed") for offset in range(100)]
        assert rows[0]["type"] == "factory.task.created"
        assert rows[-1]["type"] == "factory.task.completed"
        outputs = [e["payload"]["output"] for e in rows if e["type"] == "factory.agent.finished"]
        assert [len(text.encode()) for text in outputs] == [size] * 10
