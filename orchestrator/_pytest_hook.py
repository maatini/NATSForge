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


def _name_used_in_test(tree: ast.Module, names: set[str]) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test"):
            continue
        for ref in ast.walk(node):
            if (
                isinstance(ref, ast.Name)
                and isinstance(ref.ctx, ast.Load)
                and ref.id in names
            ):
                return True
    return False


def _missing_module_import(test: Path, error: BaseException) -> str | None:
    """Return the imported module path for a missing new local module.

    The caller decides whether that module was planned as new source.
    Only top-level test imports whose imported names are used in test
    functions qualify; missing third-party dependencies are reported the
    same way and stay rejected unless explicitly planned.
    """
    current: BaseException | None = error
    while current is not None and not isinstance(current, ModuleNotFoundError):
        current = current.__cause__
    if not isinstance(current, ModuleNotFoundError):
        return None
    error = current
    trace = error.__traceback__
    if trace is None:
        return None
    while trace.tb_next is not None:
        trace = trace.tb_next
    if Path(trace.tb_frame.f_code.co_filename).resolve() != test:
        return None
    try:
        tree = ast.parse(test.read_bytes())
    except (OSError, SyntaxError, ValueError):
        return None
    statement = next(
        (
            node
            for node in tree.body
            if getattr(node, "lineno", None) == trace.tb_lineno
        ),
        None,
    )
    if isinstance(statement, ast.ImportFrom):
        if statement.level or not statement.module:
            return None
        if any(alias.name == "*" for alias in statement.names):
            return None
        bound = {alias.asname or alias.name for alias in statement.names}
        if not _name_used_in_test(tree, bound):
            return None
        return statement.module
    if isinstance(statement, ast.Import):
        top = (error.name or "").split(".", 1)[0]
        for alias in statement.names:
            if top and alias.name.split(".", 1)[0] != top:
                continue
            bound_name = alias.asname or alias.name.split(".", 1)[0]
            if _name_used_in_test(tree, {bound_name}):
                return alias.name
        return None
    return None


class Findings:
    def __init__(self) -> None:
        self.failed_calls: list[str] = []
        self.collection_errors = 0
        self.missing_imports: list[str] = []
        self.missing_modules: list[dict[str, str]] = []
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
            rel = test.relative_to(Path.cwd()).as_posix()
            if _direct_missing_import(test, call.excinfo.value):
                self.missing_imports.append(rel)
                return
            module = _missing_module_import(test, call.excinfo.value)
            if module:
                self.missing_modules.append({"test": rel, "module": module})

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
