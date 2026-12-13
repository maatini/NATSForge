"""LLM-free verifier used by pipeline tests.

Isolation contract (same as the real verifier):
- started as its own process
- no --ticket argument
- does not import agents.builder
- decides the gate from the worktree diff + the frozen test command, plus NATS replay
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

from events.schema import AGENT_VERIFIER, SUBJECTS, make_event
from orchestrator.changeset import changeset_hash, lock_intact, snapshot_changes
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.target_contract import gate_is_green, run_command
from orchestrator.worktree import git_diff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--test-command", action="append", required=True)
    parser.add_argument("--green-exit", action="append", type=int)
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--tester-lock", default=None)
    parser.add_argument("--output-dir", default=None)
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
        command = list(args.test_command)
        greens = args.green_exit or [0]
        result = run_command(worktree, command, timeout=args.timeout)
        output = result.output or result.execution_error or ""
        tests_ok = gate_is_green(command, result, greens)
        live_hash = changeset_hash(snapshot_changes(worktree))
        if args.output_dir:
            artifact = write_output(Path(args.output_dir), "gate", "tests", output)
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_VERIFIER,
                    SUBJECTS["factory.output.published"],
                    {
                        "role": "gate",
                        "kind": "tests",
                        **artifact,
                        "testCommand": command,
                        "exitCode": result.exit_code,
                        "timedOut": result.timed_out,
                    },
                ),
            )
        if forced == "reject" or not tests_ok:
            reason = forced or (output[-800:] or "tests failed")
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_VERIFIER,
                    SUBJECTS["factory.gate.rejected"],
                    {
                        "reason": reason,
                        "testCommand": command,
                        "exitCode": result.exit_code,
                        "changesetHash": live_hash,
                    },
                ),
            )
            return 1
        if args.tester_lock:
            lock_path = Path(args.tester_lock)
            if lock_path.is_file():
                lock = json.loads(lock_path.read_text(encoding="utf-8"))
                violated = lock_intact(worktree, lock)
                if violated:
                    await publish_event(
                        js,
                        make_event(
                            task_id,
                            AGENT_VERIFIER,
                            SUBJECTS["factory.gate.rejected"],
                            {
                                "reason": f"tester lock violated: {violated}",
                                "testCommand": command,
                            "exitCode": result.exit_code,
                                "changesetHash": live_hash,
                            },
                        ),
                    )
                    return 1
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                SUBJECTS["factory.gate.passed"],
                {
                    "reason": "tests passed; events and diff present",
                    "testCommand": command,
                    "exitCode": result.exit_code,
                    "changesetHash": live_hash,
                },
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
