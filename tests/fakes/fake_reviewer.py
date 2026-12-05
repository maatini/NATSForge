"""LLM-free reviewer used by pipeline tests.

Isolation: own process, no --ticket, no --plan, no --research.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import AGENT_REVIEWER, SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.agent.started"],
                {"role": "reviewer", "pid": os.getpid()},
            ),
        )
        forced = os.environ.get("FAKE_REVIEW", "").lower()
        if forced == "reject":
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_REVIEWER,
                    SUBJECTS["factory.review.rejected"],
                    {"reason": "FAKE_REVIEW=reject"},
                ),
            )
            return 1
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.review.passed"],
                {"reason": "fake reviewer pass"},
            ),
        )
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.review.rejected"],
                {"reason": f"reviewer crash: {exc}"},
            ),
        )
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
