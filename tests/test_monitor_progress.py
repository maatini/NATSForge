"""Run-progress derivation: bar percent, current phase, elapsed, idle/stale.

The monitor polls every 2s, so a phase that publishes no events for minutes
(an agent "thinking" between tool calls) must still read as active — with
the time spent in the stage and the age of the last event — instead of
looking frozen. These tests pin that derivation for summaries, the flow
view, the dashboard, and the rendered pages.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_REVIEWER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.dashboard import TaskQuery, dashboard_view
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view
from monitor.status import progress_view, summarize
from tests.monitor_events import seal_events

TID = "progress-task"
NOW = datetime(2026, 12, 10, 10, 9, tzinfo=timezone.utc)


def ev(agent, type_, payload=None, *, ts):
    return make_event(TID, agent, SUBJECTS[type_], payload or {}, timestamp=ts)


def _running_builder_events() -> list[dict]:
    return [
        ev(AGENT_ORCHESTRATOR, "factory.task.created",
           {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_PLANNER, "factory.agent.finished", {"role": "planner", "status": "ok"},
           ts="2026-12-10T10:02:00+00:00"),
        ev(AGENT_TESTER, "factory.agent.started", {"role": "tester"},
           ts="2026-12-10T10:02:00+00:00"),
        ev(AGENT_TESTER, "factory.agent.finished", {"role": "tester", "status": "ok"},
           ts="2026-12-10T10:04:00+00:00"),
        ev(AGENT_BUILDER, "factory.agent.started", {"role": "builder"},
           ts="2026-12-10T10:04:00+00:00"),
    ]


def _passed_events() -> list[dict]:
    return seal_events([
        *_running_builder_events(),
        ev(AGENT_BUILDER, "factory.agent.finished", {"role": "builder", "status": "ok"},
           ts="2026-12-10T10:06:00+00:00"),
        ev(AGENT_VERIFIER, "factory.gate.passed", {"reason": "ok"},
           ts="2026-12-10T10:06:30+00:00"),
        ev(AGENT_REVIEWER, "factory.review.passed", {"reason": "ok"},
           ts="2026-12-10T10:07:00+00:00"),
        ev(AGENT_ORCHESTRATOR, "factory.task.completed",
           {"gate": "passed", "review": "passed"}, ts="2026-12-10T10:07:00+00:00"),
    ])


# --- summary-level progress -------------------------------------------------

def test_progress_running_builder_shows_percent_elapsed_and_stale():
    summary = summarize(TID, _running_builder_events())
    progress = progress_view(summary, now=NOW)
    assert progress["percent"] == 40  # planner + tester done of 5 roles
    assert progress["finished_steps"] == 2
    assert progress["total_steps"] == 5
    assert progress["active"] is True
    assert progress["current_label"] == "Builder"
    assert progress["elapsed"] == "5m 0s"  # builder started 10:04, now 10:09
    assert progress["idle_s"] == 300.0  # last event was the builder start
    assert progress["stale"] is True
    assert progress["tone"] == "run"


def test_progress_fresh_event_is_not_stale():
    summary = summarize(TID, _running_builder_events())
    progress = progress_view(
        summary, now=datetime(2026, 12, 10, 10, 5, tzinfo=timezone.utc)
    )
    assert progress["idle_s"] == 60.0
    assert progress["stale"] is False


def test_progress_completed_run_is_100_percent_and_inactive():
    summary = summarize(TID, _passed_events())
    progress = progress_view(summary, now=NOW)
    assert progress["percent"] == 100
    assert progress["active"] is False
    assert progress["current_label"] == "Done"
    assert progress["tone"] == "ok"
    assert progress["stale"] is False


def test_progress_queued_run_has_no_current_stage():
    events = _running_builder_events()[:1]
    summary = summarize(TID, events)
    progress = progress_view(
        summary, now=datetime(2026, 12, 10, 10, 0, 30, tzinfo=timezone.utc)
    )
    assert progress["percent"] == 0
    assert progress["current_label"] == "Queued"
    assert progress["active"] is True


def test_progress_waiting_for_human_is_not_stale():
    events = [
        *_passed_events()[:-3],
        ev(AGENT_REVIEWER, "factory.review.needs_human", {"reason": "sign-off"},
           ts="2026-12-10T10:07:00+00:00"),
        ev(AGENT_ORCHESTRATOR, "factory.task.completed",
           {"gate": "passed", "review": "needs_human"},
           ts="2026-12-10T10:07:00+00:00"),
    ]
    summary = summarize(TID, seal_events(events))
    progress = progress_view(summary, now=NOW)
    assert progress["current_label"] == "Human decision"
    assert progress["active"] is True
    assert progress["stale"] is False
    assert progress["percent"] < 100


def test_progress_paused_run_is_not_stale():
    events = [
        *_running_builder_events(),
        ev(AGENT_ORCHESTRATOR, "factory.task.paused", {"reason": "break"},
           ts="2026-12-10T10:05:00+00:00"),
    ]
    summary = summarize(TID, events)
    progress = progress_view(summary, now=NOW)
    assert progress["current_label"] == "Paused"
    assert progress["stale"] is False


def test_summarize_tracks_last_event_and_stage_start():
    summary = summarize(TID, _running_builder_events())
    assert summary.last_event_at == "2026-12-10T10:04:00+00:00"
    assert summary.stage_started_at == "2026-12-10T10:04:00+00:00"


# --- flow-view progress (same numbers on the task page) ---------------------

def test_flow_progress_matches_summary_progress():
    view = flow_view(build_flow(_running_builder_events()), now=NOW)
    progress = view["progress"]
    assert progress["percent"] == 40
    assert progress["finished_steps"] == 2
    assert progress["total_steps"] == 5
    assert progress["current_label"] == "Builder"
    assert progress["elapsed"] == "5m 0s"
    assert progress["stale"] is True
    builder = next(c for c in view["cards"] if c["role"] == "Builder")
    assert builder["elapsed"] == "5m 0s"
    assert builder["duration"] == ""  # finished duration stays empty while running


def test_flow_progress_completed_is_100():
    view = flow_view(build_flow(_passed_events()), now=NOW)
    assert view["progress"]["percent"] == 100
    assert view["progress"]["active"] is False


def test_flow_progress_includes_triage_and_optional_research_in_execution_order():
    for strategy in ("docs", "implement", "test-only"):
        events = _running_builder_events()[:1]
        for role in ("triage", "researcher"):
            events.append(ev(role, "factory.agent.started", {"role": role},
                             ts="2026-12-10T10:01:00+00:00"))
            events.append(ev(role, "factory.agent.finished", {"role": role, "status": "ok"},
                             ts="2026-12-10T10:01:30+00:00"))
            if role == "triage":
                events.append(ev(AGENT_ORCHESTRATOR, "factory.triage.decided",
                                 {"strategyId": strategy, "outcome": "run"},
                                 ts="2026-12-10T10:01:35+00:00"))
        events.append(ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"},
                         ts="2026-12-10T10:02:00+00:00"))
        for kind in ("task.paused", "task.resumed", "task.cancelled"):
            events.append(ev(AGENT_ORCHESTRATOR, "factory." + kind, ts="2026-12-10T10:03:00+00:00"))
            view = flow_view(build_flow(events), now=NOW)
            summary = summarize(TID, events)
            assert [role.name for role in summary.roles[:3]] == ["triage", "researcher", "planner"]
            assert [step["label"] for step in view["stepper"][:3]] == ["Triage", "Researcher", "Planner"]
            assert view["progress"] == progress_view(summary, now=NOW)
            assert view["progress"]["finished_steps"] == 2


# --- dashboard ---------------------------------------------------------------

def test_dashboard_view_carries_progress_per_task():
    running = summarize(TID, _running_builder_events())
    done = summarize("progress-done", _passed_events())
    view = dashboard_view([running, done], TaskQuery(), now=NOW)
    assert view["progress"][TID]["percent"] == 40
    assert view["progress"][TID]["current_label"] == "Builder"
    assert view["progress"]["progress-done"]["percent"] == 100
    assert view["progress"]["progress-done"]["active"] is False


# --- rendered pages ----------------------------------------------------------

def _index_with(events: list[dict]) -> EventIndex:
    index = EventIndex()
    for event in events:
        index.ingest(event)
    return index


def _live_events() -> list[dict]:
    """Same shape as _running_builder_events but timestamped 'now'."""
    return [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"],
                   {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.started"], {"role": "planner"}),
        make_event(TID, AGENT_PLANNER, SUBJECTS["factory.agent.finished"],
                   {"role": "planner", "status": "ok"}),
        make_event(TID, AGENT_TESTER, SUBJECTS["factory.agent.started"], {"role": "tester"}),
        make_event(TID, AGENT_TESTER, SUBJECTS["factory.agent.finished"],
                   {"role": "tester", "status": "ok"}),
        make_event(TID, AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
    ]


def test_task_page_shows_progress_bar(tmp_path: Path):
    client = TestClient(create_app(index=_index_with(_live_events()), worktree_root=tmp_path))
    page = client.get(f"/tasks/{TID}").text
    assert 'role="progressbar"' in page
    assert 'aria-valuenow="40"' in page
    assert "Builder" in page
    # the summary fragment (polled every 2s) carries the same bar
    fragment = client.get(f"/tasks/{TID}/summary").text
    assert 'role="progressbar"' in fragment
    assert 'aria-valuenow="40"' in fragment


def test_dashboard_shows_mini_progress_for_active_run(tmp_path: Path):
    client = TestClient(create_app(index=_index_with(_live_events()), worktree_root=tmp_path))
    page = client.get("/").text
    assert "progress-mini" in page
    assert 'aria-valuenow="40"' in page
