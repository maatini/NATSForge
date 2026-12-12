"""Bound the expensive event bodies, not the set of visible runs.

Sequence arrays refer to the current stream only. They let cold detail reads
include global queue commands in their original position, without a full scan.
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import Counter, OrderedDict
from dataclasses import replace
from typing import Any

from events.schema import STREAM_NAME, parse_event
from monitor.status import TaskSummary, summarize
from orchestrator.evidence import intact_history
from orchestrator.nats_client import _task_subject
from orchestrator.stream_reader import IncompleteReplay, snapshot_rows

Event = dict[str, Any]


class Projection:
    def __init__(self, limit: int, pins: Counter[str]) -> None:
        self.limit = limit
        self.pins = pins
        self.positions: dict[str, array] = {}
        self.events: dict[str, list[Event]] = {}
        self.summaries: dict[str, TaskSummary] = {}
        self.recent: OrderedDict[str, None] = OrderedDict()
        self.invalid = array("Q")

    def append(self, task: str, event: Event, seq: int = 0) -> None:
        self.events.setdefault(task, []).append(event)
        if seq:
            self.positions.setdefault(task, array("Q")).append(seq)
        self.summaries.pop(task, None)
        if task in self.recent or event["type"] in (
            "factory.task.completed",
            "factory.task.cancelled",
            "factory.human.decision",
        ):
            self.recent.pop(task, None)
            summary = self.summary(task)
            if summary and summary.completed and not summary.awaiting_human:
                self.recent[task] = None
                self.trim()

    def summary(self, task: str) -> TaskSummary | None:
        if task not in self.summaries and task in self.events:
            rows = self.events[task]
            item = summarize(task, rows)
            # Never infer clearance from a suffix of a stream. Queue-only
            # commands are not missing task.created until execution starts.
            if task in self.positions and not intact_history(rows):
                if any(
                    e["type"]
                    not in (
                        "factory.command.requested",
                        "factory.command.rejected",
                        "factory.task.cancelled",
                    )
                    for e in rows
                ):
                    item = replace(item, incomplete=True)
            self.summaries[task] = item
        return self.summaries.get(task)

    def trim(self) -> None:
        if len(self.recent) <= self.limit:
            return
        for key in self.recent:
            if not self.pins[key]:
                self.recent.pop(key)
                self.events.pop(key, None)
                return

    def discard(self, task: str) -> None:
        self.summaries.pop(task, None)
        self.events.pop(task, None)
        self.positions.pop(task, None)
        self.recent.pop(task, None)

    async def load(self, js, task: str) -> None:
        if task in self.events:
            if task in self.recent:
                self.recent.move_to_end(task)
            return
        positions = self.positions.get(task)
        if not positions:
            return
        if js is None:
            raise IncompleteReplay("incomplete history: JetStream unavailable")
        found = {
            seq: e
            async for seq, e in snapshot_rows(js, _task_subject(task))
            if e and e["taskId"] == task and seq <= positions[-1]
        }
        # For a legacy task use the legacy filter once rather than a roundtrip per row.
        if len(positions) - len(found) > 1:
            from orchestrator.stream_reader import LEGACY

            async for seq, event in snapshot_rows(js, LEGACY):
                if event and event["taskId"] == task:
                    found[seq] = event
        rows = []
        for seq in positions:
            item = found.get(seq)
            if item is None:
                raw = await js.get_msg(STREAM_NAME, seq=seq)
                item = parse_event(raw.data)
                if item["taskId"] != task or raw.seq != seq:
                    raise IncompleteReplay("incomplete history: stream changed")
            rows.append(item)
        self.events[task] = rows
        self.recent[task] = None

    def expire(self, first: int) -> list[str]:
        """Remove expired prefixes; return partially expired cold tasks to re-project."""
        del self.invalid[: bisect_left(self.invalid, first)]
        reload = []
        for task, seqs in list(self.positions.items()):
            if seqs[-1] < first:
                self.discard(task)
            elif seqs[0] < first:
                cut = bisect_left(seqs, first)
                del seqs[:cut]
                self.summaries.pop(task, None)
                if task in self.events:
                    del self.events[task][:cut]
                else:
                    reload.append(task)
        return reload
