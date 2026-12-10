"""Shared validation helpers for task ids, bounded numbers and repo roots.

The worker, the monitor's run request form and the orchestrator CLI each
validate the same handful of inputs. Keeping the rules here means a limit
can only drift in one place. Helpers raise ``ValueError``; callers wrap it
in their own error type so their public messages stay stable.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def is_valid_task_id(value: object) -> bool:
    """A task id is 1-64 characters of ``[A-Za-z0-9_-]``."""
    return isinstance(value, str) and TASK_ID_RE.fullmatch(value) is not None


def bounded_int(raw: object, *, field: str, default: int, low: int, high: int) -> int:
    """Parse an integer in ``[low, high]``; empty values fall back to ``default``."""
    text = str(raw if raw not in (None, "") else default).strip()
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(f"{field} must be a number") from exc
    if value < low or value > high:
        raise ValueError(f"{field} must be between {low} and {high}")
    return value


def resolve_inside(path: Path, root: Path) -> bool:
    """True when ``path`` resolves to ``root`` or a location below it."""
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def allowed_repo_roots(factory_root: Path, repo_extra: str | None = None) -> list[Path]:
    """Repos a run may target: ``examples/*`` plus the configured extra list."""
    roots: list[Path] = []
    examples = Path(factory_root) / "examples"
    if examples.is_dir():
        roots.extend(
            path.resolve()
            for path in sorted(examples.iterdir())
            if path.is_dir() and not path.name.startswith(".")
        )
    for raw in (repo_extra or "").split(os.pathsep):
        raw = raw.strip()
        if not raw:
            continue
        path = Path(raw).expanduser()
        if path.is_dir():
            roots.append(path.resolve())
    return roots
