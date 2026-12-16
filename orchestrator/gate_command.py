"""Observe the default host pytest invocation without rerunning or changing argv."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from events.diagnostics import valid_detail
from orchestrator.sandbox import CommandResult
from orchestrator.sandbox import run_command as run_sandbox
from orchestrator.target_contract import _python_default
from orchestrator.target_contract import run_command as run_plain


@dataclass(frozen=True)
class Observed(CommandResult):
    failure_detail: dict | None = None


def run_command(
    worktree: Path, command: Sequence[str], timeout: int | None = None
) -> CommandResult:
    if tuple(command) != _python_default().command:
        return run_plain(worktree, command, timeout)
    # Keep the original descriptor: never follow a replacement path after tests.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "failures.json"
        with path.open("w+b") as report:
            result = run_sandbox(worktree, command, timeout, observer=path)
            if not result.completed or result.exit_code != 1:
                return result
            try:
                buf = report.read(16385)
                detail = json.loads(buf) if len(buf) <= 16384 else None
            except (OSError, ValueError, RecursionError):
                detail = None
            return Observed(
                1,
                result.output,
                failure_detail=detail if valid_detail("tests", detail) else None,
            )
