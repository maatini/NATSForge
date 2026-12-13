"""Standalone tester probe. Runs in the target interpreter, including Docker."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest


def _direct_missing_import(test: Path, error: BaseException) -> bool:
    """Only a missing symbol in an existing local module has clear provenance."""
    cause = error.__cause__
    if type(cause) is not ImportError or not cause.path or not cause.name:
        return False
    source = Path(cause.path).resolve()
    root = Path.cwd()
    if not source.is_relative_to(root) or source.is_relative_to(root / "tests"):
        return False
    module = sys.modules.get(cause.name)
    trace = cause.__traceback__
    if module is None or trace is None or not source.is_file():
        return False
    while trace.tb_next is not None:
        trace = trace.tb_next
    if Path(trace.tb_frame.f_code.co_filename).resolve() != test:
        return False  # A dependency failed while importing the module.
    tree = ast.parse(test.read_bytes())
    for statement in tree.body:
        if not isinstance(statement, ast.ImportFrom) or statement.lineno != trace.tb_lineno:
            continue
        if statement.level or statement.module != cause.name or len(statement.names) != 1:
            return False
        symbol = statement.names[0]
        if symbol.name in vars(module):
            return False
        return any(
            isinstance(ref, ast.Name)
            and isinstance(ref.ctx, ast.Load)
            and ref.id == (symbol.asname or symbol.name)
            for func in ast.walk(tree)
            if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef))
            and func.name.startswith("test")
            for ref in ast.walk(func)
        )
    return False


class Findings:
    def __init__(self) -> None:
        self.failed_calls: list[str] = []
        self.collection_errors = 0
        self.missing_imports: list[str] = []
        self.interrupt = ""
        self.other_error = False

    def pytest_runtest_logreport(self, report):
        if report.failed:
            if report.when == "call":
                self.failed_calls.append(report.location[0])
            else:
                self.other_error = True

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors += 1

    def pytest_exception_interact(self, node, call, report):
        if isinstance(node, pytest.Module) and report.failed and call.when == "collect":
            test = node.path.resolve()
            if _direct_missing_import(test, call.excinfo.value):
                self.missing_imports.append(test.relative_to(Path.cwd()).as_posix())

    def pytest_keyboard_interrupt(self, excinfo):
        self.interrupt = "collection" if isinstance(excinfo.value, pytest.Session.Interrupted) else "abort"


if __name__ == "__main__":
    report_file = Path(sys.argv.pop())
    invocation = sys.argv.pop()
    findings = Findings()
    status = pytest.main(sys.argv[1:], plugins=[findings])
    report_file.write_text(
        json.dumps({"invocation": invocation, "exit": int(status), **vars(findings)}),
        encoding="utf-8",
    )
    raise SystemExit(status)
