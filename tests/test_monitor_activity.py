"""Activity derivation: "what is happening right now?" (spec 2026-12-12).

The status line, the event lines and the dashboard row all consume the
one pure derivation in ``monitor.activity``. These tests pin it at the
derivation level and at the rendered-page level (NATS-free, via the
``create_app(index=...)`` injection).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.activity import derive_activity
from monitor.app import create_app
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view, render_event
from monitor.status import progress_view, summarize

TID = "activity-task"
NOW = datetime(2026, 12, 10, 10, 9, tzinfo=timezone.utc)
MODEL = {"model": "deepseek-flash", "provider": "openrouter", "effort": "high"}


def ev(agent, type_, payload=None, *, ts):
    return make_event(TID, agent, SUBJECTS[type_], payload or {}, timestamp=ts)


def _builder_events() -> list[dict]:
    return [
        ev(AGENT_ORCHESTRATOR, "factory.task.created",
           {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha",
            "worktree": "/work/wt"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_BUILDER, "factory.agent.started",
           {"role": "builder", **MODEL}, ts="2026-12-10T10:04:00+00:00"),
        ev(AGENT_BUILDER, "factory.tool.call",
           {"tool": "Write", "toolUseId": "u1",
            "summary": "Write /work/wt/src/app.py content_chars=42"},
           ts="2026-12-10T10:05:00+00:00"),
    ]


def _finished_events() -> list[dict]:
    return [
        *_builder_events(),
        ev(AGENT_BUILDER, "factory.agent.finished",
           {"role": "builder", "status": "ok"}, ts="2026-12-10T10:06:00+00:00"),
        ev(AGENT_VERIFIER, "factory.gate.passed", {"reason": "ok"},
           ts="2026-12-10T10:06:30+00:00"),
        ev(AGENT_ORCHESTRATOR, "factory.task.completed",
           {"gate": "passed", "review": "missing"}, ts="2026-12-10T10:07:00+00:00"),
    ]


# --- derivation ---------------------------------------------------------------


def test_activity_after_start_waits_for_first_action():
    events = _builder_events()[:2]
    activity = derive_activity(events, stage="builder", worktree="/work/wt")
    assert activity is not None
    assert activity.text == "Builder · started — waiting for first action"
    assert activity.model == "deepseek-flash"
    assert activity.provider == "openrouter"
    assert activity.effort == "high"
    assert activity.model_text == "deepseek-flash (openrouter · effort high)"
    assert activity.attempted is False


def test_activity_inherits_model_from_agent_started():
    summary = summarize(TID, _builder_events())
    activity = summary.activity
    assert activity is not None
    assert activity.action_text == "Writes …/src/app.py"
    assert activity.model == "deepseek-flash"
    assert activity.attempted is True
    progress = progress_view(summary, now=NOW)
    assert progress["activity"]["text"] == "Builder · Writes …/src/app.py"
    assert progress["activity"]["model"] == "deepseek-flash"


def test_activity_file_changed_is_confirmed_not_attempted():
    events = [
        *_builder_events(),
        ev(AGENT_BUILDER, "factory.file.changed",
           {"path": "/work/wt/src/app.py", "diffSize": 2048, "diffHash": "abc12345ff"},
           ts="2026-12-10T10:05:30+00:00"),
    ]
    activity = derive_activity(events, stage="builder", worktree="/work/wt")
    assert activity is not None
    assert activity.action_text.startswith("Changed …/src/app.py")
    assert activity.attempted is False


def test_activity_gate_is_deterministic_without_model():
    events = [
        ev(AGENT_ORCHESTRATOR, "factory.task.created",
           {"ticketPath": "/t.md", "worktree": "/work/wt"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_VERIFIER, "factory.verifier.started", {"worktree": "/work/wt"},
           ts="2026-12-10T10:01:00+00:00"),
    ]
    activity = derive_activity(events, stage="gate", worktree="/work/wt")
    assert activity is not None
    assert activity.role == "gate"
    assert activity.model is None
    assert activity.model_text == "deterministic — no model"
    assert activity.model_short == "no model"
    assert "configured test command" in activity.action_text


def test_activity_without_model_stays_missing():
    events = [
        ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner", "pid": 5},
           ts="2026-12-10T10:00:00+00:00"),
    ]
    activity = derive_activity(events, stage="planner")
    assert activity is not None
    assert activity.model is None
    assert activity.model_text == ""


def test_activity_second_start_with_other_model_flags_change():
    events = [
        ev(AGENT_BUILDER, "factory.agent.started",
           {"role": "builder", "model": "primary-model"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_BUILDER, "factory.agent.started",
           {"role": "builder", "model": "fallback-model"},
           ts="2026-12-10T10:01:00+00:00"),
    ]
    activity = derive_activity(events, stage="builder")
    assert activity is not None
    assert activity.model == "fallback-model"
    assert activity.model_changed is True


def test_activity_of_finished_stage_is_not_current():
    # Between stages the summary stage is queued; the finished builder's
    # last action must not pose as the current one.
    events = _finished_events()[:-1]
    summary = summarize(TID, events)
    assert summary.stage == "queued"
    assert summary.activity is None


def test_progress_activity_suppressed_when_settled_paused_keeps_it():
    done = progress_view(summarize(TID, _finished_events()), now=NOW)
    assert done["activity"] is None

    paused_events = [
        *_builder_events(),
        ev(AGENT_ORCHESTRATOR, "factory.task.paused", {"reason": "hold"},
           ts="2026-12-10T10:06:00+00:00"),
    ]
    paused = progress_view(summarize(TID, paused_events), now=NOW)
    assert paused["current_label"] == "Paused"
    assert paused["activity"]["text"] == "Builder · Writes …/src/app.py"


def test_activity_queued_shows_ui_request():
    events = [
        ev(AGENT_ORCHESTRATOR, "factory.command.requested",
           {"command": "run.started"}, ts="2026-12-10T10:00:00+00:00"),
    ]
    activity = derive_activity(events, stage="queued")
    assert activity is not None
    assert activity.action_text == "Run requested via UI"


# --- event lines ---------------------------------------------------------------


def test_agent_started_line_carries_model_chips():
    line = render_event(ev(AGENT_BUILDER, "factory.agent.started",
                           {"role": "builder", "pid": 9, **MODEL},
                           ts="2026-12-10T10:00:00+00:00"))
    assert line.text.startswith("Builder started")
    assert line.chips == (
        "model deepseek-flash",
        "provider openrouter",
        "effort high",
    )


def test_agent_started_line_without_model_has_no_model_chip():
    line = render_event(ev(AGENT_PLANNER, "factory.agent.started",
                           {"role": "planner", "pid": 9},
                           ts="2026-12-10T10:00:00+00:00"))
    assert line.chips == ()


def test_stage_card_shows_model_fact_and_first_tool_chip_only():
    events = [
        *_builder_events(),
        ev(AGENT_BUILDER, "factory.tool.call",
           {"tool": "Read", "summary": "Read /work/wt/src/app.py"},
           ts="2026-12-10T10:06:00+00:00"),
        ev(AGENT_BUILDER, "factory.agent.finished",
           {"role": "builder", "status": "ok"}, ts="2026-12-10T10:07:00+00:00"),
    ]
    view = flow_view(build_flow(events))
    card = view["cards"][-1]
    facts = {fact["label"]: fact["value"] for fact in card["facts"]}
    assert facts["Model"] == "deepseek-flash (openrouter · effort high)"
    tool_lines = [line for line in card["lines"] if line["kind"] == "tool"]
    assert "model deepseek-flash" in tool_lines[0]["chips"]
    assert "model deepseek-flash" not in tool_lines[1]["chips"]
    assert view["progress"]["activity"] is None  # no stage running


def test_stage_card_without_model_event_says_so():
    events = [
        ev(AGENT_TESTER, "factory.agent.started", {"role": "tester"},
           ts="2026-12-10T10:00:00+00:00"),
        ev(AGENT_TESTER, "factory.agent.finished",
           {"role": "tester", "status": "ok"}, ts="2026-12-10T10:01:00+00:00"),
    ]
    view = flow_view(build_flow(events))
    facts = {fact["label"]: fact["value"] for fact in view["cards"][-1]["facts"]}
    assert facts["Model"] == "— (no model in event)"


# --- rendered pages -------------------------------------------------------------


def _index_with(events: list[dict]) -> EventIndex:
    index = EventIndex()
    for event in events:
        index.ingest(event)
    return index


def test_task_page_shows_status_line_with_action_and_model(tmp_path: Path):
    client = TestClient(create_app(index=_index_with(_builder_events()),
                                   worktree_root=tmp_path))
    page = client.get(f"/tasks/{TID}").text
    assert 'class="activity"' in page
    assert "Builder · Writes …/src/app.py" in page
    assert "deepseek-flash (openrouter · effort high)" in page
    # the polled summary fragment carries the same line, one root element
    fragment = client.get(f"/tasks/{TID}/summary").text
    assert "Builder · Writes …/src/app.py" in fragment
    assert fragment.count('id="task-summary"') == 1
    # raw event rows describe the action instead of JSON only
    raw = client.get(f"/tasks/{TID}/events").text
    assert "Writes …/src/app.py" in raw or "Writes /work/wt/src/app.py" in raw


def test_dashboard_shows_compact_activity_for_active_run(tmp_path: Path):
    client = TestClient(create_app(index=_index_with(_builder_events()),
                                   worktree_root=tmp_path))
    page = client.get("/").text
    assert "activity-compact" in page
    assert "Builder · Writes …/src/app.py" in page
    assert "deepseek-flash" in page
