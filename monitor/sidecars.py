"""Sandboxed reads of ticket / plan / research files named in FACTORY events.

Plan and research files must live under the configured worktree root. Tickets
must additionally match the task's own ``ticketPath`` *and* live under one of
the caller-supplied ticket roots; an empty root list denies every ticket read
(fail closed). All checks resolve symlinks first, so a link that points out of
an allowed root is denied like any other outside path.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

READ_CAP = 256 * 1024

_KIND = {
    "ticket": ("factory.task.created", "ticketPath"),
    "plan": ("factory.plan.published", "path"),
    "research": ("factory.research.published", "path"),
}


def read_sidecar(
    kind: str,
    events: list[dict[str, Any]],
    worktree_root: Path,
    *,
    ticket_roots: Sequence[Path] = (),
) -> str | None:
    """Return file text, or None if missing/denied. kind is ticket|plan|research.

    ``ticket_roots`` is only consulted for ``kind="ticket"`` and defaults to an
    empty sequence, which denies all ticket reads.
    """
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
    if not _allowed(kind, path, root, ticket_path, ticket_roots):
        return None
    data = path.read_bytes()
    if len(data) > READ_CAP:
        return data[:READ_CAP].decode("utf-8", errors="replace") + "… truncated"
    return data.decode("utf-8", errors="replace")


def _allowed(
    kind: str,
    path: Path,
    root: Path,
    ticket_path: str | None,
    ticket_roots: Sequence[Path],
) -> bool:
    if kind == "ticket":
        if not ticket_path:
            return False
        try:
            if path != Path(ticket_path).resolve():
                return False
        except OSError:
            return False
        return any(_is_under(path, allowed) for allowed in ticket_roots)
    return _is_under(path, root)


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True
