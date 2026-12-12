"""Safe, read-only file views for the monitor.

Diff extraction reads only the git worktree named by the task's own
``factory.task.created`` event, and only paths inside that worktree.
The apply action is implemented in :mod:`monitor.app` and always goes
through the receipt-bound ``orchestrator.apply`` path.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from orchestrator.changeset import FileEntry, snapshot_changes
from orchestrator.worktree import git_diff

DIFF_CAP = 256 * 1024
ARTIFACT_CAP = 512 * 1024


def _task_created_payload(events: list[dict[str, Any]]) -> dict[str, Any]:
    for event in events:
        if event.get("type") == "factory.task.created":
            return event.get("payload") or {}
    return {}


def task_worktree(root: Path, events: list[dict[str, Any]]) -> Path | None:
    """Return the task's worktree if it is inside the configured root."""
    root = Path(root).resolve()
    raw = _task_created_payload(events).get("worktree")
    if not raw:
        return None
    try:
        candidate = Path(str(raw)).resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_dir() else None


def task_repo(events: list[dict[str, Any]]) -> Path | None:
    """Return the recorded target repo from the task-created event."""
    raw = _task_created_payload(events).get("repo")
    if not raw:
        return None
    try:
        return Path(str(raw)).resolve()
    except OSError:
        return None


def receipt_path(root: Path, task_id: str) -> Path:
    """Return the receipt location for a task, mirroring orchestrator.apply."""
    return Path(root).resolve() / "_meta" / task_id / "receipt.json"


def read_task_artifact(
    root: Path, raw: str | None, cap: int = ARTIFACT_CAP
) -> str | None:
    """Read an output artifact below ``{root}/_meta``; everything else is None."""
    if not raw:
        return None
    try:
        path = Path(str(raw)).resolve()
        meta = (Path(root).resolve() / "_meta").resolve()
        path.relative_to(meta)
    except (OSError, ValueError):
        return None
    if not path.is_file():
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > cap:
        return data[-cap:].decode("utf-8", errors="replace") + "\n… truncated by the monitor"
    return data.decode("utf-8", errors="replace")


def _safe_rel_path(raw: str) -> str | None:
    if not raw or "\x00" in raw:
        return None
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        return None
    return path.as_posix()


def _truncate_text(text: str, cap: int = DIFF_CAP) -> str:
    if len(text.encode("utf-8", errors="replace")) <= cap:
        return text
    truncated = text.encode("utf-8", errors="replace")[:cap].decode(
        "utf-8", errors="replace"
    )
    return truncated + "\n… truncated"


def diff_text(worktree: Path, rel: str, cap: int = DIFF_CAP) -> str | None:
    """Return a safe text diff for one relative worktree path."""
    safe = _safe_rel_path(rel)
    if safe is None:
        return None
    try:
        text = git_diff(worktree, safe)
    except Exception:
        return None
    return _truncate_text(text, cap=cap)


def diff_line_views(text: str) -> tuple[list[dict[str, str]], int, int]:
    """Split a unified diff into classified lines plus +/- counts.

    Only hunk content advances line numbers. Untracked files use the
    factory's synthetic header with no hunk and start at new line 1.
    """
    lines: list[dict[str, str]] = []
    additions = 0
    deletions = 0
    old = new = 0
    synthetic = False
    for raw in text.splitlines():
        left = right = ""
        hunk = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
        if hunk:
            old, new = map(int, hunk.groups())
            kind = "hunk"
        elif raw.startswith("diff --git "):
            kind = "meta"
            old = new = 0
            synthetic = False
        elif not (old or new) and raw.startswith(("---", "+++", "new file")):
            kind = "meta"
            if raw == "new file":
                synthetic = True
            elif synthetic and raw.startswith("+++"):
                new = 1
        elif raw.startswith("+"):
            kind = "add"
            additions += 1
            if new:
                right, new = str(new), new + 1
        elif raw.startswith("-"):
            kind = "del"
            deletions += 1
            if old:
                left, old = str(old), old + 1
        elif raw.startswith(" ") and (old or new):
            kind = "ctx"
            left, right = str(old), str(new)
            old, new = old + 1, new + 1
        else:
            kind = "meta"
        lines.append({"text": raw, "kind": kind, "old": left, "new": right})
    return lines, additions, deletions


def worktree_entries(worktree: Path) -> tuple[FileEntry, ...] | None:
    try:
        return snapshot_changes(worktree)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return None


def changed_file_views(
    worktree: Path, entries: tuple[FileEntry, ...] | None = None
) -> list[dict[str, Any]]:
    """Return template-ready views for the worktree delta."""
    views: list[dict[str, Any]] = []
    if entries is None:
        entries = worktree_entries(worktree)
    for entry in entries or ():
        rel = _safe_rel_path(entry.path)
        if rel is None:
            continue
        if entry.action == "symlink":
            try:
                target = os.readlink(worktree / rel)
                text = f"symlink -> {target}\n"
            except OSError:
                text = "symlink (unreadable)\n"
        else:
            text = diff_text(worktree, rel) or ""
        encoded = text.encode("utf-8", errors="replace")
        line_views, additions, deletions = diff_line_views(text)
        views.append(
            {
                "path": rel,
                "action": entry.action,
                "category": ("added" if "\n--- /dev/null\n" in text.split("@@", 1)[0]
                             else "modified") if entry.action == "write" else entry.action,
                "directory": rel.rpartition("/")[0],
                "name": rel.rpartition("/")[2],
                "diff": text,
                "diff_lines": line_views,
                "additions": additions,
                "deletions": deletions,
                "bytes": len(encoded),
            }
        )
    return views
