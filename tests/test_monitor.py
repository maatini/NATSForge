"""Monitor replays a task's evidence chain from JetStream."""

from events.schema import AGENT_BUILDER, AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.cli import format_event, collect_events
from orchestrator.nats_client import connect_js, ensure_stream, publish_event


async def test_collect_events_returns_task_chain_in_order(nats_url: str):
    nc, js = await connect_js(nats_url)
    try:
        await ensure_stream(js)
        await publish_event(
            js,
            make_event("t1", AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {"ticketPath": "x.md"}),
        )
        await publish_event(
            js,
            make_event("t1", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
        )
        await publish_event(
            js,
            make_event("other", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
        )
        events = await collect_events(js, "t1")
        assert [e["type"] for e in events] == [
            "factory.task.created",
            "factory.agent.started",
        ]
    finally:
        await nc.close()


async def test_follow_replays_then_receives_live_event(nats_url: str):
    import asyncio

    from events.schema import AGENT_BUILDER, AGENT_ORCHESTRATOR, SUBJECTS, make_event
    from orchestrator.nats_client import follow_task_events, publish_event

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


def test_format_event_includes_type_and_task():
    event = make_event("abc", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"tool": "Write"})
    line = format_event(event)
    assert "factory.tool.call" in line
    assert "abc" in line
    assert "builder" in line
    assert "Write" in line
