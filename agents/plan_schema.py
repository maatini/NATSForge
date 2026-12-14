"""Structural checks for planner sidecar markdown.

The live planner and the orchestrator both reject a plan that is missing
the required sections. The check is mechanical: ATX ``##`` headings and
non-empty bodies. It does not judge whether the architecture is good.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from orchestrator.classification import (
    ARCH_SHAPES,
    ARTIFACT_TYPES,
)
from orchestrator.strategies import (
    PLANNER_REASON_CODES,
)

REQUIRED_SECTIONS: tuple[str, ...] = (
    "Task type",
    "Architecture",
    "Layers",
    "Simplicity",
    "Steps",
)

_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def _norm_heading(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().rstrip(":").strip()).casefold()


_REQUIRED_KEYS = {name: _norm_heading(name) for name in REQUIRED_SECTIONS}


def _sections(text: str) -> dict[str, str]:
    matches = list(_HEADING.finditer(text))
    bodies: dict[str, str] = {}
    for index, match in enumerate(matches):
        key = _norm_heading(match.group(1))
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        if key not in bodies:
            bodies[key] = text[start:end]
    return bodies


# The first line of the Task type body names the execution strategy:
# ``strategy: <id>`` optionally followed by ``reason_code: <code>``.
# A missing line or an unknown id is a plan-schema error; the check is
# mechanical and never judges whether the choice is right.
_STRATEGY_LINE = re.compile(
    r"^strategy\s*:\s*([A-Za-z0-9_-]+)"
    r"(?:\s+reason_code\s*:\s*([A-Za-z0-9_-]+))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class StrategyLine:
    strategy_id: str | None
    reason_code: str | None = None


# Catalog v3: the planner no longer chooses the workflow. The first
# line of the Task type body echoes the triage record instead:
# ``task_class: <artifactType>`` and ``architecture: <shape>``. The
# pipeline compares both against the stored classification; a mismatch
# is a plan-schema error. Values must be members of the closed enums.
_TASK_CLASS = re.compile(r"^task_class\s*:\s*([A-Za-z0-9_-]+)", re.IGNORECASE)
_ARCH_LINE = re.compile(r"^architecture\s*:\s*([A-Za-z0-9_-]+)", re.IGNORECASE)


@dataclass(frozen=True)
class TaskClassLine:
    task_class: str | None
    architecture: str | None = None


def task_class_line(text: str) -> TaskClassLine:
    """Extract the task_class/architecture declaration from Task type."""
    bodies = _sections(text or "")
    body = bodies.get(_REQUIRED_KEYS["Task type"], "")
    task_class: str | None = None
    architecture: str | None = None
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if task_class is None:
            match = _TASK_CLASS.match(stripped)
            if match is not None:
                task_class = match.group(1).casefold()
                continue
        if architecture is None:
            match = _ARCH_LINE.match(stripped)
            if match is not None:
                architecture = match.group(1).casefold()
        if task_class is not None and architecture is not None:
            break
    return TaskClassLine(task_class, architecture)


def strategy_line(text: str) -> StrategyLine:
    """Extract the strategy declaration from the Task type body."""
    bodies = _sections(text or "")
    body = bodies.get(_REQUIRED_KEYS["Task type"], "")
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _STRATEGY_LINE.match(stripped)
        if match is None:
            return StrategyLine(None)
        strategy_id = match.group(1).casefold()
        reason_code = match.group(2)
        if reason_code is not None:
            reason_code = reason_code.casefold()
            if reason_code not in PLANNER_REASON_CODES:
                return StrategyLine(strategy_id, None)
        return StrategyLine(strategy_id, reason_code)
    return StrategyLine(None)


def validate_plan(text: str) -> list[str]:
    """Return error tokens such as ``missing Layers`` or ``empty Simplicity``."""
    bodies = _sections(text or "")
    errors: list[str] = []
    counts: dict[str, int] = {}
    for match in _HEADING.finditer(text or ""):
        key = _norm_heading(match.group(1))
        counts[key] = counts.get(key, 0) + 1
    for name in REQUIRED_SECTIONS:
        key = _REQUIRED_KEYS[name]
        if counts.get(key, 0) > 1:
            errors.append(f"duplicate {name}")
        if key not in bodies:
            errors.append(f"missing {name}")
            continue
        if not bodies[key].strip():
            errors.append(f"empty {name}")
    if errors:
        return errors
    line = task_class_line(text)
    if line.task_class is None:
        errors.append("missing task_class line")
    elif line.task_class not in ARTIFACT_TYPES:
        errors.append(f"unknown task_class: {line.task_class}")
    if line.architecture is None:
        errors.append("missing architecture line")
    elif line.architecture not in ARCH_SHAPES:
        errors.append(f"unknown architecture: {line.architecture}")
    return errors


def format_plan_schema_reason(errors: list[str]) -> str:
    return "invalid plan schema: " + ", ".join(errors)
