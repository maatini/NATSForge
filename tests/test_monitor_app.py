"""HTMX monitor UI: list, detail, fragments, HTML escaping."""

from __future__ import annotations

import inspect
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_RESEARCHER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.index import EventIndex


def _client(index: EventIndex | None = None) -> TestClient:
    return TestClient(create_app(index=index or EventIndex()))


def test_html_routes_are_async():
    app = create_app(index=EventIndex())
    wanted = {
        "/",
        "/partials/tasks",
        "/tasks/{task_id}",
        "/tasks/{task_id}/events",
    }
    found = {route.path: route.endpoint for route in app.routes if getattr(route, "path", None) in wanted}
    assert set(found) == wanted
    for path, endpoint in found.items():
        assert inspect.iscoroutinefunction(endpoint), path


def test_lifespan_closes_nc_when_rebuild_fails(monkeypatch):
    closed = threading.Event()

    class FakeNC:
        async def close(self):
            closed.set()

    async def fake_connect(url):
        return FakeNC(), object()

    async def boom(self, js):
        raise RuntimeError("replay fail")

    monkeypatch.setattr("monitor.app.connect_js", fake_connect)
    monkeypatch.setattr(EventIndex, "rebuild", boom)
    app = create_app(nats_url="nats://example:4222")
    with TestClient(app) as client:
        assert closed.wait(timeout=2)
        response = client.get("/")
        assert response.status_code == 200
        assert "NATS disconnected" in response.text


def test_nats_down_banner():
    index = EventIndex()
    index.nats_ok = False
    response = _client(index).get("/")
    assert response.status_code == 200
    assert "NATS disconnected" in response.text
    assert "No factory tasks yet." in response.text


def test_empty_list_copy():
    response = _client().get("/")
    assert response.status_code == 200
    assert "No factory tasks yet." in response.text


def test_list_shows_short_id_and_stage():
    index = EventIndex()
    task_id = "abcdef01-2345-4678-9abc-def012345678"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"})
    )
    client = _client(index)
    home = client.get("/")
    partial = client.get("/partials/tasks")
    assert home.status_code == 200
    assert partial.status_code == 200
    assert "abcdef01" in home.text
    assert "abcdef01" in partial.text
    assert "planner" in home.text


def test_detail_lists_event_types():
    index = EventIndex()
    task_id = "detail-task"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.plan.published"], {"path": "p.md"})
    )
    response = _client(index).get(f"/tasks/{task_id}")
    assert response.status_code == 200
    assert "factory.task.created" in response.text
    assert "factory.plan.published" in response.text


def test_unknown_task_404():
    response = _client().get("/tasks/does-not-exist")
    assert response.status_code == 404
    assert 'href="/"' in response.text


def test_payload_is_escaped():
    index = EventIndex()
    task_id = "xss"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.tool.call"],
            {"note": "<script>x</script>"},
        )
    )
    text = _client(index).get(f"/tasks/{task_id}").text
    assert "&lt;script&gt;" in text
    assert "<script>x</script>" not in text


def test_events_fragment():
    index = EventIndex()
    task_id = "frag"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    response = _client(index).get(f"/tasks/{task_id}/events")
    assert response.status_code == 200
    assert "factory.task.created" in response.text


def test_detail_shows_ticket_text(tmp_path: Path):
    ticket = tmp_path / "ticket.md"
    ticket.write_text("UNIQUE_TICKET_SENTENCE_ADD")
    index = EventIndex()
    task_id = "with-ticket"
    index.ingest(
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(ticket)},
        )
    )
    client = TestClient(create_app(index=index, worktree_root=tmp_path / "worktrees"))
    assert "UNIQUE_TICKET_SENTENCE_ADD" in client.get(f"/tasks/{task_id}").text


def test_detail_missing_plan_hint(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    worktree_root.mkdir()
    index = EventIndex()
    task_id = "missing-plan"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(worktree_root / "_meta" / task_id / "plan.md")},
        )
    )
    client = TestClient(create_app(index=index, worktree_root=worktree_root))
    assert "file not found" in client.get(f"/tasks/{task_id}").text


def test_research_block_omitted_without_event(tmp_path: Path):
    index = EventIndex()
    task_id = "no-research"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    assert ">Research<" not in client.get(f"/tasks/{task_id}").text
    index.ingest(
        make_event(
            task_id,
            AGENT_RESEARCHER,
            SUBJECTS["factory.research.published"],
            {"path": str(tmp_path / "missing-research.md")},
        )
    )
    page = client.get(f"/tasks/{task_id}").text
    assert ">Research<" in page
    assert "file not found" in page


def test_sse_replays_then_live():
    index = EventIndex()
    task_id = "sse-live"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = _client(index)
    with client.stream("GET", f"/tasks/{task_id}/events/live") as response:
        assert response.status_code == 200
        lines = response.iter_lines()
        body = ""
        for line in lines:
            body += line + "\n"
            if "factory.task.created" in body:
                break
        else:
            raise AssertionError("missing replayed created event")
        assert "event: factory.event" in body
        index.ingest(
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.started"],
                {"role": "planner"},
            )
        )
        for line in lines:
            body += line + "\n"
            if "factory.agent.started" in body and "id: 1" in body:
                break
        else:
            raise AssertionError("missing live event")


def test_sse_last_event_id_skips_prefix():
    index = EventIndex()
    task_id = "sse-after"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(
            task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}
        )
    )
    client = _client(index)
    with client.stream(
        "GET",
        f"/tasks/{task_id}/events/live",
        headers={"Last-Event-ID": "0"},
    ) as response:
        body = ""
        for line in response.iter_lines():
            body += line + "\n"
            if "factory.event" in body and "data:" in body:
                break
    assert "factory.agent.started" in body
    assert "factory.task.created" not in body


def test_sse_after_and_last_event_id_uses_later_cursor():
    index = EventIndex()
    task_id = "sse-max"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(
        make_event(
            task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}
        )
    )
    index.ingest(
        make_event(
            task_id, AGENT_PLANNER, SUBJECTS["factory.plan.published"], {"path": "p.md"}
        )
    )
    client = _client(index)
    with client.stream(
        "GET",
        f"/tasks/{task_id}/events/live?after=0",
        headers={"Last-Event-ID": "1"},
    ) as response:
        body = ""
        for line in response.iter_lines():
            body += line + "\n"
            if "factory.event" in body and "data:" in body:
                break
    assert "factory.plan.published" in body
    assert "factory.task.created" not in body
    assert "factory.agent.started" not in body


def test_detail_closes_sse_on_done():
    index = EventIndex()
    task_id = "sse-close"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    page = _client(index).get(f"/tasks/{task_id}").text
    assert 'sse-close="done"' in page


def test_sse_unknown_404():
    assert _client().get("/tasks/nope/events/live").status_code == 404


def test_sse_done_after_completed():
    index = EventIndex()
    task_id = "sse-done"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}))
    client = _client(index)
    with client.stream("GET", f"/tasks/{task_id}/events/live") as response:
        body = "".join(line + "\n" for line in response.iter_lines())
    assert "event: done" in body
    assert "factory.task.completed" in body
