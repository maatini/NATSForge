"""TaskSummary is derived only from a task's FACTORY events."""

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_RESEARCHER,
    AGENT_REVIEWER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.status import summarize
from tests.monitor_events import seal_events

TID = "task-a"


def test_empty_events_queued():
    summary = summarize(TID, [])
    assert summary.task_id == TID
    assert summary.stage == "queued"
    assert summary.gate == "pending"
    assert summary.review == "missing"
    assert summary.repairs == 0
    assert summary.completed is False
    assert summary.event_count == 0
    assert [role.name for role in summary.roles] == [
        "planner",
        "tester",
        "builder",
        "gate",
        "reviewer",
    ]
    assert all(role.state == "pending" for role in summary.roles)


def test_created_then_planner_started():
    events = [
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": "t.md", "repo": "r", "worktree": "w"},
        ),
        make_event(
            TID,
            AGENT_PLANNER,
            SUBJECTS["factory.agent.started"],
            {"role": "planner"},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.stage == "planner"
    assert summary.created_at == events[0]["timestamp"]
    assert summary.ticket_path == "t.md"
    assert summary.repo == "r"
    assert summary.worktree == "w"
    assert summary.event_count == 2
    planner = next(role for role in summary.roles if role.name == "planner")
    assert planner.state == "running"


def test_gate_passed_review_passed_completed():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.passed"], {"reason": "ok"}),
        make_event(
            TID,
            AGENT_REVIEWER,
            SUBJECTS["factory.agent.started"],
            {"role": "reviewer"},
        ),
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.passed"], {}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}),
    ]
    summary = summarize(TID, events)
    assert summary.stage == "done"
    assert summary.gate == "passed"
    assert summary.review == "passed"
    assert summary.completed is True
    assert next(role for role in summary.roles if role.name == "gate").state == "ok"
    assert next(role for role in summary.roles if role.name == "reviewer").state == "ok"


def test_repair_sets_builder_running():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
        make_event(
            TID,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.finished"],
            {"role": "builder", "status": "ok"},
        ),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.rejected"], {"reason": "red"}),
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.repair.started"],
            {"attempt": 1, "reason": "red"},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.repairs == 1
    assert summary.stage == "builder"
    assert summary.gate == "rejected"
    assert next(role for role in summary.roles if role.name == "builder").state == "running"
    assert next(role for role in summary.roles if role.name == "gate").state == "failed"


def test_researcher_role_only_when_present():
    without = summarize(
        TID,
        [make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {})],
    )
    assert without.roles[0].name == "planner"

    with_research = summarize(
        TID,
        [
            make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
            make_event(
                TID,
                AGENT_RESEARCHER,
                SUBJECTS["factory.agent.started"],
                {"role": "researcher"},
            ),
        ],
    )
    assert with_research.roles[0].name == "researcher"
    assert with_research.stage == "researcher"


def test_reviewer_started_sets_review_pending():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(
            TID,
            AGENT_REVIEWER,
            SUBJECTS["factory.agent.started"],
            {"role": "reviewer"},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.review == "pending"
    assert summary.stage == "reviewer"
    assert next(role for role in summary.roles if role.name == "reviewer").state == "running"


def test_summary_exposes_ticket_name_duration_and_attempt():
    events = [
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": "/w/tickets/slugify.md"},
            timestamp="2026-12-05T10:00:00+00:00",
        ),
        make_event(
            TID,
            AGENT_PLANNER,
            SUBJECTS["factory.agent.started"],
            {"role": "planner"},
            timestamp="2026-12-05T10:00:05+00:00",
        ),
    ]
    summary = summarize(TID, events)
    assert summary.ticket_name == "slugify.md"
    assert summary.attempt == 1
    assert summary.duration_s == 5.0
    assert summary.merge_allowed is False


def test_summary_attempt_counts_repairs():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
        make_event(
            TID,
            AGENT_BUILDER,
            SUBJECTS["factory.agent.finished"],
            {"role": "builder", "status": "ok"},
        ),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.rejected"], {"reason": "red"}),
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.repair.started"],
            {"attempt": 1, "reason": "red"},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.stage == "builder"
    assert summary.attempt == 2
    assert summary.repairs == 1


def test_summary_merge_requires_verified_seal_and_completion():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}),
        make_event(TID, AGENT_VERIFIER, SUBJECTS["factory.gate.passed"], {"reason": "ok"}),
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.agent.started"], {"role": "reviewer"}),
        make_event(TID, AGENT_REVIEWER, SUBJECTS["factory.review.passed"], {"reason": "ok"}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.completed"], {}),
    ]
    from monitor.flow import build_flow

    sealed = seal_events(events)
    wrong_id = seal_events(events)
    wrong_id[-2]["payload"]["reviewEventId"] = "missing"
    for partial in (events, sealed[:-1], sealed[1:], wrong_id):
        assert not summarize(TID, partial).merge_allowed
        assert not build_flow(partial).outcome.merge_allowed
    summary = summarize(TID, sealed)
    assert summary.merge_allowed is True
    assert summary.attempt == 0
    assert summary.duration_s is not None


def test_paused_and_resumed_keep_task_open():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.paused"], {"reason": "hold"}),
    ]
    paused = summarize(TID, events)
    assert paused.paused is True
    assert paused.completed is False
    assert paused.stage == "queued"

    events.append(
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.resumed"], {})
    )
    resumed = summarize(TID, events)
    assert resumed.paused is False
    assert resumed.completed is False


def test_cancelled_event_ends_task():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(TID, "monitor", SUBJECTS["factory.task.paused"], {}),
        make_event(TID, "monitor", SUBJECTS["factory.task.cancelled"], {"reason": "stop"}),
    ]
    summary = summarize(TID, events)
    assert summary.cancelled is True
    assert summary.completed is True
    assert summary.stage == "cancelled"
    assert summary.merge_allowed is False


def test_manual_repair_seed_does_not_count_as_in_run_repair():
    events = [
        make_event(TID, AGENT_ORCHESTRATOR, SUBJECTS["factory.task.created"], {}),
        make_event(
            TID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.repair.started"],
            {"attempt": 0, "reason": "seed", "manual": True},
        ),
        make_event(
            TID,
            AGENT_PLANNER,
            SUBJECTS["factory.agent.started"],
            {"role": "planner"},
        ),
    ]
    summary = summarize(TID, events)
    assert summary.repairs == 0
    assert summary.stage == "planner"


def test_unavailable_review_has_same_terminal_state_on_all_surfaces():
    from monitor.flow import build_flow

    events = [
        make_event(TID, AGENT_VERIFIER, 'factory.gate.passed', {}),
        make_event(TID, AGENT_REVIEWER, 'factory.agent.started', {'role': 'reviewer'}),
        make_event(TID, AGENT_REVIEWER, 'factory.review.unavailable', {'reason': 'timeout'}),
    ]
    summary = summarize(TID, events)
    flow = build_flow(events)
    assert summary.review == flow.outcome.review == 'unavailable'
    assert summary.merge_allowed == flow.outcome.merge_allowed is False
    assert flow.runs[-1].status == 'unavailable'
    assert summary.stage != 'reviewer'


def test_completion_alone_does_not_invent_passed_verdicts():
    from monitor.flow import build_flow

    events = [make_event(TID, AGENT_ORCHESTRATOR, 'factory.task.completed',
                         {'gate': 'passed', 'review': 'passed'})]
    summary = summarize(TID, events)
    flow = build_flow(events)
    assert summary.merge_allowed == flow.outcome.merge_allowed is False
    assert summary.gate == flow.outcome.gate
    assert summary.review == flow.outcome.review
