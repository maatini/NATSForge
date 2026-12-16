"""LLM-free planner used by pipeline tests.

Writes a sidecar plan outside the worktree and publishes
factory.plan.published. NATS remains the only evidence log.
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

from events.schema import AGENT_PLANNER, SUBJECTS, make_event, plan_publication
from orchestrator.nats_client import connect_js, publish_event


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--output", required=True)
    parser.add_argument("--research", default=None)
    parser.add_argument("--triage", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--planner-retries", type=int, default=1)
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
    output = Path(args.output)
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.started"],
                {"role": "planner", "pid": os.getpid()},
            ),
        )
        ticket = Path(args.ticket).read_text()
        first = ticket.strip().splitlines()[0] if ticket.strip() else "plan"
        # Echo the triage classification (catalog v3); env overrides let
        # tests exercise the pipeline's mismatch rejection.
        task_class = os.environ.get("FAKE_PLAN_TASK_CLASS", "")
        arch_shape = os.environ.get("FAKE_PLAN_ARCHITECTURE", "")
        if (not task_class or not arch_shape) and getattr(args, "triage", None):
            import json

            try:
                record = json.loads(Path(args.triage).read_text())
            except (OSError, ValueError):
                record = {}
            task_class = task_class or str(record.get("artifactType") or "")
            arch = record.get("architecture") or {}
            arch_shape = arch_shape or str(arch.get("shape") or "")
        task_class = task_class or "existing-change"
        arch_shape = arch_shape or "existing-tree"
        text = (
            "# Plan\n\n"
            "## Task type\n"
            f"task_class: {task_class}\n"
            f"architecture: {arch_shape}\n"
            "existing-change — follow the ticket as a small change.\n\n"
            "## Architecture\n"
            "existing tree: keep the current module layout.\n\n"
            "## Layers\n"
            "not layered because this is not a web-app or service.\n\n"
            "## Simplicity\n"
            "No extra modules, services, or frameworks.\n\n"
            "## Steps\n"
            f"Implement: {first}\n"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(text.encode())
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.plan.published"],
                plan_publication(str(output), text),
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.finished"],
                {"role": "planner", "status": "ok"},
            ),
        )
        print("fake planner: plan published", flush=True)
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_PLANNER,
                SUBJECTS["factory.agent.finished"],
                {"role": "planner", "status": "error", "error": str(exc)},
            ),
        )
        raise
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
