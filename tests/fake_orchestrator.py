"""Test double for ``orchestrator.main`` used by the worker integration test.

It publishes ``factory.task.created`` and exits. Nothing touches a
worktree, so the worker's ack/dedupe/register path can be tested without
running the real pipeline.
"""

from __future__ import annotations

import argparse
import asyncio

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--ticket")
    parser.add_argument("--repo")
    parser.add_argument("--worktree-root")
    return parser.parse_known_args()[0]


async def main() -> None:
    args = parse_args()
    nc, js = await connect_js(args.nats_url)
    try:
        await publish_event(
            js,
            make_event(
                args.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.created"],
                {
                    "ticketPath": args.ticket,
                    "repo": args.repo,
                    "fake": True,
                },
            ),
        )
        await asyncio.sleep(0.2)
    finally:
        await nc.close()


if __name__ == "__main__":
    asyncio.run(main())
