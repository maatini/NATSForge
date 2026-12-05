"""LLM-free verifier used by pipeline tests.

Isolation contract (same as the real verifier):
- started as its own process
- no --ticket argument
- does not import agents.builder
- decides the gate from the worktree diff + pytest, plus NATS replay
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from events.schema import AGENT_VERIFIER, SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.worktree import git_diff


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
    worktree = Path(args.worktree)
    try:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.verifier.started"],
                {"worktree": str(worktree), "pid": os.getpid()},
            ),
        )
        events = await replay_task_events(js, task_id)
        _diff = git_diff(worktree)
        assert any(e["type"] == SUBJECTS["factory.agent.started"] for e in events)

        forced = os.environ.get("FAKE_GATE", "").lower()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=worktree,
            text=True,
            capture_output=True,
        )
        tests_ok = proc.returncode == 0
        if forced == "reject" or not tests_ok:
            reason = forced or (proc.stdout + proc.stderr)[-800:]
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_VERIFIER,
                    SUBJECTS["factory.gate.rejected"],
                    {"reason": reason or "tests failed"},
                ),
            )
            return 1
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.gate.passed"],
                {"reason": "pytest passed; events and diff present"},
            ),
        )
        return 0
    except Exception as exc:
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.gate.rejected"],
                {"reason": f"verifier crash: {exc}"},
            ),
        )
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run(parse_args())))


if __name__ == "__main__":
    main()
