"""Task list filters and failure groups are a pure projection."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from monitor.app import create_app
from monitor.dashboard import (
    TaskQuery,
    dashboard_view,
    failure_label,
    task_status,
)
from monitor.index import EventIndex
from monitor.status import TaskSummary
from orchestrator.outcome import decide_outcome
from tests.monitor_events import seal_events

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def _summary(
    task_id: str,
    *,
    repo: str = "/repos/alpha",
    ticket: str = "ticket.md",
    created_at: str = "2026-12-10T10:00:00+00:00",
    gate: str = "passed",
    review: str = "passed",
    human: str = "missing",
    completed: bool = True,
    cancelled: bool = False,
) -> TaskSummary:
    return TaskSummary(
        task_id=task_id,
        created_at=created_at,
        ticket_path=f"/tickets/{ticket}",
        repo=repo,
        worktree=None,
        stage="done",
        gate=gate,
        review=review,
        repairs=0,
        event_count=1,
        completed=completed,
        roles=(),
        ticket_name=ticket,
        cancelled=cancelled,
        human=human,
        outcome=decide_outcome(
            strategy_id="implement", completed=completed, gate=gate, review=review,
            sealed=True, human_approved=human == "approved", aborted=cancelled,
        ),
    )


def test_task_status_covers_all_outcomes():
    assert task_status(_summary("a", completed=False)) == "active"
    assert task_status(_summary("b")) == "done"
    assert task_status(_summary("c", review="needs_human")) == "human"
    assert task_status(_summary("d", review="needs_human", human="approved")) == "done"
    assert task_status(_summary("e", gate="rejected")) == "failed"
    assert task_status(_summary("f", cancelled=True)) == "cancelled"


def test_failure_label_names_the_blocking_stage():
    assert failure_label(_summary("a", gate="rejected")) == "gate rejected"
    assert failure_label(_summary("b", review="unavailable")) == "review unavailable"


def test_dashboard_filters_repo_text_and_period():
    tasks = [
        _summary("alpha-1", repo="/repos/alpha", ticket="search-me.md"),
        _summary("beta-1", repo="/repos/beta"),
        _summary("old-1", repo="/repos/alpha", created_at="2026-12-01T10:00:00+00:00"),
    ]
    view = dashboard_view(tasks, TaskQuery(repo="alpha"), now=NOW)
    assert [task.task_id for task in view["tasks"]] == ["alpha-1", "old-1"]
    assert view["counts"]["all"] == 2

    view = dashboard_view(tasks, TaskQuery(since="24h"), now=NOW)
    assert [task.task_id for task in view["tasks"]] == ["alpha-1", "beta-1"]

    view = dashboard_view(tasks, TaskQuery(q="SEARCH"), now=NOW)
    assert [task.task_id for task in view["tasks"]] == ["alpha-1"]


def test_dashboard_counts_and_failure_groups():
    tasks = [
        _summary("run", completed=False),
        _summary("ok"),
        _summary("gate", gate="rejected"),
        _summary("gate-2", gate="rejected"),
        _summary("review", review="rejected"),
        _summary("human", review="needs_human"),
        _summary("cancelled", cancelled=True),
    ]
    view = dashboard_view(tasks, TaskQuery(), now=NOW)
    assert view["counts"] == {
        "all": 7,
        "active": 1,
        "human": 1,
        "failed": 3,
        "done": 1,
        "cancelled": 1,
    }
    assert [group["label"] for group in view["failures"]] == ["gate rejected", "review rejected"]
    assert view["failures"][0]["count"] == 2


def test_dashboard_query_parsing_is_tolerant():
    query = TaskQuery.from_mapping(
        {"status": "bogus", "since": "bogus", "repo": " alpha ", "q": "  x "}
    )
    assert query.status == "all"
    assert query.since == "all"
    assert query.repo == "alpha"
    assert query.q == "x"


def _failed_index() -> EventIndex:
    index = EventIndex()
    for task_id, gate, review, ticket in [
        ("failed-1", "rejected", "missing", "failed.md"),
        ("done-1", "passed", "passed", "done.md"),
    ]:
        events = [
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.created"],
                {"ticketPath": f"/tickets/{ticket}", "repo": "/repos/alpha"},
            ),
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS[f"factory.gate.{gate}"],
                {"reason": gate},
            ),
        ]
        if review != "missing":
            events.append(
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS[f"factory.review.{review}"],
                    {"reason": "ok"},
                )
            )
        events.append(
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {"gate": gate, "review": review},
            )
        )
        for event in seal_events(events) if review == "passed" else events:
            index.ingest(event)
    return index


def test_task_page_filters_by_status_and_repo():
    client = TestClient(create_app(index=_failed_index()))
    failed = client.get("/?status=failed").text
    assert "failed.md" in failed
    assert "done.md" not in failed

    beta = client.get("/?repo=beta").text
    assert "No tasks match these filters." in beta
    assert "No factory tasks yet." not in beta


def test_task_partial_renders_filter_counts_and_groups():
    client = TestClient(create_app(index=_failed_index()))
    text = client.get("/partials/tasks?status=all").text
    assert "Failed runs:" in text
    assert "gate rejected × 1" in text
    assert "failed · 1" in text
    assert "done · 1" in text
    assert "task-filters" not in text
