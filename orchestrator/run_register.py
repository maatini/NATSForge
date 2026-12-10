"""Operational run register shared by the monitor UI and the worker.

The register lives under ``{worktree_root}/_runs/<taskId>.json``. It is
not evidence: the FACTORY stream remains the only truth. The monitor
writes the initial entry, the worker updates pid/state while it runs.
All writes are atomic (tmp file + ``os.replace``) so both processes can
update the same entry without leaving a half-written JSON file behind.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

RUNS_DIR = "_runs"
_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def register_dir(worktree_root: Path | str) -> Path:
    return Path(worktree_root) / RUNS_DIR


def register_path(worktree_root: Path | str, task_id: str) -> Path:
    if not _TASK_ID_RE.fullmatch(str(task_id)):
        raise ValueError(f"invalid task id: {task_id!r}")
    return register_dir(worktree_root) / f"{task_id}.json"


def read_register(worktree_root: Path | str, task_id: str) -> dict[str, Any] | None:
    try:
        path = register_path(worktree_root, task_id)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def write_register(worktree_root: Path | str, payload: dict[str, Any]) -> None:
    task_id = str(payload.get("taskId") or "")
    path = register_path(worktree_root, task_id)
    body = {**payload, "taskId": task_id, "updatedAt": time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(body, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)


def update_register(
    worktree_root: Path | str, task_id: str, **fields: Any
) -> dict[str, Any]:
    """Merge ``fields`` into an existing entry (or create a minimal one)."""
    data = read_register(worktree_root, task_id) or {
        "taskId": task_id,
        "startedAt": time.time(),
    }
    data.update(fields)
    write_register(worktree_root, data)
    return data
