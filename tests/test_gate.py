"""Deterministic gate: pytest + diff + file.changed coverage."""

from events.schema import AGENT_BUILDER, SUBJECTS, make_event
from agents.verifier import decide_gate


def test_decide_gate_rejects_empty_diff():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.file.changed"], {"path": "utils.py"}),
    ]
    gate, reason = decide_gate(True, "", events)
    assert gate == "rejected"
    assert "diff" in reason.lower()


def test_decide_gate_rejects_when_file_changed_missing():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
    ]
    gate, reason = decide_gate(True, "diff --git a/utils.py b/utils.py\n", events)
    assert gate == "rejected"
    assert "file.changed" in reason.lower() or "cover" in reason.lower()


def test_decide_gate_passes_when_pytest_diff_and_events_match():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.file.changed"], {"path": "utils.py"}),
        make_event("t", "tester", SUBJECTS["factory.file.changed"], {"path": "tests/test_utils.py"}),
    ]
    diff = "diff --git a/utils.py b/utils.py\n+add\ndiff --git a/tests/test_utils.py b/tests/test_utils.py\n+test\n"
    gate, reason = decide_gate(True, diff, events)
    assert gate == "passed"
