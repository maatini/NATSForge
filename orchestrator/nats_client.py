"""NATS JetStream helpers.

The FACTORY stream is the independent evidence log. Agents publish
here; the verifier and the monitor only read from here. They never
inspect another agent's in-process logs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import nats
from nats.js.api import (
    DeliverPolicy,
    StreamConfig,
)
from nats.js.errors import NotFoundError

from events.schema import (
    STREAM_NAME,
    SUBJECTS,
    event_json,
    event_subject,
    parse_event,
)
from orchestrator.policy import is_valid_task_id
from orchestrator.stream_config import stream_config
from orchestrator.stream_reader import ALL, LEGACY, snapshot_rows, stream_window

logger = logging.getLogger(__name__)

DEFAULT_PUBLISH_RETRIES = 3
DEFAULT_RETRY_DELAY = 0.2


async def connect(url: str) -> nats.NATS:
    return await nats.connect(url)


async def connect_js(url: str):
    nc = await connect(url)
    js = nc.jetstream()
    try:
        await ensure_stream(js)
    except BaseException:
        await nc.close()
        raise
    return nc, js


def _stream_mismatches(info, expected: StreamConfig) -> list[str]:
    cfg = info.config
    keys = ("retention", "discard", "storage", "max_msgs", "max_bytes", "max_age")
    found = [k for k in keys if getattr(cfg, k, None) != getattr(expected, k)]
    if set(cfg.subjects or []) != set(expected.subjects or []):
        found.append("subjects")
    return found


async def ensure_stream(js) -> None:
    config = stream_config()
    try:
        info = await js.stream_info(STREAM_NAME)
    except NotFoundError:
        await js.add_stream(config)
        return
    mismatches = _stream_mismatches(info, config)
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


def history_hashes(events: list[dict]) -> tuple[str, ...]:
    return tuple(
        hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
        for event in events
    )


def verify_history(events: list[dict], hashes: tuple[str, ...]) -> None:
    """No prefix can silently disappear between checkpoints, even by interior deletion."""
    if (not hashes or not any(e["type"] == "factory.task.created" for e in events)
            or history_hashes(events[:len(hashes)]) != hashes):
        raise ValueError("incomplete or changed task evidence since checkpoint")


def completion_present(events: list[dict], expected: dict) -> bool:
    """Check all copies, including those outside the broker's deduplication window."""
    event_id = expected.get("eventId")
    if not event_id or expected.get("type") != "factory.task.completed":
        raise ValueError("invalid checkpoint completion event")
    matches = [event for event in events if event.get("eventId") == event_id]
    if any(event != expected for event in matches):
        raise ValueError("conflicting evidence for completion eventId")
    return bool(matches)


def _task_subject(task_id: str) -> str:
    """``factory.<taskId>.>`` for valid ids, global ``factory.>`` otherwise."""
    return event_subject(task_id, "factory.>")


async def replay_all_events(
    js,
    batch: int | None = None,
    idle_timeout: float = 5.0,
) -> list[dict[str, Any]]:
    """Replay every valid FACTORY message in stream order."""
    return [
        event
        async for _, event in snapshot_rows(js, batch=batch, timeout=idle_timeout)
        if event is not None
    ]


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
    batch: int | None = None,
    idle_timeout: float = 5.0,
    include_legacy: bool = True,
) -> list[dict[str, Any]]:
    """Prefer scoped events; only consult old global subjects for legacy tasks."""
    subject = _task_subject(task_id)
    for scope in (subject, LEGACY) if include_legacy and subject != ALL else (subject,):
        matched = [
            item
            async for _, item in snapshot_rows(
                js, scope, batch=batch, timeout=idle_timeout
            )
            if item is not None and item["taskId"] == task_id
        ]
        if matched:
            return matched
    return []


async def _delete_global_commands(js, task_id: str) -> None:
    """Snapshot before deleting so the purge cannot change our own cursor."""
    subject = SUBJECTS["factory.command.requested"]
    sequences = [
        seq
        async for seq, event in snapshot_rows(js, subject)
        if event is not None and event["taskId"] == task_id
    ]
    for seq in sequences:
        await js.delete_msg(STREAM_NAME, seq)


async def purge_task(js, task_id: str) -> None:
    """Remove one task's evidence from stream FACTORY.

    Scoped events live under ``factory.<taskId>.>`` and are purged by
    subject. ``factory.command.requested`` stays global, so matching
    messages are deleted by stream sequence. An invalid id is refused so
    we never purge ``factory.>``.
    """
    if not is_valid_task_id(task_id):
        raise ValueError("task id is not valid")
    await js.purge_stream(STREAM_NAME, subject=_task_subject(task_id))
    await _delete_global_commands(js, task_id)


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
        _, pending = await stream_window(js, subject)
        if not pending:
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
