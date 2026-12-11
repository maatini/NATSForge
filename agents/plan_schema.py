"""Structural checks for planner sidecar markdown.

The live planner and the orchestrator both reject a plan that is missing
the required sections. The check is mechanical: ATX ``##`` headings and
non-empty bodies. It does not judge whether the architecture is good.
"""

from __future__ import annotations

import re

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


def validate_plan(text: str) -> list[str]:
    """Return error tokens such as ``missing Layers`` or ``empty Simplicity``."""
    bodies = _sections(text or "")
    errors: list[str] = []
    for name in REQUIRED_SECTIONS:
        key = _REQUIRED_KEYS[name]
        if key not in bodies:
            errors.append(f"missing {name}")
            continue
        if not bodies[key].strip():
            errors.append(f"empty {name}")
    return errors


def format_plan_schema_reason(errors: list[str]) -> str:
    return "invalid plan schema: " + ", ".join(errors)
