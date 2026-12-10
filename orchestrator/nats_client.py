"""NATS JetStream helpers.

The FACTORY stream is the independent evidence log. Agents publish
here; the verifier and the monitor only read from here. They never
inspect another agent's in-process logs.
"""

from __future__ import annotations

import asyncio
import logging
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
    STREAM_DUPLICATE_WINDOW_SECONDS,
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    STREAM_SUBJECTS,
    event_json,
    event_subject,
    parse_event,
)

logger = logging.getLogger(__name__)

DEFAULT_PUBLISH_RETRIES = 3
DEFAULT_RETRY_DELAY = 0.2


async def connect(url: str) -> nats.NATS:
    return await nats.connect(url)


async def connect_js(url: str):
    nc = await connect(url)
    js = nc.jetstream()
    await ensure_stream(js)
    return nc, js


def _stream_mismatches(info) -> list[str]:
    cfg = info.config
    found: list[str] = []
    if set(cfg.subjects or []) != set(STREAM_SUBJECTS):
        found.append("subjects")
    if cfg.retention != RetentionPolicy.LIMITS:
        found.append("retention")
    if cfg.max_msgs != STREAM_MAX_MSGS:
        found.append("max_msgs")
    if int(cfg.max_age or 0) != STREAM_MAX_AGE_SECONDS:
        found.append("max_age")
    return found


async def ensure_stream(js) -> None:
    config = StreamConfig(
        name=STREAM_NAME,
        subjects=list(STREAM_SUBJECTS),
        retention=RetentionPolicy.LIMITS,
        max_msgs=STREAM_MAX_MSGS,
        max_age=STREAM_MAX_AGE_SECONDS,
        storage=StorageType.FILE,
        discard=DiscardPolicy.OLD,
        duplicate_window=STREAM_DUPLICATE_WINDOW_SECONDS,
    )
    try:
        info = await js.stream_info(STREAM_NAME)
    except NotFoundError:
        await js.add_stream(config)
        return
    mismatches = _stream_mismatches(info)
    if mismatches:
        logger.warning(
            "FACTORY stream exists with mismatched %s; leaving the existing stream as-is",
            ", ".join(mismatches),
        )


async def publish_event(
    js,
    event: dict[str, Any],
    retries: int = DEFAULT_PUBLISH_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY,
) -> None:
    """Publish one event on its task-scoped subject. Retry on transient errors.

    The payload ``type`` stays authoritative; only the NATS subject is
    derived from the task id. This is the only write path into the
    evidence log. Agents must not keep a private log as a substitute for
    this publish.
    """
    subject = event_subject(event["taskId"], event["type"])
    payload = event_json(event)
    headers = {
        "Factory-Task-Id": str(event["taskId"]),
        "Factory-Agent-Id": str(event["agentId"]),
    }
    if event.get("eventId"):
        headers["Nats-Msg-Id"] = str(event["eventId"])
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


def _task_subject(task_id: str) -> str:
    """``factory.<taskId>.>`` for valid ids, global ``factory.>`` otherwise."""
    return event_subject(task_id, "factory.>")


async def _replay_subject(
    js,
    subject: str,
    batch: int = 64,
    idle_timeout: float = 0.5,
) -> list[dict[str, Any]]:
    """Pull every valid message matching ``subject`` in stream order."""
    sub = await js.pull_subscribe(
        subject,
        stream=STREAM_NAME,
        config=ConsumerConfig(
            deliver_policy=DeliverPolicy.ALL,
            ack_policy=AckPolicy.NONE,
            filter_subject=subject,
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


async def replay_all_events(
    js,
    batch: int = 64,
    idle_timeout: float = 0.5,
) -> list[dict[str, Any]]:
    """Replay every valid FACTORY message in stream order."""
    return await _replay_subject(js, "factory.>", batch=batch, idle_timeout=idle_timeout)


def _merge_events(
    scoped: list[dict[str, Any]],
    legacy: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Order mixed old/new events by time and drop duplicate event ids."""
    ordered = sorted(
        [*scoped, *legacy],
        key=lambda event: (
            str(event.get("timestamp") or ""),
            str(event.get("eventId") or ""),
        ),
    )
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for event in ordered:
        event_id = event.get("eventId")
        if event_id is not None:
            key = str(event_id)
            if key in seen:
                continue
            seen.add(key)
        merged.append(event)
    return merged


async def replay_task_events(
    js,
    task_id: str,
    batch: int = 64,
    idle_timeout: float = 0.5,
    include_legacy: bool = True,
) -> list[dict[str, Any]]:
    """Replay one task's evidence.

    New events live under ``factory.<taskId>.>`` and are replayed with a
    subject filter. Only when that yields nothing do we fall back to the
    global stream for events published before per-task subjects existed.
    """
    scoped = [
        event
        for event in await _replay_subject(
            js,
            _task_subject(task_id),
            batch=batch,
            idle_timeout=idle_timeout,
        )
        if event.get("taskId") == task_id
    ]
    legacy: list[dict[str, Any]] = []
    if not scoped and include_legacy:
        legacy = [
            event
            for event in await replay_all_events(js, batch=batch, idle_timeout=idle_timeout)
            if event.get("taskId") == task_id
        ]
    if scoped and legacy:
        return _merge_events(scoped, legacy)
    return scoped or legacy


async def follow_task_events(
    js,
    task_id: str,
    include_history: bool = True,
    include_legacy: bool = True,
) -> AsyncIterator[dict[str, Any]]:
    """Yield matching events from one ordered consumer.

    History uses DeliverPolicy.ALL; live-only uses NEW. The consumer is
    scoped to ``factory.<taskId>.>``. For legacy tasks without scoped
    history we fall back to the global stream and keep filtering on the
    payload ``taskId``.
    """
    subject = _task_subject(task_id)
    if include_history and include_legacy and subject != "factory.>":
        scoped_history = [
            event
            for event in await _replay_subject(js, subject)
            if event.get("taskId") == task_id
        ]
        if not scoped_history:
            subject = "factory.>"
    policy = DeliverPolicy.ALL if include_history else DeliverPolicy.NEW
    sub = await js.subscribe(
        subject,
        stream=STREAM_NAME,
        ordered_consumer=True,
        deliver_policy=policy,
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
