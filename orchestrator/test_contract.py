"""Bounded, non-executing test-contract checks and protected-test integrity.

This detects contradictory literal string assertions in one straight-line block,
not general Python satisfiability. RED and the independent review remain required.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable, Sequence

from orchestrator.acceptance import unique_fields
from orchestrator.changeset import changed_paths, freeze_paths, lock_intact, valid_path

TEST_CONTRACT_VERSION = 1
MAX_SOURCE_BYTES = 512 * 1024
MAX_AST_NODES = 50_000


def _reference(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) or (
        isinstance(node, ast.Attribute) and _reference(node.value)
    )


def _membership(node: ast.AST) -> tuple[str, str, bool] | None:
    if (
        isinstance(node, ast.Compare)
        and len(node.ops) == 1
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
        and isinstance(node.ops[0], (ast.In, ast.NotIn))
        and _reference(node.comparators[0])
    ):
        return (
            ast.dump(node.comparators[0]),
            node.left.value,
            isinstance(node.ops[0], ast.In),
        )
    return None


def _block(body: list[ast.stmt]) -> list[str]:
    facts: list[tuple[str, str, bool, int]] = []
    found = []
    for statement in body:
        if isinstance(statement, ast.Assert):
            if any(
                isinstance(
                    n, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)
                )
                for n in ast.walk(statement.test)
            ):
                facts.clear()
                continue
            fact = _membership(statement.test)
            if fact is None:
                continue
            target, literal, included = fact
            for previous_target, previous_literal, previous_included, line in facts:
                if previous_target != target or included == previous_included:
                    continue
                required, excluded = (
                    (literal, previous_literal)
                    if included
                    else (previous_literal, literal)
                )
                if excluded in required:
                    found.append(
                        f"lines {line} and {statement.lineno}: excludes {excluded[:80]!r} "
                        f"but requires {required[:80]!r} on the same value"
                    )
            facts.append((*fact, statement.lineno))
        else:
            # Never carry facts through assignments, calls, branches or loops.
            facts.clear()
            if isinstance(statement, (ast.If, ast.For, ast.AsyncFor, ast.While)):
                found.extend(_block(statement.body))
                found.extend(_block(statement.orelse))
            # In try/with, AssertionError may be the expected test outcome.
    return found


def contradictions(source: str | bytes) -> list[str]:
    """Inspect test functions only; never import a test or evaluate an expression."""
    if len(source) > MAX_SOURCE_BYTES:
        raise ValueError("test source exceeds inspection limit")
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_AST_NODES:
        raise ValueError("test AST exceeds inspection limit")
    findings = []
    pending = list(tree.body)
    while pending:
        node = pending.pop(0)
        if isinstance(node, ast.ClassDef):
            pending.extend(node.body)
        elif isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) and node.name.startswith("test_"):
            findings.extend(_block(node.body))
    return findings


def test_contract_rejection(worktree: Path, paths: Iterable[str]) -> str | None:
    root = worktree.resolve()
    for name in sorted(set(paths)):
        if not name.endswith(".py"):
            continue
        try:
            if not valid_path(name):
                raise ValueError("invalid test path")
            path = root / name
            if path.resolve() != path:
                raise ValueError("redirected test path")
            with path.open("rb") as source:
                raw = source.read(MAX_SOURCE_BYTES + 1)
            findings = contradictions(raw)
        except SyntaxError:
            # Syntax/import/collection errors are rejected by the RED gate.
            continue
        except (OSError, ValueError, RecursionError) as exc:
            return f"test contract check unavailable: {name}: {exc}"
        if findings:
            return (
                f"test contract conflict: {name}: {findings[0]}. "
                "Review the test contract before starting a new task; do not repair production code to satisfy contradictory tests."
            )
    return None


def load_test_lock(path: Path, expected_digest: str | None = None) -> dict[str, str]:
    try:
        if path.resolve() != path.absolute():
            raise ValueError("redirected lock")
        raw = path.read_bytes()
        if (
            expected_digest is not None
            and hashlib.sha256(raw).hexdigest() != expected_digest
        ):
            raise ValueError("lock differs from checkpoint")
        lock = json.loads(raw, object_pairs_hook=unique_fields)
        if not isinstance(lock, dict) or any(
            not isinstance(k, str)
            or not valid_path(k)
            or not isinstance(v, str)
            or not (re.fullmatch("[a-f0-9]{64}", v) or v.startswith("symlink:"))
            for k, v in lock.items()
        ):
            raise ValueError("invalid lock structure")
        return lock
    except (OSError, ValueError) as exc:
        raise ValueError(f"tester lock unavailable: {exc}") from exc


def protected_test_rejection(
    worktree: Path, lock: dict[str, str], roots: Sequence[str] = ()
) -> str | None:
    if violated := lock_intact(worktree, lock):
        return f"tester lock violated: {violated}"
    narrow = tuple(str(Path(root)) for root in roots if str(Path(root)) != ".")
    if any(
        not valid_path(root) or (worktree / root).resolve() != worktree.resolve() / root
        for root in narrow
    ):
        return "tester lock unavailable: invalid or redirected protected root"
    if narrow:
        additions = {
            name: digest
            for name, digest in freeze_paths(worktree, narrow).items()
            if name not in lock
        }
        if added := changed_paths({}, additions):
            return f"tester lock violated: {added[0]} (added protected test file)"
    return test_contract_rejection(worktree, lock)


def failure_key(digest: str, reason: str) -> str:
    """Only a repeated failing diagnostic on the SAME changeset proves no progress."""
    reason = re.sub(r"\bin \d+(?:\.\d+)?s\b", "in <duration>s", reason)
    return hashlib.sha256((digest + "\n" + reason).encode()).hexdigest()
