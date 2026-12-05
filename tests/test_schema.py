"""Event schema: every factory action becomes a JSON event with a stable shape."""

from datetime import datetime

from events.schema import (
    AGENT_BUILDER,
    AGENT_ORCHESTRATOR,
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    STREAM_SUBJECTS,
    SUBJECTS,
    make_event,
    new_task_id,
    parse_event,
    summarize_tool_input,
    validate_event,
)


REQUIRED_SUBJECTS = [
    "factory.task.created",
    "factory.agent.started",
    "factory.agent.finished",
    "factory.tool.call",
    "factory.file.changed",
    "factory.verifier.started",
    "factory.gate.passed",
    "factory.gate.rejected",
    "factory.task.completed",
    "factory.research.published",
    "factory.plan.published",
    "factory.repair.started",
    "factory.review.passed",
    "factory.review.rejected",
]


def test_stream_is_factory_with_limits_retention():
    assert STREAM_NAME == "FACTORY"
    assert STREAM_SUBJECTS == ["factory.>"]
    assert STREAM_MAX_MSGS == 10_000
    assert STREAM_MAX_AGE_SECONDS == 7 * 24 * 60 * 60


def test_all_required_subjects_are_defined():
    for subject in REQUIRED_SUBJECTS:
        assert subject in SUBJECTS.values()
        assert subject in SUBJECTS


def test_new_agent_ids_are_stable():
    from events.schema import AGENT_PLANNER, AGENT_TESTER, AGENT_RESEARCHER, AGENT_REVIEWER

    assert AGENT_PLANNER == "planner"
    assert AGENT_TESTER == "tester"
    assert AGENT_RESEARCHER == "researcher"
    assert AGENT_REVIEWER == "reviewer"


def test_new_task_id_is_unique_string():
    a = new_task_id()
    b = new_task_id()
    assert isinstance(a, str)
    assert a != b
    assert len(a) >= 8


def test_make_event_has_required_fields():
    event = make_event(
        task_id="task-1",
        agent_id=AGENT_ORCHESTRATOR,
        type_=SUBJECTS["factory.task.created"],
        payload={"ticketPath": "examples/sample_ticket.md"},
    )
    assert event["taskId"] == "task-1"
    assert event["agentId"] == AGENT_ORCHESTRATOR
    assert event["type"] == "factory.task.created"
    assert event["payload"]["ticketPath"] == "examples/sample_ticket.md"
    datetime.fromisoformat(event["timestamp"])


def test_validate_event_rejects_missing_fields():
    bad = {"taskId": "x", "type": "factory.task.created"}
    try:
        validate_event(bad)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "agentId" in str(exc)


def test_parse_event_roundtrip():
    import json

    event = make_event(
        task_id="t",
        agent_id=AGENT_BUILDER,
        type_=SUBJECTS["factory.tool.call"],
        payload={"tool": "Write", "summary": "utils.py 120 chars"},
    )
    parsed = parse_event(json.dumps(event).encode())
    assert parsed == event


def test_summarize_tool_input_keeps_path_and_hides_long_content():
    summary = summarize_tool_input(
        "Write",
        {"file_path": "utils.py", "content": "x" * 500},
    )
    assert "utils.py" in summary
    assert "x" * 500 not in summary
    assert len(summary) < 240
