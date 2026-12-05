"""Independent gate agent.

Isolation (enforced, not just documented):

1. The orchestrator starts this file as a *separate process*. It does
   not inherit the builder's Claude session, memory, or PID.
2. There is no `--ticket` CLI flag. The verifier never receives the
   original ticket text from the orchestrator.
3. This module does not import `agents.builder`. It cannot reach the
   builder's functions or closures.
4. The only inputs are: the git worktree (diff + tests) and the NATS
   FACTORY stream (replay of this task's events). JetStream is the
   independent evidence source.

The verifier publishes `factory.verifier.started` and then exactly one
of `factory.gate.passed` / `factory.gate.rejected`. The decision is
deterministic: the frozen test command, a non-empty diff, and
file.changed coverage.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_VERIFIER, SUBJECTS, make_event
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.target_contract import is_green, run_command
from orchestrator.worktree import git_diff


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Factory verifier agent (fresh context)")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--test-command", action="append", required=True)
    parser.add_argument("--green-exit", action="append", type=int)
    return parser.parse_args(argv)


def _diff_paths(diff: str) -> set[str]:
    paths: set[str] = set()
    for line in diff.splitlines():
        if not line.startswith("diff --git "):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        rel = parts[3]
        if rel.startswith("b/"):
            rel = rel[2:]
        if rel:
            paths.add(rel)
    return paths


def _path_covered(path: str, events: list) -> bool:
    for event in events:
        if event.get("type") != SUBJECTS["factory.file.changed"]:
            continue
        logged = str((event.get("payload") or {}).get("path") or "")
        if not logged:
            continue
        if path == logged or path.endswith(logged) or logged.endswith(path):
            return True
    return False


def decide_gate(tests_ok: bool, diff: str, events: list) -> tuple[str, str]:
    if not tests_ok:
        return "rejected", "tests failed"
    if not (diff or "").strip():
        return "rejected", "diff is empty"
    paths = _diff_paths(diff)
    if not paths:
        return "rejected", "diff is empty"
    missing = [path for path in sorted(paths) if not _path_covered(path, events)]
    if missing:
        return "rejected", f"file.changed missing for {missing[0]}"
    return "passed", "tests passed; events cover the diff"


async def run_verifier(args: argparse.Namespace) -> int:
    load_dotenv()
    worktree = Path(args.worktree).resolve()
    nc, js = await connect_js(args.nats_url)
    task_id = args.task_id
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
        diff = git_diff(worktree)
        command = list(args.test_command)
        greens = args.green_exit or [0]
        exit_code, output = run_command(worktree, command)
        tests_ok = is_green(exit_code, greens)
        gate, reason = decide_gate(tests_ok, diff, events)
        if not tests_ok:
            reason = f"tests failed:\n{output[-2000:]}"
        subject = SUBJECTS["factory.gate.passed"] if gate == "passed" else SUBJECTS["factory.gate.rejected"]
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                subject,
                {
                    "reason": reason,
                    "eventCount": len(events),
                    "diffChars": len(diff),
                    "testCommand": command,
                    "exitCode": exit_code,
                },
            ),
        )
        return 0 if gate == "passed" else 1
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
        print(f"verifier failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await nc.close()


def main() -> None:
    raise SystemExit(asyncio.run(run_verifier(parse_args())))


if __name__ == "__main__":
    main()
