"""Sandboxed reads of ticket / plan / research files named in FACTORY events."""

from __future__ import annotations

from pathlib import Path
from typing import Any

READ_CAP = 256 * 1024

_KIND = {
    "ticket": ("factory.task.created", "ticketPath"),
    "plan": ("factory.plan.published", "path"),
    "research": ("factory.research.published", "path"),
}


def read_sidecar(kind: str, events: list[dict[str, Any]], worktree_root: Path) -> str | None:
    """Return file text, or None if missing/denied. kind is ticket|plan|research."""
    spec = _KIND.get(kind)
    if spec is None:
        return None
    event_type, key = spec
    chosen: str | None = None
    ticket_path: str | None = None
    for event in events:
        payload = event.get("payload") or {}
        if event.get("type") == "factory.task.created":
            raw_ticket = payload.get("ticketPath")
            if raw_ticket:
                ticket_path = str(raw_ticket)
        if event.get("type") == event_type:
            raw = payload.get(key)
            if raw:
                chosen = str(raw)
    if not chosen:
        return None
    try:
        path = Path(chosen).resolve()
        root = worktree_root.resolve()
    except OSError:
        return None
    if not path.is_file():
        return None
    if not _allowed(kind, path, root, ticket_path):
        return None
    data = path.read_bytes()
    if len(data) > READ_CAP:
        return data[:READ_CAP].decode("utf-8", errors="replace") + "… truncated"
    return data.decode("utf-8", errors="replace")


def _allowed(kind: str, path: Path, root: Path, ticket_path: str | None) -> bool:
    if kind == "ticket":
        if not ticket_path:
            return False
        try:
            return path == Path(ticket_path).resolve()
        except OSError:
            return False
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
