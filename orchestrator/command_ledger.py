"""Durable worker deduplication shared with explicit project deletion."""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

LEDGER_LIMIT = 2_000


class CommandLedger:
    def __init__(self, worktree_root: Path | str) -> None:
        self.path = Path(worktree_root) / "_worker" / "commands.json"

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            entries = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(entries, dict) or not isinstance(
            entries.get("commands"), dict
        ):
            raise ValueError("Invalid command ledger")
        commands = entries["commands"]
        if not all(isinstance(item, dict) for item in commands.values()):
            raise ValueError("Invalid command ledger entry")
        return commands

    @contextmanager
    def _edit(self):
        # Lock a stable sibling: the ledger itself is replaced atomically.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as lock:
            if sys.platform == "win32":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            entries = self._read()
            yield entries
            with NamedTemporaryFile(
                "w", dir=self.path.parent, encoding="utf-8", delete=False
            ) as tmp:
                json.dump({"commands": entries}, tmp, indent=2, sort_keys=True)
            os.replace(tmp.name, self.path)

    def claim(self, event_id: str, task_id: str) -> bool:
        """Fence concurrent deliveries before any await/spawn; never expire open claims."""
        with self._edit() as entries:
            if event_id in entries or any(e.get("taskId") == task_id for e in entries.values()):
                return False
            entries[event_id] = {"outcome": "reserved", "taskId": task_id, "at": time.time()}
            return True

    def seen(self, event_id: str) -> dict[str, Any] | None:
        return self._read().get(event_id)

    def mark(self, event_id: str, outcome: str, **extra: Any) -> None:
        with self._edit() as entries:
            entries[event_id] = {"outcome": outcome, "at": time.time(), **extra}
            if len(entries) > LEDGER_LIMIT:
                ordered = sorted(entries, key=lambda key: entries[key].get("at", 0))
                for key in ordered:
                    if len(entries) <= LEDGER_LIMIT:
                        break
                    if entries[key].get("outcome") != "reserved":
                        del entries[key]

    def discard_tasks(self, tasks: set[str]) -> None:
        if not tasks or not self.path.exists():
            return
        with self._edit() as entries:
            for key, entry in list(entries.items()):
                if entry.get("taskId") in tasks:
                    del entries[key]
