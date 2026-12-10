"""Reviewer isolation: fresh process, no ticket/plan/research, no builder import."""

import ast
from pathlib import Path

from agents.planner import parse_args as planner_parse_args
from agents.reviewer import REVIEWER_ALLOWED_TOOLS
from agents.reviewer import parse_args as reviewer_parse_args
from agents.verifier import parse_args as verifier_parse_args

ROOT = Path(__file__).resolve().parents[1]


def test_reviewer_cli_has_no_ticket_plan_or_research():
    args = reviewer_parse_args(
        [
            "--task-id",
            "abc",
            "--worktree",
            "/tmp/wt",
            "--nats-url",
            "nats://127.0.0.1:4222",
        ]
    )
    assert args.task_id == "abc"
    assert not hasattr(args, "ticket")
    assert not hasattr(args, "plan")
    assert not hasattr(args, "research")


def test_reviewer_has_no_bash_tool():
    assert "Bash" not in REVIEWER_ALLOWED_TOOLS
    assert set(REVIEWER_ALLOWED_TOOLS) == {"Read", "Glob", "Grep"}


def test_reviewer_module_does_not_import_other_agents():
    source = (ROOT / "agents" / "reviewer.py").read_text()
    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert "agents.builder" not in imported
    assert "agents.tester" not in imported
    assert "agents.planner" not in imported
    assert "builder" not in imported


def test_verifier_cli_still_has_no_ticket():
    args = verifier_parse_args(
        [
            "--task-id",
            "abc",
            "--worktree",
            "/tmp/wt",
            "--nats-url",
            "nats://127.0.0.1:4222",
            "--test-command",
            "/bin/true",
        ]
    )
    assert not hasattr(args, "ticket")
    assert not hasattr(args, "plan")


def test_planner_cli_has_output_and_ticket():
    args = planner_parse_args(
        [
            "--task-id",
            "abc",
            "--worktree",
            "/tmp/wt",
            "--ticket",
            "x.md",
            "--nats-url",
            "nats://127.0.0.1:4222",
            "--output",
            "/tmp/plan.md",
        ]
    )
    assert args.ticket == "x.md"
    assert args.output == "/tmp/plan.md"
