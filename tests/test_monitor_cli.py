"""Monitor CLI: replay a task's evidence chain from JetStream."""

from events.schema import AGENT_BUILDER, AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.cli import collect_events, format_event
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


def test_format_event_includes_type_and_task():
    event = make_event("abc", AGENT_BUILDER, SUBJECTS["factory.tool.call"], {"tool": "Write"})
    line = format_event(event)
    assert "factory.tool.call" in line
    assert "abc" in line
    assert "builder" in line
    assert "Write" in line
