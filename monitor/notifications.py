"""Best-effort notifications for gate and review events.

A durable JetStream consumer (``factory-notifier``) reads the FACTORY
stream and turns gate/review/human events into desktop, webhook, and log
messages. Notifications are a convenience projection of the evidence,
never a second source of truth. Delivery is at-least-once; duplicates
that arrive after a crash are filtered by ``eventId`` in memory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import urllib.request
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy

from events.schema import STREAM_NAME, parse_event

logger = logging.getLogger("monitor.notifications")

DEFAULT_DURABLE = "factory-notifier"
NOTIFY_TYPES = {
    "factory.gate.passed",
    "factory.gate.rejected",
    "factory.review.passed",
    "factory.review.rejected",
    "factory.review.unavailable",
    "factory.review.needs_human",
    "factory.human.decision",
}
_TITLES = {
    "factory.gate.passed": ("Gate passed", "ok"),
    "factory.gate.rejected": ("Gate rejected", "fail"),
    "factory.review.passed": ("Review passed", "ok"),
    "factory.review.rejected": ("Review rejected", "fail"),
    "factory.review.unavailable": ("Review unavailable", "fail"),
    "factory.review.needs_human": ("Human decision required", "run"),
}
_SEEN_LIMIT = 2_000
BODY_LIMIT = 400


@dataclass(frozen=True)
class Notification:
    task_id: str
    event_type: str
    event_id: str
    title: str
    body: str
    timestamp: str
    tone: str
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "eventType": self.event_type,
            "eventId": self.event_id,
            "title": self.title,
            "body": self.body,
            "timestamp": self.timestamp,
            "tone": self.tone,
            "url": self.url,
        }


Sender = Callable[[Notification], None]


def _short_task(task_id: str) -> str:
    return task_id[:8] if task_id else "unknown"


def build_notification(event: dict[str, Any], *, base_url: str = "") -> Notification | None:
    event_type = str(event.get("type") or "")
    if event_type not in NOTIFY_TYPES:
        return None
    payload = event.get("payload") or {}
    task_id = str(event.get("taskId") or "")
    reason = " ".join(str(payload.get("reason") or "").split())
    if event_type == "factory.human.decision":
        decision = str(payload.get("decision") or "decision")
        title = f"Human {decision}"
        tone = "ok" if decision == "approved" else "fail"
    else:
        title, tone = _TITLES[event_type]
    detail = reason
    if event_type == "factory.human.decision":
        detail = reason or f"decision: {payload.get('decision') or 'unknown'}"
    body = f"{title} · {_short_task(task_id)}"
    if detail:
        body = f"{body} · {detail}"
    if len(body) > BODY_LIMIT:
        body = body[: BODY_LIMIT - 1] + "…"
    url = f"{base_url.rstrip('/')}/tasks/{task_id}" if base_url and task_id else ""
    return Notification(
        task_id=task_id,
        event_type=event_type,
        event_id=str(event.get("eventId") or ""),
        title=f"{title} · {_short_task(task_id)}",
        body=body,
        timestamp=str(event.get("timestamp") or ""),
        tone=tone,
        url=url,
    )


def notification_text(notification: Notification) -> str:
    suffix = f" {notification.url}" if notification.url else ""
    return f"[{notification.tone}] {notification.body}{suffix}"


def log_sender(stream=None) -> Sender:
    stream = stream or sys.stderr

    def send(notification: Notification) -> None:
        print(notification_text(notification), file=stream, flush=True)

    return send


def webhook_sender(url: str, *, timeout: float = 5.0) -> Sender:
    def send(notification: Notification) -> None:
        data = json.dumps(notification.to_dict()).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status >= 300:
                raise RuntimeError(f"webhook returned {status}")

    return send


def _applescript_quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def desktop_sender() -> Sender | None:
    if sys.platform == "darwin" and shutil.which("osascript"):
        def send(notification: Notification) -> None:
            script = (
                f'display notification "{_applescript_quote(notification.body)}" '
                f'with title "NATSForge"'
            )
            subprocess.run(
                ["osascript", "-e", script],
                check=False,
                capture_output=True,
                timeout=5,
            )

        return send
    if shutil.which("notify-send"):
        def send(notification: Notification) -> None:
            subprocess.run(
                ["notify-send", "NATSForge", notification.body],
                check=False,
                capture_output=True,
                timeout=5,
            )

        return send
    return None


class NotificationRouter:
    """Turn events into notifications exactly once per event id."""

    def __init__(
        self,
        senders: Sequence[Sender] = (),
        *,
        base_url: str = "",
        limit: int = _SEEN_LIMIT,
    ) -> None:
        self.senders = list(senders)
        self.base_url = base_url
        self.limit = max(1, int(limit))
        self._seen: set[str] = set()
        self._order: deque[str] = deque()

    def _remember(self, key: str) -> bool:
        if key in self._seen:
            return False
        self._seen.add(key)
        self._order.append(key)
        while len(self._order) > self.limit:
            self._seen.discard(self._order.popleft())
        return True

    def handle(self, event: dict[str, Any]) -> Notification | None:
        notification = build_notification(event, base_url=self.base_url)
        if notification is None:
            return None
        key = notification.event_id or (
            f"{notification.task_id}:{notification.event_type}:{notification.timestamp}"
        )
        if not self._remember(key):
            return None
        for send in self.senders:
            try:
                send(notification)
            except Exception:
                logger.exception(
                    "notification sender failed for %s", notification.event_type
                )
        return notification


async def run_notifier(
    nats_url: str,
    router: NotificationRouter,
    *,
    durable: str = DEFAULT_DURABLE,
    once: bool = False,
    stop: asyncio.Event | None = None,
) -> int:
    from orchestrator.nats_client import connect_js

    stop = stop or asyncio.Event()
    nc, js = await connect_js(nats_url)
    try:
        config = ConsumerConfig(
            durable_name=durable,
            filter_subject="factory.>",
            ack_policy=AckPolicy.EXPLICIT,
            deliver_policy=DeliverPolicy.NEW,
            ack_wait=60,
        )
        sub = await js.pull_subscribe(
            "factory.>",
            durable=durable,
            stream=STREAM_NAME,
            config=config,
        )
        logger.info("notifier listening on factory.> (durable=%s)", durable)
        while not stop.is_set():
            try:
                messages = await sub.fetch(10, timeout=2.0)
            except (TimeoutError, asyncio.TimeoutError):
                if once:
                    break
                continue
            if not messages:
                if once:
                    break
                continue
            for message in messages:
                try:
                    event = parse_event(message.data)
                except (ValueError, TypeError):
                    event = None
                if event is not None:
                    router.handle(event)
                await message.ack()
        return 0
    finally:
        await nc.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send gate/review notifications from a durable JetStream consumer"
    )
    parser.add_argument(
        "--nats-url", default=os.environ.get("NATS_URL", "nats://127.0.0.1:4222")
    )
    parser.add_argument("--durable", default=DEFAULT_DURABLE)
    parser.add_argument(
        "--webhook",
        default=os.environ.get("FACTORY_NOTIFY_WEBHOOK", ""),
        help="POST each notification as JSON to this URL",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("FACTORY_NOTIFY_BASE_URL", "http://127.0.0.1:8765"),
        help="Monitor base URL added to notifications (empty disables links)",
    )
    parser.add_argument("--no-desktop", action="store_true", help="Skip desktop notifications")
    parser.add_argument("--once", action="store_true", help="Drain the current batch and exit")
    return parser.parse_args(argv)


def build_router(args: argparse.Namespace) -> NotificationRouter:
    senders: list[Sender] = [log_sender()]
    if args.webhook:
        senders.append(webhook_sender(args.webhook))
    if not args.no_desktop:
        desktop = desktop_sender()
        if desktop is not None:
            senders.append(desktop)
    return NotificationRouter(senders, base_url=args.base_url)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    router = build_router(args)
    raise SystemExit(
        asyncio.run(run_notifier(args.nats_url, router, durable=args.durable, once=args.once))
    )


if __name__ == "__main__":
    main()
