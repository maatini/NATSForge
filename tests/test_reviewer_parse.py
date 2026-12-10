"""Reviewer GATE-line parser: silence is None (mapped to pass by the agent)."""

import pytest

from agents.builder import parse_args as builder_parse_args
from agents.reviewer import parse_review_line


def test_parse_review_line_silence_is_none():
    assert parse_review_line("looks fine overall") is None


def test_parse_review_line_passed():
    gate, reason = parse_review_line("notes\nREVIEW: PASSED names are clear\n")
    assert gate == "passed"
    assert "names" in reason


def test_parse_review_line_needs_human():
    gate, reason = parse_review_line("notes\nREVIEW: NEEDS_HUMAN product sign-off\n")
    assert gate == "needs_human"
    assert "sign-off" in reason


def test_parse_review_line_rejected_wins_last():
    gate, reason = parse_review_line("REVIEW: PASSED ok\nREVIEW: REJECTED scope creep\n")
    assert gate == "rejected"
    assert "scope" in reason


def test_builder_parse_args_requires_plan():
    with pytest.raises(SystemExit):
        builder_parse_args(
            [
                "--task-id",
                "t",
                "--worktree",
                "/tmp/wt",
                "--ticket",
                "x.md",
                "--nats-url",
                "nats://127.0.0.1:4222",
            ]
        )


def test_verifier_has_no_ask_claude():
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "agents" / "verifier.py").read_text()
    tree = ast.parse(source)
    names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert "_ask_claude" not in names
