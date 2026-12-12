"""Bounded operational measurements, never used to determine verdicts."""

from __future__ import annotations

import os
import time
from collections import deque
from math import ceil
from pathlib import Path

from nats.errors import Error as NATSError

from events.schema import STREAM_NAME


def percentile_ms(samples: deque[float]) -> float | None:
    if not samples:
        return None
    return round(sorted(samples)[ceil(len(samples) * 0.95) - 1] * 1000, 2)


def resident_mib() -> float | None:
    """Current process RSS on Linux; never substitute a peak or system usage."""
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1024**2, 1)
    except (OSError, ValueError, IndexError, AttributeError):
        return None


class Metrics:
    def __init__(self) -> None:
        self.dashboard: deque[float] = deque(maxlen=128)
        self.publish: deque[float] = deque(maxlen=128)
        self.last: tuple[object, float, int] | None = None
        self.oldest = None
        self.rate = None
        self.lag = None
        self.first: tuple[object, int] | None = None

    async def sample(self, js, info, cursor: int) -> None:
        state = info.state
        now = time.monotonic()
        self.lag = max(0, state.last_seq - cursor)
        if self.last and self.last[0] == info.created and now > self.last[1]:
            self.rate = round(
                max(0, state.last_seq - self.last[2]) / (now - self.last[1]), 2
            )
        else:
            self.rate = None
        self.last = info.created, now, state.last_seq
        if not state.messages:
            self.oldest = self.first = None
        elif self.first != (info.created, state.first_seq):
            try:
                self.oldest = (await js.get_msg(STREAM_NAME, seq=state.first_seq)).time
                self.first = info.created, state.first_seq
            except (NATSError, TimeoutError, AttributeError):  # telemetry is optional
                self.oldest = None

    def view(self, info) -> dict:
        state = info.state if info else None
        config = getattr(info, "config", None)
        messages = state.messages if state else None
        size = getattr(state, "bytes", None)
        msg_limit = getattr(config, "max_msgs", None)
        byte_limit = getattr(config, "max_bytes", None)
        ratios = [
            v / limit
            for v, limit in ((size, byte_limit), (messages, msg_limit))
            if v is not None and limit and limit > 0
        ]
        return dict(
            messages=messages,
            rss=resident_mib(),
            bytes=size,
            max_messages=msg_limit,
            max_bytes=byte_limit,
            max_age=getattr(config, "max_age", None),
            high=max(ratios, default=0) >= 0.8,
            lag=self.lag,
            oldest=self.oldest,
            rate=self.rate,
            dashboard=percentile_ms(self.dashboard),
            publish=percentile_ms(self.publish),
        )
