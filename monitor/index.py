"""Cursor-based, disposable projection of FACTORY; JetStream remains authoritative."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from nats.js.api import ConsumerConfig, DeliverPolicy, RetentionPolicy

from events.schema import STREAM_NAME, parse_event
from monitor.cache import Event, Projection
from monitor.flow import parse_timestamp
from monitor.metrics import Metrics
from monitor.status import TaskSummary
from orchestrator.stream_config import positive_setting
from orchestrator.stream_reader import ALL, IncompleteReplay, snapshot_rows


class EventIndex:
    def __init__(self) -> None:
        self.nats_ok = True
        self._changed = asyncio.Event()
        self._rev = 0
        self._lock = asyncio.Lock()
        self._pins: Counter[str] = Counter()
        self._limit = positive_setting("FACTORY_MONITOR_EVENT_CACHE_TASKS", 100)
        self._cache = Projection(self._limit, self._pins)
        self._js = None
        self._generation = None
        self._cursor = 0
        self._first = 0
        self._info = None
        self.replay_seconds = 0.0
        self.metrics = Metrics()

    def _notify(self) -> None:
        self._rev += 1
        self._changed.set()

    def ingest(self, event: Event) -> None:
        if event.get("taskId"):
            self._cache.append(str(event["taskId"]), event)
            self._notify()

    async def _append(
        self, js, cache: Projection, seq: int, item: Event | None
    ) -> None:
        if not item or not item.get("taskId"):
            cache.invalid.append(seq)
            return
        task = str(item["taskId"])
        if task in cache.positions and task not in cache.events:
            await cache.load(js, task)
        cache.append(task, item, seq)

    async def _rebuild(self, js, info) -> None:
        started = time.monotonic()
        state = info.state
        cache = Projection(self._limit, self._pins)
        retention = getattr(getattr(info, "config", None), "retention", None)
        async for seq, item in snapshot_rows(
            js, window=(state.last_seq, state.messages), prefetch=retention == RetentionPolicy.LIMITS
        ):
            await self._append(js, cache, seq, item)
        await self.metrics.sample(js, info, state.last_seq)
        self._cache = cache
        self._generation = info.created
        self._first, self._cursor = state.first_seq, state.last_seq
        self._js, self._info = js, info
        self.replay_seconds = time.monotonic() - started
        self._notify()

    async def rebuild(self, js) -> None:
        async with self._lock:
            await self._rebuild(js, await js.stream_info(STREAM_NAME))

    async def synchronize(self, js) -> None:
        """Resume from the cursor. Rebuild on recreation or interior deletions."""
        async with self._lock:
            info = await js.stream_info(STREAM_NAME)
            state = info.state
            if (
                self._info is None
                or self._generation != info.created
                or state.last_seq < self._cursor
                or state.first_seq < self._first
                or state.first_seq > self._cursor + 1
            ):
                await self._rebuild(js, info)
                return
            await self.metrics.sample(js, info, self._cursor)
            cache = self._cache
            changed = self._first != state.first_seq or self._cursor != state.last_seq
            if self._first != state.first_seq:
                for task in cache.expire(state.first_seq):
                    await cache.load(js, task)
                    cache.summary(task)
                    cache.trim()
                self._first = state.first_seq
            new = state.last_seq - self._cursor
            retained = sum(map(len, cache.positions.values())) + len(cache.invalid)
            if retained + new != state.messages:
                await self._rebuild(js, info)
                return
            if new:
                async for seq, item in snapshot_rows(
                    js, start=self._cursor + 1, window=(state.last_seq, new)
                ):
                    await self._append(js, cache, seq, item)
                    self._cursor = seq
            self._js, self._info = js, info
            if changed:
                self._notify()

    async def refresh_for_action(self) -> None:
        if not self.nats_ok:
            raise IncompleteReplay("JetStream unavailable")
        if self._js is not None:
            await self.synchronize(self._js)

    async def follow(self, js) -> None:
        """Include messages published during handoff; reconcile even when idle."""
        sub = await js.subscribe(
            ALL,
            stream=STREAM_NAME,
            ordered_consumer=True,
            deliver_policy=DeliverPolicy.BY_START_SEQUENCE,
            config=ConsumerConfig(opt_start_seq=self._cursor + 1),
        )
        generation = self._generation
        deadline = time.monotonic() + 5
        try:
            while True:
                if time.monotonic() >= deadline:
                    await self.synchronize(js)
                    if generation != self._generation:
                        raise IncompleteReplay("FACTORY recreated, resubscribe")
                    deadline = time.monotonic() + 5
                try:
                    msg = await sub.next_msg(
                        timeout=max(0.01, deadline - time.monotonic())
                    )
                except TimeoutError:
                    continue
                seq = msg.metadata.sequence.stream
                if seq > self._cursor + 1:
                    await self.synchronize(js)
                async with self._lock:
                    if generation != self._generation or seq > self._cursor + 1:
                        raise IncompleteReplay("FACTORY generation or sequence gap, resubscribe")
                    if seq <= self._cursor:
                        continue
                    try:
                        item = parse_event(msg.data)
                    except (ValueError, TypeError):
                        item = None
                    await self._append(js, self._cache, seq, item)
                    self._cursor = seq
                    self._notify()
        finally:
            await sub.unsubscribe()

    @asynccontextmanager
    async def details(self, task: str):
        """Hold an evictable task for one request (including its SSE generator)."""
        self._pins[task] += 1
        try:
            async with self._lock:
                await self._cache.load(self._js, task)
                self._cache.trim()
            yield
        finally:
            self._pins[task] -= 1
            if not self._pins[task]:
                del self._pins[task]
            self._cache.trim()

    def health(self, tasks=None) -> dict:
        values = self.metrics.view(self._info)
        rows = tasks if tasks is not None else self.tasks()
        risky = 0
        age = values["max_age"]
        now = datetime.now(timezone.utc)
        for row in rows:
            if row.awaiting_human:
                start = parse_timestamp(row.created_at)
                if values["high"] or (
                    age
                    and start
                    and start.tzinfo
                    and (now - start).total_seconds() >= age * 0.8
                ):
                    risky += 1
        return dict(
            values,
            tasks=len(rows),
            active=sum(not t.completed for t in rows),
            cached_events=sum(map(len, self._cache.events.values())),
            cached_tasks=len(self._cache.events),
            invalid=len(self._cache.invalid),
            incomplete=sum(t.incomplete for t in rows),
            at_risk=risky,
            rebuild=round(self.replay_seconds, 3) if self._info else None,
        )

    def tasks(self) -> list[TaskSummary]:
        keys = self._cache.events.keys() | self._cache.summaries.keys()
        rows = [row for key in keys if (row := self.summary(key)) is not None]
        return sorted(
            rows, key=lambda row: (row.created_at or "", row.task_id), reverse=True
        )

    def events(self, task_id: str) -> list[Event]:
        return list(self._cache.events.get(task_id, []))

    def summary(self, task_id: str) -> TaskSummary | None:
        return self._cache.summary(task_id)

    def known(self, task_id: str) -> bool:
        return task_id in self._cache.events or task_id in self._cache.summaries

    def drop(self, task_id: str) -> None:
        if self.known(task_id):
            self._cache.discard(task_id)
            self._notify()

    async def wait_for_event(self, task_id: str, after: int) -> Event | None:
        was_known = self.known(task_id)
        while True:
            rows = self._cache.events.get(task_id, [])
            if 0 <= after + 1 < len(rows):
                return rows[after + 1]
            if was_known and not self.known(task_id):
                return None
            self._changed.clear()
            await self._changed.wait()
