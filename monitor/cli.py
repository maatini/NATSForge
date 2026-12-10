"""Event monitor.

NATS JetStream is the only evidence source. This process only reads
the FACTORY stream — it has no access to builder or verifier memory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from dotenv import load_dotenv

from orchestrator.nats_client import connect_js, follow_task_events, replay_task_events


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Show the factory event chain for a task")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--live", action="store_true", help="Follow new events after replay")
    parser.add_argument("--nats-url", default=os.environ.get("NATS_URL", "nats://127.0.0.1:4222"))
    parser.add_argument("--json", action="store_true", help="Print raw JSON per event")
    return parser.parse_args(argv)


def format_event(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(compact) > 180:
        compact = compact[:177] + "…"
    return (
        f"{event.get('timestamp', ''):<32} "
        f"{event.get('type', ''):<28} "
        f"agent={event.get('agentId', '')} "
        f"task={event.get('taskId', '')} "
        f"{compact}"
    )


async def collect_events(js, task_id: str) -> list[dict[str, Any]]:
    return await replay_task_events(js, task_id)


async def run_monitor(task_id: str, nats_url: str, live: bool, as_json: bool) -> int:
    nc, js = await connect_js(nats_url)
    seen = 0
    try:
        if live:
            async for event in follow_task_events(js, task_id, include_history=True):
                _print(event, as_json)
                seen += 1
                if event.get("type") == "factory.task.completed":
                    break
        else:
            events = await collect_events(js, task_id)
            if not events:
                print(f"no events for task {task_id}", file=sys.stderr)
                return 1
            for event in events:
                _print(event, as_json)
                seen += 1
        return 0 if seen else 1
    finally:
        await nc.close()


def _print(event: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(event, ensure_ascii=False))
    else:
        print(format_event(event), flush=True)


def main() -> None:
    load_dotenv()
    args = parse_args()
    raise SystemExit(asyncio.run(run_monitor(args.task_id, args.nats_url, args.live, args.json)))


if __name__ == "__main__":
    main()
