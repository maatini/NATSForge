"""Finite JetStream snapshots. A timeout is a read error, never proof of EOF."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy

from events.schema import STREAM_NAME, parse_event
from orchestrator.stream_config import positive_setting

ALL = "factory.>"
# Historical global types all have three tokens, scoped types have four.
LEGACY = "factory.*.*"


class IncompleteReplay(RuntimeError):
    """The retained snapshot could not be read in order."""


async def stream_window(js, subject: str = ALL):
    """Use a single server response for both the high-water mark and count.

    Never enumerate the full stream's subject map. Filtered requests are
    limited to one task or the closed vocabulary of legacy types.
    """
    if subject == ALL:
        state = (await js.stream_info(STREAM_NAME)).state
        return state.last_seq, state.messages
    state = (await js.stream_info(STREAM_NAME, subjects_filter=subject)).state
    return state.last_seq, sum((state.subjects or {}).values())


async def snapshot_rows(
    js,
    subject: str = ALL,
    *,
    start: int = 1,
    window: tuple[int, int] | None = None,
    batch: int | None = None,
    timeout: float = 5.0,
    prefetch: bool = False,
) -> AsyncIterator[tuple[int, dict[str, Any] | None]]:
    """Yield sequence and event (None for invalid payloads, which count too).

    ``window`` describes the number of retained messages from ``start`` up
    to ``last``, not a sequence difference. Other subjects and purges leave holes.
    """
    size = (
        batch
        if batch is not None
        else positive_setting("FACTORY_REPLAY_BATCH", 256, 4096)
    )
    if size < 1:
        raise ValueError("Replay batch must be positive")
    last, remaining = window if window is not None else await stream_window(js, subject)
    if not remaining:
        return
    config = ConsumerConfig(
        deliver_policy=DeliverPolicy.BY_START_SEQUENCE,
        opt_start_seq=start,
        ack_policy=AckPolicy.NONE,
        filter_subject=subject,
        inactive_threshold=30,
        mem_storage=True,
    )
    buffered = prefetch and remaining > size
    if buffered:
        # Use a private, ephemeral consumer on a limits-retention stream only.
        # Bound both server delivery and the local queue to one batch. One
        # cumulative acknowledgement grants credit for the next batch; it
        # neither deletes events nor acknowledges a factory task.
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=size)
        config.name = f"rebuild-{uuid.uuid4().hex}"
        config.ack_policy = AckPolicy.ALL
        config.max_ack_pending = size
        config.max_deliver = 1
        sub = await js.subscribe(
            subject, stream=STREAM_NAME, config=config, cb=queue.put,
            manual_ack=True,
        )

        async def fetch(count: int, timeout: float) -> list[Any]:
            async with asyncio.timeout(timeout):
                return [await queue.get() for _ in range(count)]
    else:
        sub = await js.pull_subscribe(subject, stream=STREAM_NAME, config=config)
        fetch = sub.fetch
    previous = start - 1
    try:
        while remaining:
            try:
                rows = await fetch(min(size, remaining), timeout=timeout)
            except TimeoutError as exc:
                raise IncompleteReplay(
                    f"incomplete replay of {subject}: {remaining} missing"
                ) from exc
            if not rows or len(rows) > remaining:
                raise IncompleteReplay(
                    f"incomplete replay of {subject}: unexpected batch size"
                )
            for msg in rows:
                seq = msg.metadata.sequence.stream
                if not previous < seq <= last:
                    raise IncompleteReplay(
                        f"incomplete replay of {subject}: unexpected sequence {seq}"
                    )
                previous = seq
                remaining -= 1
                try:
                    item = parse_event(msg.data)
                except (ValueError, TypeError):
                    item = None
                yield seq, item
            if buffered and remaining:
                await rows[-1].ack()
    finally:
        with contextlib.suppress(Exception):
            await sub.unsubscribe()
        # Unsubscribe closes only the local inbox in nats-py. Also remove
        # the ephemeral server consumer; inactive_threshold covers disconnects.
        if config.name:
            with contextlib.suppress(Exception):
                await js.delete_consumer(STREAM_NAME, config.name)
