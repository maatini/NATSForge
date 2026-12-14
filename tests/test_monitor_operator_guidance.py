"""Operator guidance: stepper, next action, checklist, inbox, diff stats."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_REVIEWER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.dashboard import TaskQuery, dashboard_view
from monitor.files import diff_line_views
from monitor.flow import build_flow, format_relative
from monitor.index import EventIndex
from monitor.render import flow_view
from monitor.status import TaskSummary
from orchestrator.outcome import decide_outcome
from tests.monitor_events import seal_events

TID = "guidance-task"


def _client(index: EventIndex, tmp_path: Path) -> TestClient:
    return TestClient(create_app(index=index, worktree_root=tmp_path))


def _index_with(events: list[dict]) -> EventIndex:
    index = EventIndex()
    for event in events:
        index.ingest(event)
    return index


def _passed_events() -> list[dict]:
    return [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"],
                   {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.finished"],
                   {"role": "planner", "status": "ok"}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.passed"], {"reason": "ok"}),
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.passed"], {"reason": "ok"}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"],
                   {"gate": "passed", "review": "passed"}),
    ]


def test_stepper_and_waterfall_derive_from_flow():
    view = flow_view(build_flow(seal_events(_passed_events())))
    steps = {step["label"]: step for step in view["stepper"]}
    assert steps["Planner"]["symbol"] == "✓"
    assert steps["Gate"]["symbol"] == "✓"
    assert steps["Apply"]["status"] == "unknown"
    assert steps["Tester"]["symbol"] == "○"
    planner = next(c for c in view["cards"] if c["role"] == "Planner")
    assert "duration_pct" in planner and "offset_pct" in planner


def test_stepper_marks_waiting_human():
    events = _passed_events()[:-1] + [
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.needs_human"],
                   {"reason": "sign-off"}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"],
                   {"gate": "passed", "review": "needs_human"}),
    ]
    # drop the earlier review.passed so needs_human is the last verdict
    events = [e for e in events if e["type"] != SUBJECTS["factory.review.passed"]]
    view = flow_view(build_flow(seal_events(events)))
    steps = {step["label"]: step for step in view["stepper"]}
    assert steps["Human"]["symbol"] == "⏳"
    assert steps["Apply"]["status"] == "unknown"


def test_next_action_and_checklist_on_task_page(tmp_path: Path):
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"],
                   {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha"}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.passed"], {"reason": "ok"}),
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.needs_human"],
                   {"reason": "please confirm"}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"],
                   {"gate": "passed", "review": "needs_human"}),
    ]
    page = _client(_index_with(seal_events(events)), tmp_path).get(f"/tasks/{TID}").text
    assert "Cannot bind a decision" in page  # This fixture has no local receipt.
    assert 'href="#human-decision"' not in page
    assert "stepper" in page
    assert "Planner" in page


def test_apply_error_is_visible_alongside_passed_checks(tmp_path: Path):
    events = seal_events(_passed_events())
    events[-1]["payload"]["applyError"] = "target conflict"
    client = _client(_index_with(events), tmp_path)
    assert "Apply failed" in client.get("/").text
    detail = client.get(f"/tasks/{TID}").text
    assert "Apply failed" in detail and "target conflict" in detail
    assert "Checks passed" in detail


def test_changes_page_shows_checklist(tmp_path: Path):
    page = _client(_index_with(seal_events(_passed_events())), tmp_path).get(f"/tasks/{TID}/changes").text
    assert "Gate passed" in page
    assert "Receipt sealed" in page
    assert "Apply unavailable" in page  # no receipt/worktree in this fixture


def test_diff_line_views_classify_and_count():
    lines, adds, dels = diff_line_views("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n ctx\n")
    assert [line["kind"] for line in lines] == ["meta", "meta", "hunk", "del", "add", "ctx"]
    assert (adds, dels) == (1, 1)


def test_format_relative_labels():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert format_relative("2026-12-10T11:59:30+00:00", now=now) == "just now"
    assert format_relative("2026-12-10T11:30:00+00:00", now=now) == "30m ago"
    assert format_relative("2026-12-10T09:00:00+00:00", now=now) == "3h ago"
    assert format_relative("2026-12-08T12:00:00+00:00", now=now) == "2d ago"
    assert format_relative(None, now=now) == ""


def _summary(task_id: str, **kw) -> TaskSummary:
    base = dict(
        created_at="2026-12-10T10:00:00+00:00", ticket_path="/t.md", repo="/repos/alpha",
        worktree=None, stage="done", gate="passed", review="passed", repairs=0,
        event_count=1, completed=True, roles=(), ticket_name="t.md", human="missing",
    )
    base.update(kw)
    outcome = decide_outcome(
        strategy_id="implement", completed=base["completed"], gate=base["gate"],
        review=base["review"], sealed=True,
    )
    return TaskSummary(task_id=task_id, outcome=outcome, **base)


def test_dashboard_inbox_and_sort():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    tasks = [
        _summary("new", created_at="2026-12-10T11:00:00+00:00"),
        _summary("old", created_at="2026-12-09T11:00:00+00:00"),
        _summary("wait", review="needs_human"),
        _summary("run", completed=False, stage="builder",
                 created_at="2026-12-10T10:00:00+00:00"),
    ]
    view = dashboard_view(tasks, TaskQuery(), now=now)
    assert [t.task_id for t in view["inbox"]["human"]] == ["wait"]
    assert [t.task_id for t in view["inbox"]["long_running"]] == ["run"]
    oldest = dashboard_view(tasks, TaskQuery(sort="oldest"), now=now)
    assert oldest["tasks"][0].task_id == "old"
    assert oldest["query"].sort == "oldest"


def test_home_offers_example_presets(tmp_path: Path):
    client = _client(EventIndex(), tmp_path)
    page = client.get("/").text
    assert 'id="example-select"' in page
    assert "sample_ticket.md" in page
    served = client.get("/examples/sample_ticket.md")
    assert served.status_code == 200
    assert len(served.text) > 0


def test_failed_task_offers_explain_button(tmp_path: Path):
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"],
                   {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.started"],
                   {"role": "planner"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.finished"],
                   {"role": "planner", "status": "ok"}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.rejected"],
                   {"reason": "tests failed"}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"],
                   {"gate": "rejected", "review": "missing", "reason": "tests failed"}),
    ]
    client = _client(_index_with(events), tmp_path)
    home = client.get("/").text
    assert 'href="/tasks/' + TID + '#diagnosis"' in home
    assert ">Explain</a>" in home
    detail = client.get(f"/tasks/{TID}").text
    assert 'id="diagnosis"' in detail
    assert "tests failed" in detail
