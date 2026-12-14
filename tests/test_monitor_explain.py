"""Plain-language failure explanations are pure projections of evidence."""

from pathlib import Path

from fastapi.testclient import TestClient

from events.schema import (
    AGENT_ORCHESTRATOR,
    AGENT_PLANNER,
    AGENT_REVIEWER,
    AGENT_TESTER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.explain import failure_explanation
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view
from tests.monitor_events import seal_events

TID = "explain-task"


def _ev(agent, kind, payload=None):
    return make_event(TID, agent, SUBJECTS[kind], payload or {})


def _flow(events):
    return build_flow(events, worktree_root=Path("/meta"))


def _completed(reason: str, gate: str = "rejected", review: str = "missing"):
    return [
        _ev(AGENT_ORCHESTRATOR, "factory.task.created", {"repo": "/repos/alpha"}),
        _ev(AGENT_VERIFIER, "factory.gate.rejected", {"reason": reason}),
        _ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": gate, "review": review, "reason": reason},
        ),
    ]


def test_tester_red_exit_two_explains_loading_problem():
    reason = (
        "tester did not leave failing tests "
        "(pytest exit 2: interrupted or no verified missing implementation in a new test)"
    )
    events = [
        _ev(AGENT_ORCHESTRATOR, "factory.task.created", {"repo": "/repos/alpha"}),
        _ev(AGENT_TESTER, "factory.agent.started", {"role": "tester"}),
        _ev(
            AGENT_TESTER,
            "factory.agent.finished",
            {"role": "tester", "status": "error", "error": "test collection failed"},
        ),
        _ev(AGENT_ORCHESTRATOR, "factory.gate.rejected", {"reason": reason}),
        _ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": reason},
        ),
    ]
    answer = failure_explanation(_flow(events))
    assert "Tester step" in answer["summary"]
    assert "could not be loaded" in " ".join(answer["points"])
    assert "repair run" in answer["next_step"].lower()


def test_unplanned_missing_module_explains_plan_rule():
    reason = (
        "tester did not leave failing tests (pytest exit 2: "
        "new test imports unplanned missing module(s): pomodoro.timer)"
    )
    answer = failure_explanation(_flow(_completed(reason)))
    assert any("not named as a planned new file" in p for p in answer["points"])


def test_gate_test_failure_is_explained_simply():
    answer = failure_explanation(_flow(_completed("tests failed:\nE boom")))
    assert "tests still fail" in answer["summary"]
    assert "Gate" in answer["points"][0]
    assert "repair run" in answer["next_step"].lower()


def test_review_mismatch_and_unavailable_are_explained_simply():
    mismatch = failure_explanation(
        _flow(_completed("review changeset does not match gate"))
    )
    assert "not exactly the code that passed the Gate" in mismatch["summary"]
    unavailable = failure_explanation(
        _flow(
            [
                _ev(AGENT_ORCHESTRATOR, "factory.task.created", {"repo": "/repos/alpha"}),
                _ev(AGENT_REVIEWER, "factory.agent.started", {"role": "reviewer"}),
                _ev(
                    AGENT_REVIEWER,
                    "factory.review.unavailable",
                    {"reason": "no structured review verdict"},
                ),
                _ev(
                    AGENT_ORCHESTRATOR,
                    "factory.task.completed",
                    {"gate": "passed", "review": "unavailable",
                     "reason": "no structured review verdict"},
                ),
            ]
        )
    )
    assert "did not produce a valid review decision" in unavailable["summary"]


def test_generic_stage_failure_names_stage_and_status():
    events = [
        _ev(AGENT_ORCHESTRATOR, "factory.task.created", {"repo": "/repos/alpha"}),
        _ev(AGENT_PLANNER, "factory.agent.started", {"role": "planner"}),
        _ev(
            AGENT_PLANNER,
            "factory.agent.finished",
            {
                "role": "planner",
                "status": "error",
                "error": "Reached maximum number of turns (20)",
            },
        ),
        _ev(AGENT_ORCHESTRATOR, "factory.gate.rejected", {"reason": "planner exit 1"}),
        _ev(
            AGENT_ORCHESTRATOR,
            "factory.task.completed",
            {"gate": "rejected", "review": "missing", "reason": "planner exit 1"},
        ),
    ]
    answer = failure_explanation(_flow(events))
    assert "Planner step" in answer["summary"]
    assert any("allowed turns" in point for point in answer["points"])


def test_apply_failure_explains_checks_passed_but_copy_failed():
    events = seal_events(
        [
            _ev(AGENT_ORCHESTRATOR, "factory.task.created", {"repo": "/repos/alpha"}),
            _ev(AGENT_VERIFIER, "factory.gate.passed", {"reason": "ok"}),
            _ev(AGENT_REVIEWER, "factory.review.passed", {"reason": "ok"}),
            _ev(
                AGENT_ORCHESTRATOR,
                "factory.task.completed",
                {
                    "gate": "passed",
                    "review": "passed",
                    "reason": "target conflict",
                    "applyError": "target conflict",
                },
            ),
        ]
    )
    answer = failure_explanation(_flow(events))
    assert "could not be copied into the target repository" in answer["summary"]
    assert any("target conflict" in point for point in answer["points"])


def test_failed_task_page_renders_plain_explanation_and_technical_details(tmp_path: Path):
    events = _completed("tests failed:\nE boom")
    index = EventIndex()
    for event in events:
        index.ingest(event)
    view = flow_view(_flow(events))
    assert "tests still fail" in view["outcome"]["explanation"]["summary"]
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    page = client.get(f"/tasks/{TID}").text
    assert "The code was built, but the project&#39;s tests still fail." in page
    assert "Next step:" in page
    assert "Technical reason" in page
    assert "tests failed:" in page
