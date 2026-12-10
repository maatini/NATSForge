"""In-memory projection of stream FACTORY. Discarded on process exit."""

from __future__ import annotations

import asyncio
from typing import Any

from nats.js.api import DeliverPolicy

from events.schema import STREAM_NAME, parse_event
from monitor.status import TaskSummary, summarize
from orchestrator.nats_client import replay_all_events


class EventIndex:
    def __init__(self) -> None:
        self.nats_ok = True
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._changed: asyncio.Event | None = None
        self._rev = 0

    def ingest(self, event: dict[str, Any]) -> None:
        task_id = event.get("taskId")
        if not task_id:
            return
        self._events.setdefault(str(task_id), []).append(event)
        self._rev += 1
        if self._changed is not None:
            self._changed.set()

    async def rebuild(self, js) -> None:
        events: dict[str, list[dict[str, Any]]] = {}
        for event in await replay_all_events(js):
            task_id = event.get("taskId")
            if not task_id:
                continue
            events.setdefault(str(task_id), []).append(event)
        self._events = events
        self._rev += 1
        if self._changed is not None:
            self._changed.set()

    async def follow(self, js) -> None:
        sub = await js.subscribe(
            "factory.>",
            stream=STREAM_NAME,
            ordered_consumer=True,
            deliver_policy=DeliverPolicy.NEW,
        )
        try:
            async for msg in sub.messages:
                try:
                    event = parse_event(msg.data)
                except (ValueError, TypeError):
                    continue
                self.ingest(event)
        finally:
            await sub.unsubscribe()

    def tasks(self) -> list[TaskSummary]:
        summaries = [summarize(task_id, events) for task_id, events in self._events.items()]
        summaries.sort(key=lambda item: item.created_at or "", reverse=True)
        return summaries

    def events(self, task_id: str) -> list[dict[str, Any]]:
        return list(self._events.get(task_id, []))

    def summary(self, task_id: str) -> TaskSummary | None:
        events = self._events.get(task_id)
        if events is None:
            return None
        return summarize(task_id, events)

    def known(self, task_id: str) -> bool:
        return task_id in self._events

    def drop(self, task_id: str) -> None:
        """Forget a task until the next rebuild. No-op when unknown."""
        if task_id not in self._events:
            return
        del self._events[task_id]
        self._rev += 1
        if self._changed is not None:
            self._changed.set()

    async def wait_for_event(self, task_id: str, after: int) -> dict[str, Any] | None:
        changed = self._ensure_changed()
        while True:
            events = self._events.get(task_id, [])
            nxt = after + 1
            if nxt >= 0 and nxt < len(events):
                return events[nxt]
            snapshot = self._rev
            changed.clear()
            if self._rev != snapshot:
                continue
            events = self._events.get(task_id, [])
            if nxt >= 0 and nxt < len(events):
                return events[nxt]
            await changed.wait()

    def _ensure_changed(self) -> asyncio.Event:
        if self._changed is None:
            self._changed = asyncio.Event()
        return self._changed
