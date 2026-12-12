"""FACTORY capacity policy. Existing streams change only by operator action."""

from __future__ import annotations

import os

from nats.js.api import DiscardPolicy, RetentionPolicy, StorageType, StreamConfig

from events.schema import (
    STREAM_DUPLICATE_WINDOW_SECONDS,
    STREAM_MAX_AGE_SECONDS,
    STREAM_MAX_BYTES,
    STREAM_MAX_MSGS,
    STREAM_NAME,
    STREAM_SUBJECTS,
)


def positive_setting(name: str, default: int, maximum: int = 2**63 - 1) -> int:
    raw = os.getenv(name, str(default))
    if raw.isascii() and raw.isdecimal() and len(raw) <= 19 and 0 < int(raw) <= maximum:
        return int(raw)
    raise ValueError(f"{name} must be an integer between 1 and {maximum}")


def stream_config() -> StreamConfig:
    days = positive_setting(
        "FACTORY_STREAM_MAX_AGE_DAYS", STREAM_MAX_AGE_SECONDS // 86400, 106751
    )
    return StreamConfig(
        name=STREAM_NAME,
        subjects=list(STREAM_SUBJECTS),
        retention=RetentionPolicy.LIMITS,
        max_msgs=positive_setting("FACTORY_STREAM_MAX_MSGS", STREAM_MAX_MSGS),
        max_bytes=positive_setting("FACTORY_STREAM_MAX_BYTES", STREAM_MAX_BYTES),
        max_age=days * 86400,
        storage=StorageType.FILE,
        discard=DiscardPolicy.OLD,
        duplicate_window=STREAM_DUPLICATE_WINDOW_SECONDS,
    )


async def migrate_limits(js, *, execute: bool = False) -> dict:
    """Change only these three limits, never recreate the stream or shrink retention."""
    info = await js.stream_info(STREAM_NAME)
    old = info.config
    new = stream_config()
    plan = {
        key: [getattr(old, key), getattr(new, key)]
        for key in ("max_msgs", "max_age", "max_bytes")
    }
    if not execute:
        return plan
    for key, (before, after) in plan.items():
        if before is None or before <= 0:
            # Older FACTORY streams had unlimited bytes. Introducing a cap is
            # safe for retained rows only while the producer processes are stopped.
            if key != "max_bytes" or info.state.bytes >= after:
                raise ValueError(f"Cannot safely limit {key}")
        elif before > after:
            raise ValueError(f"Refusing to reduce {key}")
    if any(a != b for a, b in plan.values()):
        await js.update_stream(
            config=old.evolve(**{key: v[1] for key, v in plan.items()})
        )
    return plan
