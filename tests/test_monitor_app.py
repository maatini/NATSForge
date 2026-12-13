"""HTMX monitor UI: list, detail, fragments, HTML escaping."""

from __future__ import annotations

import inspect
import threading
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_RESEARCHER,
    AGENT_REVIEWER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.index import EventIndex
from monitor.runs import RunHandle, RunManager
from tests.monitor_events import seal_events


def _flattened_routes(app) -> list:
    """Routes incl. those inside included APIRouters (plan Phase 3B)."""
    found: list = []

    def walk(routes) -> None:
        for route in routes:
            original = getattr(route, "original_router", None)
            if original is not None:
                walk(original.routes)
            elif getattr(route, "path", None) is not None:
                found.append(route)

    walk(app.routes)
    return found


def _client(index: EventIndex | None = None) -> TestClient:
    return TestClient(create_app(index=index or EventIndex()))


def test_module_level_app_exported_for_uvicorn():
    """`monitor.serve` runs uvicorn with `monitor.app:app`; keep the export."""
    import monitor.app as monitor_app_module

    assert monitor_app_module.app is not None
    assert hasattr(monitor_app_module.app, "routes")


def test_html_routes_are_async():
    app = create_app(index=EventIndex())
    wanted = {
        "/",
        "/partials/tasks",
        "/tasks/{task_id}",
        "/tasks/{task_id}/summary",
        "/tasks/{task_id}/sources",
        "/tasks/{task_id}/events",
    }
    found = {route.path: route.endpoint for route in _flattened_routes(app) if getattr(route, "path", None) in wanted}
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


def test_trusted_host_rejects_unknown_host():
    client = TestClient(create_app(index=EventIndex()))
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"host": "localhost"}).status_code == 200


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
    client = TestClient(
        create_app(
            index=index,
            worktree_root=tmp_path / "worktrees",
            ticket_roots=[tmp_path],
        )
    )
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


def test_summary_partial_tracks_events_and_stops_after_completion(tmp_path: Path):
    index = EventIndex()
    task_id = "summary-live"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))

    running = client.get(f"/tasks/{task_id}/summary").text
    assert f'hx-get="/tasks/{task_id}/summary"' in running
    assert "refresh, every 8s [document.visibilityState" in running
    assert "1 events" in running

    index.ingest(make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}))
    running = client.get(f"/tasks/{task_id}/summary").text
    assert "2 events" in running
    assert "planner" in running

    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}))
    done = client.get(f"/tasks/{task_id}/summary").text
    assert f'hx-get="/tasks/{task_id}/summary"' not in done
    assert "done" in done
    assert "3 events" in done


def test_summary_unknown_404():
    assert _client().get("/tasks/nope/summary").status_code == 404


class _FragmentRoots(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.roots = []

    def handle_starttag(self, tag, attrs):
        if self.depth == 0:
            self.roots.append(dict(attrs))
        if tag not in {"input", "br", "img", "hr", "wbr"}:
            self.depth += 1

    def handle_endtag(self, tag):
        self.depth -= 1


def test_each_polling_fragment_replaces_one_matching_root(tmp_path):
    index = EventIndex()
    index.ingest(make_event("poll", AGENT_ORCHESTRATOR, "factory.task.created", {}))
    runs = RunManager(factory_root=tmp_path, worktree_root=tmp_path, nats_url="nats://example:4222")
    runs._runs["poll"] = RunHandle(
        "poll", tmp_path / "ticket.md", "ticket.md", tmp_path, tmp_path / "log",
        started_at=1, state="queued", launcher="queue",
    )
    client = TestClient(create_app(index=index, worktree_root=tmp_path, runs=runs))
    for path, target in (
        ("summary", "task-summary"), ("flow", "flow"), ("changes", "changes"),
        ("actions", "run-actions"), ("sources", "sources"), ("console", "run-console"),
    ):
        url = f"/tasks/poll/{path}"
        response = client.get(url)
        assert response.status_code == 200
        parser = _FragmentRoots()
        parser.feed(response.text)
        assert parser.depth == 0 and len(parser.roots) == 1, path
        root = parser.roots[0]
        assert root["id"] == target
        assert root["hx-get"] == url and root["hx-swap"] == "outerHTML"


def test_summary_partial_is_single_root_without_heading(tmp_path: Path):
    index = EventIndex()
    task_id = "summary-single-root"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    fragment = client.get(f"/tasks/{task_id}/summary").text
    # The poller swaps this fragment outerHTML every 2s; a heading sibling
    # of the polling root would accumulate one extra copy per poll.
    assert "<h1" not in fragment
    assert fragment.lstrip().startswith('<p class="badges" id="task-summary"')
    page = client.get(f"/tasks/{task_id}").text
    assert page.count("<h1>") == 1


def test_detail_syncs_raw_event_count():
    index = EventIndex()
    task_id = "raw-count"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = _client(index)
    page = client.get(f"/tasks/{task_id}").text
    assert '<span data-event-count>1</span>' in page
    assert 'src="/static/js/live.js"' in page
    assert "htmx:sseMessage" in client.get("/static/js/live.js").text


def test_sources_partial_reloads_plan_after_publish(tmp_path: Path):
    worktree_root = tmp_path / "worktrees"
    task_id = "late-plan"
    plan = worktree_root / "_meta" / task_id / "plan.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("PLAN_ARRIVED_LATE")
    index = EventIndex()
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=worktree_root))

    page = client.get(f"/tasks/{task_id}").text
    assert f'hx-get="/tasks/{task_id}/sources"' in page
    assert "PLAN_ARRIVED_LATE" not in page

    index.ingest(
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(plan)},
        )
    )
    partial = client.get(f"/tasks/{task_id}/sources").text
    assert partial.lstrip().startswith('<section class="sidecars" id="sources"')
    assert "PLAN_ARRIVED_LATE" in partial
    assert f'hx-get="/tasks/{task_id}/sources"' in partial


def test_sources_partial_adds_research_when_published(tmp_path: Path):
    index = EventIndex()
    task_id = "late-research"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    assert ">Research<" not in client.get(f"/tasks/{task_id}/sources").text

    index.ingest(
        make_event(
            task_id,
            AGENT_RESEARCHER,
            SUBJECTS["factory.research.published"],
            {"path": str(tmp_path / "research.md")},
        )
    )
    partial = client.get(f"/tasks/{task_id}/sources").text
    assert ">Research<" in partial
    assert "file not found" in partial


def test_sources_stop_polling_after_completion(tmp_path: Path):
    index = EventIndex()
    task_id = "sources-done"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    running = client.get(f"/tasks/{task_id}/sources").text
    assert f'hx-get="/tasks/{task_id}/sources"' in running
    assert "refresh, every 60s [document.visibilityState" in running

    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}))
    done = client.get(f"/tasks/{task_id}/sources").text
    assert f'hx-get="/tasks/{task_id}/sources"' not in done


def test_sources_unknown_404():
    assert _client().get("/tasks/nope/sources").status_code == 404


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


def _flow_index(tmp_path: Path) -> tuple[EventIndex, str]:
    index = EventIndex()
    task_id = "flow-task"
    ticket = tmp_path / "slugify.md"
    ticket.write_text("# Add slugify")
    worktree = str(tmp_path / "wt")
    events = [
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(ticket), "repo": str(tmp_path / "repo"), "worktree": worktree,
             "testCommand": ["go", "test", "./..."]},
        ),
        make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}),
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.plan.published"],
            {"path": str(tmp_path / "_meta" / task_id / "plan.md"), "chars": 1842},
        ),
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.agent.finished"],
            {"role": "planner", "status": "ok"},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.started"],
            {"role": "builder", "pid": 2799},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.tool.call"],
            {"tool": "Read", "summary": "Read src/app.py"},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.tool.call"],
            {"tool": "Edit", "summary": "Edit src/app.py"},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.file.changed"],
            {"path": "src/app.py", "diffSize": 412, "diffHash": "9f2c1a44"},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.finished"],
            {"role": "builder", "status": "ok"},
        ),
        make_event(task_id, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {"worktree": worktree}),
        make_event(
            task_id,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.rejected"],
            {"reason": "pytest failed: 3 failed", "eventCount": 9},
        ),
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.repair.started"],
            {"attempt": 1, "reason": "pytest failed: 3 failed"},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.started"],
            {"role": "builder", "pid": 2800},
        ),
        make_event(
            task_id,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.finished"],
            {"role": "builder", "status": "ok"},
        ),
        make_event(task_id, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {"worktree": worktree}),
        make_event(
            task_id,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.passed"],
            {"reason": "pytest passed"},
        ),
        make_event(task_id, AGENT_REVIEWER, SUBJECTS["factory.agent.started"], {"role": "reviewer"}),
        make_event(
            task_id,
            AGENT_REVIEWER,
            SUBJECTS["factory.review.passed"],
            {"reason": "looks good"},
        ),
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.completed"],
            {"gate": "passed", "review": "passed"},
        ),
    ]
    for event in seal_events(events):
        index.ingest(event)
    return index, task_id


def test_flow_route_is_async():
    app = create_app(index=EventIndex())
    wanted = "/tasks/{task_id}/flow"
    endpoints = [route.endpoint for route in _flattened_routes(app) if getattr(route, "path", None) == wanted]
    assert len(endpoints) == 1
    assert inspect.iscoroutinefunction(endpoints[0])


def test_detail_shows_stage_cards(tmp_path: Path):
    index, task_id = _flow_index(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    page = client.get(f"/tasks/{task_id}").text
    assert page.count('class="stage tone-') == 7
    for block in ("Order", "Work", "Artifacts", "Result"):
        assert f"<h4>{block}" in page
    assert "Builder started · PID 2799" in page
    assert "Reads src/app.py" in page
    assert "Edits src/app.py" in page
    assert "Changed src/app.py · diff 412 B · sha 9f2c1a44" in page
    assert "Gate rejected · pytest failed: 3 failed" in page
    assert "attempt 2" in page
    assert "<strong>Checks passed</strong>" in page
    assert '<details class="raw-events">' in page


def test_stage_cards_start_collapsed(tmp_path: Path):
    index, task_id = _flow_index(tmp_path)
    page = TestClient(create_app(index=index, worktree_root=tmp_path)).get(
        f"/tasks/{task_id}"
    ).text
    assert page.count("<details class=\"stage tone-") == 7
    for tag in page.split("<details class=\"stage "):
        if not tag.startswith("tone-"):
            continue
        opening = tag.split(">", 1)[0]
        assert "open" not in opening


def test_stage_card_documents_event_type_isolation_and_result(tmp_path: Path):
    index, task_id = _flow_index(tmp_path)
    page = TestClient(create_app(index=index, worktree_root=tmp_path)).get(
        f"/tasks/{task_id}"
    ).text
    assert 'class="chip type">tool.call</span>' in page
    assert 'class="chip type">gate.rejected</span>' in page
    assert "Does not receive the ticket or the plan" in page
    assert "Events replayed" in page
    assert "go test ./..." in page
    assert "<pre class=\"line-detail\">Read src/app.py</pre>" in page
    assert "<pre class=\"result-body\">pytest failed: 3 failed</pre>" in page


def _tester_crash_index() -> tuple[EventIndex, str]:
    index = EventIndex()
    task_id = "crash-task"
    events = [
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"testCommand": ["python", "-m", "pytest", "-q"]},
        ),
        make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}),
        make_event(
            task_id,
            AGENT_PLANNER,
            SUBJECTS["factory.agent.finished"],
            {"role": "planner", "status": "ok"},
        ),
        make_event(task_id, AGENT_TESTER, SUBJECTS["factory.agent.started"], {"role": "tester"}),
        make_event(
            task_id,
            AGENT_TESTER,
            SUBJECTS["factory.agent.finished"],
            {
                "role": "tester",
                "status": "error",
                "error": "Reached maximum number of turns (20) (exit code: 1)",
            },
        ),
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.agent.finished"],
            {"role": "tester", "status": "crash", "output": "tester exit 1"},
        ),
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.gate.rejected"],
            {"reason": "tester exit 1"},
        ),
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.completed"],
            {"gate": "rejected", "review": "missing", "reason": "tester exit 1"},
        ),
    ]
    for event in events:
        index.ingest(event)
    return index, task_id


def test_completion_reason_shows_failed_stage_and_skipped_stages():
    index, task_id = _tester_crash_index()
    page = TestClient(create_app(index=index)).get(f"/tasks/{task_id}").text
    assert "Completion reason" in page
    assert "Reason: tester exit 1" in page
    assert "Reached maximum number of turns (20)" in page
    assert "Builder: not started." in page
    assert "Gate: no verifier process" in page
    assert "Reviewer: not started." in page


def test_flow_fragment_is_self_contained(tmp_path: Path):
    index, task_id = _flow_index(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    response = client.get(f"/tasks/{task_id}/flow")
    assert response.status_code == 200
    assert response.text.lstrip().startswith('<div id="flow"')
    assert "<html" not in response.text.lower()
    assert 'class="stage tone-' in response.text


def test_running_flow_polls_and_completed_flow_stops(tmp_path: Path):
    index = EventIndex()
    task_id = "running-task"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(make_event(task_id, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    running = client.get(f"/tasks/{task_id}").text
    assert f'hx-get="/tasks/{task_id}/flow"' in running
    assert "refresh, every 30s [document.visibilityState" in running

    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}))
    done = client.get(f"/tasks/{task_id}").text
    assert f'hx-get="/tasks/{task_id}/flow"' not in done
    assert "every 30s" not in done


def test_flow_unknown_404():
    assert _client().get("/tasks/nope/flow").status_code == 404


def test_flow_escapes_gate_reason(tmp_path: Path):
    index = EventIndex()
    task_id = "flow-xss"
    index.ingest(make_event(task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}))
    index.ingest(make_event(task_id, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}))
    index.ingest(
        make_event(
            task_id,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.rejected"],
            {"reason": "<script>alert(1)</script>"},
        )
    )
    page = TestClient(create_app(index=index, worktree_root=tmp_path)).get(
        f"/tasks/{task_id}"
    ).text
    assert "&lt;script&gt;" in page
    assert "<script>alert(1)</script>" not in page


def test_task_list_shows_ticket_gate_and_attempt(tmp_path: Path):
    index = EventIndex()
    task_id = "list-flow"
    ticket = tmp_path / "slugify.md"
    ticket.write_text("x")
    index.ingest(
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": str(ticket)},
        )
    )
    index.ingest(make_event(task_id, AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}))
    index.ingest(
        make_event(
            task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.repair.started"],
            {"attempt": 1, "reason": "red"},
        )
    )
    home = TestClient(create_app(index=index, worktree_root=tmp_path)).get("/").text
    assert 'class="ticket-link"' in home
    assert 'class="mini-flow"' in home
    assert "slugify.md" in home
    assert "attempt 2" in home
    assert "Gate" in home and "View run" in home
