"""Agent isolation: fresh-context roles get no ticket/plan/research input.

Reviewer and verifier run in their own process without builder context:
no ``--ticket``/``--plan``/``--research`` CLI flags, no imports of the
builder/planner/tester agents. The planner is checked the other way
round: it does receive ticket and output flags.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agents import planner as planner_module
from agents import researcher as researcher_module
from agents import reviewer as reviewer_module
from agents import tester as tester_module
from agents import verifier as verifier_module

ROOT = Path(__file__).resolve().parents[1]

SHARED = ["--task-id", "abc", "--worktree", "/tmp/wt", "--nats-url", "nats://127.0.0.1:4222"]

# Fresh-context CLIs: parse function plus the extra flags each one needs.
FRESH_CONTEXT = {
    "reviewer": (reviewer_module.parse_args, []),
    "verifier": (verifier_module.parse_args, ["--strategy", "implement", "--test-command", "/bin/true"]),
}


@pytest.mark.parametrize("role", sorted(FRESH_CONTEXT))
def test_fresh_context_cli_has_no_ticket_plan_or_research(role: str):
    parse_args, extra = FRESH_CONTEXT[role]
    args = parse_args([*SHARED, *extra])
    assert args.task_id == "abc"
    assert not hasattr(args, "ticket")
    assert not hasattr(args, "plan")
    assert not hasattr(args, "research")


def test_reviewer_has_no_bash_tool():
    assert "Bash" not in reviewer_module.REVIEWER_ALLOWED_TOOLS
    assert set(reviewer_module.REVIEWER_ALLOWED_TOOLS) == {"Read", "Glob", "Grep"}


@pytest.mark.parametrize(
    "module_path, forbidden",
    [
        ("agents/reviewer.py", {"agents.builder", "agents.tester", "agents.planner", "builder"}),
        ("agents/verifier.py", {"agents.builder", "builder", "dotenv"}),
    ],
)
def test_fresh_context_module_imports_no_builder_context(module_path: str, forbidden: set[str]):
    source = (ROOT / module_path).read_text()
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert forbidden.isdisjoint(imported)
    if "dotenv" in forbidden:
        assert "dotenv" not in source


def test_planner_cli_has_ticket_and_output():
    args = planner_module.parse_args([*SHARED, "--ticket", "x.md", "--output", "/tmp/plan.md"])
    assert args.ticket == "x.md"
    assert args.output == "/tmp/plan.md"


def test_read_only_agents_have_no_write_or_bash_tools():
    assert set(planner_module.PLANNER_ALLOWED_TOOLS) == {"Read", "Glob", "Grep"}
    assert "WebSearch" in researcher_module.RESEARCHER_ALLOWED_TOOLS
    assert "Bash" not in researcher_module.RESEARCHER_ALLOWED_TOOLS
    assert "Write" in tester_module.TESTER_ALLOWED_TOOLS
