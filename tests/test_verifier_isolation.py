"""Verifier isolation: fresh process, no builder context, no ticket argument."""

import ast
from pathlib import Path

from agents.verifier import parse_args

ROOT = Path(__file__).resolve().parents[1]


def test_verifier_cli_has_no_ticket_flag():
    args = parse_args(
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
    assert args.task_id == "abc"
    assert not hasattr(args, "ticket")


def test_verifier_module_does_not_import_builder():
    source = (ROOT / "agents" / "verifier.py").read_text()
    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert "agents.builder" not in imported
    assert "builder" not in imported
    assert "dotenv" not in imported
    assert "dotenv" not in source
