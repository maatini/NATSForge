"""Dashboard filters, live projections and the actionable run workspace."""

from urllib.parse import parse_qsl, urlsplit

from fastapi.testclient import TestClient

from monitor.app import create_app
from monitor.dashboard import TaskQuery, dashboard_view
from monitor.index import EventIndex
from monitor.status import progress_view, summarize
from tests.monitor_events import seal_events


def event(kind, task="run1", **payload):
    return {
        "eventId": kind,
        "agentId": "orchestrator",
        "taskId": task,
        "type": "factory." + kind,
        "timestamp": "2026-12-01T12:00:00Z",
        "payload": payload,
    }


def test_failure_group_and_queue_links_restrict_results():
    tasks = []
    for key, gate in [("red", "rejected"), ("review", "passed")]:
        tasks.append(
            summarize(
                key,
                [
                    event("task.created"),
                    event("gate." + gate),
                    event("review.rejected"),
                    event("task.completed"),
                ],
            )
        )
    tasks.append(summarize("waiting", [event("command.requested", repo="/srv/demo")]))
    dash = dashboard_view(tasks, TaskQuery())
    for group in dash["failures"]:
        params = dict(parse_qsl(urlsplit(group["href"]).query))
        selected = dashboard_view(tasks, TaskQuery.from_mapping(params))
        assert selected["tasks"] == group["tasks"]
    assert [
        t.task_id for t in dashboard_view(tasks, TaskQuery(status="queued"))["tasks"]
    ] == ["waiting"]
    assert dash["counts"]["queued"] == 1
    assert tasks[-1].repo == "/srv/demo"


def test_failed_and_cancelled_progress_does_not_count_unexecuted_roles():
    for kind in ("task.completed", "task.cancelled"):
        summary = summarize(
            "run1",
            [
                event("task.created"),
                event("agent.started", role="planner"),
                event("agent.finished", role="planner", status="error"),
                event(kind),
            ],
        )
        progress = progress_view(summary)
        assert not progress["active"]
        assert progress["finished_steps"] == 1
        assert progress["percent"] < 100


def test_live_action_panel_exists_before_and_after_a_human_request(tmp_path):
    from orchestrator.apply import Receipt, write_receipt
    from orchestrator.changeset import changeset_hash

    index = EventIndex()
    index.ingest(event("task.created", ticketPath="hello.md"))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    page = client.get("/tasks/run1").text
    assert page.count('id="run-actions"') == 1
    assert 'data-view="changes"' in page and 'data-view="tests"' in page
    assert 'data-view="activity"' in page
    assert page.count('role="progressbar"') == 1
    assert client.get("/tasks/missing/actions").status_code == 404
    digest = changeset_hash(())
    for row in seal_events([
        event("gate.passed"),
        event("review.needs_human", reason="Check registration"),
        event("task.completed", gate="passed", review="needs_human"),
    ], digest):
        index.ingest(row)
    unavailable = client.get("/tasks/run1/actions").text
    assert "Decide now" not in unavailable and 'class="decision-form"' not in unavailable
    receipt = tmp_path / "_meta/run1/receipt.json"
    receipt.parent.mkdir(parents=True)
    write_receipt(receipt, Receipt("run1", digest, (), {}, "gate.passed",
                                  "review.needs_human", "needs_human", "", digest))
    html = client.get("/tasks/run1/actions").text
    assert html.strip().startswith('<div id="run-actions"')
    assert "Check registration" in html and "Decide now" in html
    assert 'class="decision-form"' in html


def test_event_rows_identify_payload_failures_and_escape_text(tmp_path):
    index = EventIndex()
    for item in [
        event("task.created"),
        event("agent.finished", role="tester", status="timeout"),
        event("review.unavailable", reason="<bad>"),
    ]:
        index.ingest(item)
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    rows = client.get("/tasks/run1/events").text
    assert rows.count('data-failure="true"') == 2
    assert "<bad>" not in rows


def test_overview_new_run_and_filters_are_usable_without_live_data(tmp_path):
    client = TestClient(create_app(index=EventIndex(), worktree_root=tmp_path))
    html = client.get("/").text
    assert 'id="theme-switch"' in html
    assert "Advanced options" in html and "Researcher first" not in html
    assert "no API key needed" not in html
    assert 'data-metric="active"' in html
    assert 'data-metric="human"' in html
    assert "status=queued" in html


def test_stream_only_builder_is_not_labeled_starting(tmp_path):
    index = EventIndex()
    index.ingest(event("task.created"))
    index.ingest(event("agent.started", role="builder"))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    content = client.get("/tasks/run1/actions").text
    assert "Running in stage builder" in content and "Starting" not in content
    assert "#run-console" not in content
    index.ingest(event("task.cancelled"))
    page = client.get("/tasks/run1").text
    assert "sse-connect" not in page and "every 8s" not in page


def test_completed_failure_does_not_render_success_badge(tmp_path):
    index = EventIndex()
    for kind in ["task.created", "gate.rejected", "task.completed"]:
        index.ingest(event(kind))
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    content = client.get("/tasks/run1/summary").text
    assert "stage-done" not in content
    assert "Checks failed" in content
