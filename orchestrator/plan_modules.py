"""Deterministic allowlist of planned new Python modules from a plan.

The tester-red gate accepts a missing module only when the bound plan
names its source file. This stays deliberately narrow: explicit
repo-relative paths in backticks or fenced code blocks, never prose
heuristics.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestrator.target_contract import write_allowed

_BACKTICK_PATH = re.compile(r"`([^`\n]+?\.py)`")
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_BARE_PATH = re.compile(
    r"(?<![\w./-])((?:[A-Za-z_][\w.-]*/)*[A-Za-z_][\w.-]*\.py)(?![\w./-])"
)


def _candidate_paths(plan_text: str) -> set[str]:
    found = {match.strip() for match in _BACKTICK_PATH.findall(plan_text)}
    for block in _FENCE.findall(plan_text):
        found.update(match.strip() for match in _BARE_PATH.findall(block))
    return found


def _normalize(raw: str) -> tuple[str, str] | None:
    value = raw.strip().rstrip(".,;:()[]{}\"'")
    while value.startswith("./"):
        value = value[2:]
    if not value.endswith(".py"):
        return None
    posix = PurePosixPath(value)
    if posix.is_absolute() or ".." in posix.parts:
        return None
    parts = [part for part in posix.parts if part not in ("", ".")]
    if not parts or parts[-1] == ".py":
        return None
    rel = "/".join(parts)
    if parts[-1] == "__init__.py":
        module = ".".join(parts[:-1])
    else:
        module = ".".join([*parts[:-1], parts[-1][:-3]])
    if not module or any(not piece.isidentifier() for piece in module.split(".")):
        return None
    return rel, module


def planned_new_modules(
    plan_text: str,
    worktree: Path,
    *,
    excluded_roots: Sequence[str] = (),
) -> frozenset[str]:
    """Return dotted module names for planned source files not yet present."""
    root = Path(worktree)
    modules: set[str] = set()
    for raw in _candidate_paths(plan_text):
        normalized = _normalize(raw)
        if normalized is None:
            continue
        rel, module = normalized
        if any(write_allowed(rel, (root_name,)) for root_name in excluded_roots):
            continue
        if (root / rel).exists():
            continue
        modules.add(module)
    return frozenset(modules)
