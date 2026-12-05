"""Deterministic gate: test command + diff + file.changed coverage."""

import sys
from pathlib import Path

from events.schema import AGENT_BUILDER, SUBJECTS, make_event
from agents.verifier import decide_gate
from orchestrator.target_contract import is_green, run_command


def test_decide_gate_rejects_empty_diff():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.file.changed"], {"path": "utils.py"}),
    ]
    gate, reason = decide_gate(True, "", events)
    assert gate == "rejected"
    assert "diff" in reason.lower()


def test_decide_gate_rejects_when_tests_fail():
    gate, reason = decide_gate(False, "diff --git a/utils.py b/utils.py\n", [])
    assert gate == "rejected"
    assert reason == "tests failed"


def test_decide_gate_rejects_when_file_changed_missing():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.agent.started"], {"role": "builder"}),
    ]
    gate, reason = decide_gate(True, "diff --git a/utils.py b/utils.py\n", events)
    assert gate == "rejected"
    assert "file.changed" in reason.lower() or "cover" in reason.lower()


def test_decide_gate_passes_when_tests_diff_and_events_match():
    events = [
        make_event("t", AGENT_BUILDER, SUBJECTS["factory.file.changed"], {"path": "utils.py"}),
        make_event("t", "tester", SUBJECTS["factory.file.changed"], {"path": "tests/test_utils.py"}),
    ]
    diff = "diff --git a/utils.py b/utils.py\n+add\ndiff --git a/tests/test_utils.py b/tests/test_utils.py\n+test\n"
    gate, reason = decide_gate(True, diff, events)
    assert gate == "passed"
    assert reason == "tests passed; events cover the diff"


def test_run_command_and_is_green_with_script(tmp_path: Path):
    script = tmp_path / "c.py"
    script.write_text("import sys; raise SystemExit(int(sys.argv[1]))\n")
    code0, _ = run_command(tmp_path, [sys.executable, str(script), "0"])
    code1, _ = run_command(tmp_path, [sys.executable, str(script), "1"])
    assert is_green(code0, (0,)) is True
    assert is_green(code1, (0,)) is False
