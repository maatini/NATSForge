"""LLM-free reviewer used by pipeline tests.

Isolation: own process, no --ticket, no --plan, no --research.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import AGENT_REVIEWER, SUBJECTS, make_event
from orchestrator.changeset import changeset_hash, snapshot_changes
from orchestrator.nats_client import connect_js, publish_event
from orchestrator.outputs import write_output


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--acceptance", type=json.loads)
    parser.add_argument("--architecture", default=None)
    parser.add_argument("--effort", default=None)
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    live_hash = ""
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
        live_hash = changeset_hash(snapshot_changes(Path(args.worktree).resolve()))
        forced = os.environ.get("FAKE_REVIEW", "").lower()
        extra = {}
        if args.acceptance and not os.getenv('FAKE_NO_CRITERIA'):
            statuses = {c['id']: 'VERIFIED' for c in args.acceptance['criteria']}
            statuses.update(json.loads(os.getenv('FAKE_RESULTS','{}')))
            extra['acceptance'] = dict(contractHash=args.acceptance['contractHash'], results=statuses)
        if args.output_dir:
            text = f"fake reviewer transcript\nverdict: {forced or 'pass'}\n"
            artifact = write_output(Path(args.output_dir), "reviewer", "review", text)
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_REVIEWER,
                    SUBJECTS["factory.output.published"],
                    {"role": "reviewer", "kind": "review", **artifact},
                ),
            )
        if forced == "reject":
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_REVIEWER,
                    SUBJECTS["factory.review.rejected"],
                    {"reason": "FAKE_REVIEW=reject", "changesetHash": live_hash},
                ),
            )
            return 1
        if forced in {"needs_human", "needs-human"}:
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_REVIEWER,
                    SUBJECTS["factory.review.needs_human"],
                    {**extra, "reason": "FAKE_REVIEW=needs_human", "changesetHash": live_hash, "requiresDecision": True},
                ),
            )
            return 1
        if forced == "unavailable":
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_REVIEWER,
                    SUBJECTS["factory.review.unavailable"],
                    {"reason": "FAKE_REVIEW=unavailable", "changesetHash": live_hash},
                ),
            )
            return 1
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_REVIEWER,
                SUBJECTS["factory.review.passed"],
                {**extra, "reason": "fake reviewer pass", "changesetHash": live_hash},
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
                {"reason": f"reviewer crash: {exc}", "changesetHash": live_hash},
            ),
        )
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
