"""NATS JetStream helpers.

The FACTORY stream is the independent evidence log. Agents publish
here; the verifier and the monitor only read from here. They never
inspect another agent's in-process logs.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import nats
from nats.js.api import (
    AckPolicy,
    ConsumerConfig,
    DeliverPolicy,
    DiscardPolicy,
    RetentionPolicy,
    StorageType,
    StreamConfig,
)
from nats.js.errors import NotFoundError

from events.schema import (
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    STREAM_SUBJECTS,
    event_json,
    parse_event,
)

DEFAULT_PUBLISH_RETRIES = 3
DEFAULT_RETRY_DELAY = 0.2


async def connect(url: str) -> nats.NATS:
    return await nats.connect(url)


async def connect_js(url: str):
    nc = await connect(url)
    js = nc.jetstream()
    await ensure_stream(js)
    return nc, js


async def ensure_stream(js) -> None:
    config = StreamConfig(
        name=STREAM_NAME,
        subjects=list(STREAM_SUBJECTS),
        retention=RetentionPolicy.LIMITS,
        max_msgs=STREAM_MAX_MSGS,
        max_age=STREAM_MAX_AGE_SECONDS,
        storage=StorageType.FILE,
        discard=DiscardPolicy.OLD,
    )
    try:
        await js.stream_info(STREAM_NAME)
    except NotFoundError:
        await js.add_stream(config)


async def publish_event(
    js,
    event: dict[str, Any],
    retries: int = DEFAULT_PUBLISH_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
) -> None:
    """Publish one event. Subject == event['type']. Retry on transient errors.

    This is the only write path into the evidence log. Agents must not
    keep a private log as a substitute for this publish.
    """
    subject = event["type"]
    payload = event_json(event)
    headers = {
        "Factory-Task-Id": str(event["taskId"]),
        "Factory-Agent-Id": str(event["agentId"]),
    }
    last_error: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            await js.publish(subject, payload, headers=headers)
            return
        except Exception as exc:  # nats.py raises several transient types
            last_error = exc
            if attempt == attempts - 1:
                break
            await asyncio.sleep(retry_delay * (2**attempt))
    assert last_error is not None
    raise last_error


async def replay_all_events(
    js,
    batch: int = 64,
    idle_timeout: float = 0.5,
) -> list[dict[str, Any]]:
    """Replay every valid FACTORY message in stream order."""
    sub = await js.pull_subscribe(
        "factory.>",
        stream=STREAM_NAME,
        config=ConsumerConfig(
            deliver_policy=DeliverPolicy.ALL,
            ack_policy=AckPolicy.NONE,
            filter_subject="factory.>",
            mem_storage=True,
        ),
    )
    collected: list[dict[str, Any]] = []
    idle_rounds = 0
    while idle_rounds < 2:
        try:
            msgs = await sub.fetch(batch, timeout=idle_timeout)
        except (TimeoutError, nats.errors.TimeoutError):
            idle_rounds += 1
            continue
        if not msgs:
            idle_rounds += 1
            continue
        idle_rounds = 0
        for msg in msgs:
            try:
                event = parse_event(msg.data)
            except (ValueError, TypeError):
                continue
            collected.append(event)
    return collected


async def replay_task_events(
    js,
    task_id: str,
    batch: int = 64,
    idle_timeout: float = 0.5,
) -> list[dict[str, Any]]:
    """Replay every FACTORY message and keep those whose payload.taskId matches.

    JetStream filters on subject, not on JSON fields, so task scoping
    happens here. The verifier uses this to reconstruct the builder's
    evidence without sharing the builder process.
    """
    return [
        event
        for event in await replay_all_events(js, batch=batch, idle_timeout=idle_timeout)
        if event.get("taskId") == task_id
    ]


async def follow_task_events(
    js,
    task_id: str,
    include_history: bool = True,
) -> AsyncIterator[dict[str, Any]]:
    """Yield matching events, optionally after a full replay, then live."""
    if include_history:
        for event in await replay_task_events(js, task_id):
            yield event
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
            if event.get("taskId") == task_id:
                yield event
    finally:
        await sub.unsubscribe()
