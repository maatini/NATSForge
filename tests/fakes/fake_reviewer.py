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

from agents.review_pair import base_commit, current_gate
from events.schema import AGENT_REVIEWER, SUBJECTS, make_event
from orchestrator.changeset import changeset_hash, snapshot_changes
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.review_pair import aggregate_pair, pair_context, review_part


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
        verdict = {"reject": "rejected", "needs-human": "needs_human"}.get(forced, forced or "passed")
        if verdict == "pass":
            verdict = "passed"
        if args.acceptance and "acceptance" in extra and verdict != "unavailable":
            gate = current_gate(await replay_task_events(js, task_id))
            context = pair_context(task_id, gate["eventId"], base_commit(Path(args.worktree)),
                                   live_hash, args.acceptance)
            parsed = dict(verdict=verdict, reason="fake review", changesetHash=live_hash,
                          results=extra["acceptance"]["results"])
            pair = dict(context, reviews=[review_part(context, role, parsed)
                                         for role in ("code", "acceptance")])
            if os.getenv("FAKE_PRODUCT_FINDING") and not any(
                row["type"] == "factory.review.rejected"
                for row in await replay_task_events(js, task_id)
            ):
                criterion = args.acceptance["criteria"][0]["id"]
                product = Path(args.worktree) / "utils.py"
                failure = pair["reviews"][1]
                failure["verdict"] = "rejected"
                failure["results"][criterion] = "FAILED"
                failure["finding"] = dict(criterion=criterion, path="utils.py", line=1,
                                          text=product.read_text().splitlines()[0])
            verdict = aggregate_pair(pair)
            if verdict != "unavailable":
                extra["reviewPair"] = pair
        if verdict == "unavailable":
            extra = {}
        if verdict == "needs_human":
            extra["requiresDecision"] = True
        await publish_event(
            js, make_event(task_id, AGENT_REVIEWER, "factory.review." + verdict,
                           {**extra, "reason": "fake reviewer " + verdict, "changesetHash": live_hash}),
        )
        return 0 if verdict == "passed" else 1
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
