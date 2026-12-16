"""Independent gate agent.

Isolation (enforced, not just documented):

1. The orchestrator starts this file as a *separate process*. It does
   not inherit the builder's Claude session, memory, or PID.
2. There is no `--ticket` CLI flag. The verifier never receives the
   original ticket text from the orchestrator.
3. This module does not import `agents.builder`. It cannot reach the
   builder's functions or closures.
4. In addition to frozen settings and mechanical checks, inputs are: the git worktree (diff + tests) and the NATS
   FACTORY stream (replay of this task's events). JetStream is the
   independent evidence source.

The verifier publishes `factory.verifier.started` and then exactly one
of `factory.gate.passed` / `factory.gate.rejected`. The decision is
deterministic: the frozen test command, a non-empty hashed changeset,
an intact tester lock, and no ignored worktree files beyond the
ephemeral caches and the contract's `ignored_allow` patterns.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from events.diagnostics import valid_detail
from events.schema import AGENT_VERIFIER, SUBJECTS, make_event
from orchestrator.acceptance import mechanical_checks
from orchestrator.changeset import (
    FileEntry,
    PathContract,
    changeset_hash,
    ignored_paths,
    path_violation,
    snapshot_changes,
    valid_scope,
)
from orchestrator.gate_command import run_command
from orchestrator.logsetup import configure_logging
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.target_contract import gate_is_green
from orchestrator.test_contract import load_test_lock, protected_test_rejection

logger = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Factory verifier agent (fresh context)"
    )
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--nats-url", required=True)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument(
        "--strategy", required=True, choices=("implement", "docs", "refactor")
    )
    parser.add_argument("--acceptance", type=json.loads)
    parser.add_argument("--test-command", action="append", required=True)
    parser.add_argument("--green-exit", action="append", type=int)
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--tester-lock", default=None)
    parser.add_argument("--protected-test-root", action="append", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--ignored-allow", action="append", default=None)
    return parser.parse_args(argv)


def _last_changeset(events: list) -> dict | None:
    last_builder = -1
    for index, event in enumerate(events):
        payload = event.get("payload") or {}
        if (
            event.get("type") == SUBJECTS["factory.agent.started"]
            and payload.get("role") == "builder"
        ):
            last_builder = index
    last = None
    window = events[last_builder:] if last_builder >= 0 else events
    for event in window:
        if event.get("type") == SUBJECTS["factory.changeset"]:
            last = event
    if last is None:
        for event in events:
            if event.get("type") == SUBJECTS["factory.changeset"]:
                last = event
    return last


def decide_gate(
    tests_ok: bool,
    entries: Sequence[FileEntry],
    live_hash: str,
    events: list,
    tester_lock: Mapping[str, str] | None,
    ignored: Sequence[str] = (),
    *,
    strategy: str = "implement",
    docs_scope: PathContract | None = None,
) -> tuple[str, str]:
    if not tests_ok:
        return "rejected", "tests failed"
    if strategy not in ("implement", "refactor", "docs"):
        return "rejected", "invalid strategy"
    if violation := path_violation(entries, strategy, docs_scope):
        return "rejected", violation
    return _integrity(entries, live_hash, events, tester_lock, ignored)


def _integrity(
    entries: Sequence[FileEntry], live_hash: str, events: list,
    tester_lock: Mapping[str, str] | None, ignored: Sequence[str],
) -> tuple[str, str]:
    writes = [item for item in entries if item.action != "delete"]
    if not writes:
        return "rejected", "changeset is empty"
    if ignored:
        listed = ", ".join(ignored[:3])
        if len(ignored) > 3:
            listed += ", …"
        return "rejected", f"ignored file in changeset: {listed}"
    event = _last_changeset(events)
    if event is None:
        return "rejected", "changeset missing"
    payload = event.get("payload") or {}
    logged_hash = str(payload.get("hash") or "")
    if not logged_hash or logged_hash != live_hash:
        return "rejected", "changeset hash is stale"
    logged = {
        str(item.get("path")): item
        for item in (payload.get("files") or [])
        if isinstance(item, dict) and item.get("path")
    }
    for item in entries:
        recorded = logged.get(item.path)
        if recorded is None:
            return "rejected", f"changeset missing path {item.path}"
        if (
            recorded.get("digest") != item.digest
            or recorded.get("action") != item.action
        ):
            return "rejected", f"changeset digest mismatch for {item.path}"
    if tester_lock:
        by_path = {item.path: item for item in entries}
        for path in sorted(tester_lock):
            current = by_path.get(path)
            if current is None:
                continue
            if current.action == "delete" or current.digest != tester_lock[path]:
                return "rejected", f"tester lock violated: {path}"
    return "passed", "tests passed; changeset matches"


def evaluate_worktree(
    worktree: Path,
    tests_ok: bool,
    events: list,
    lock: dict[str, str] | None,
    *,
    strategy: str,
    ignored_allow: Sequence[str] = (),
    request: dict | None = None,
    protected_roots: Sequence[str] = (),
) -> tuple[str, str, str, dict]:
    """Check the post-test snapshot against the pre-test evidence and contract."""
    entries = snapshot_changes(worktree)
    live_hash = changeset_hash(entries)
    ignored = ignored_paths(worktree, tuple(ignored_allow))
    if request and request["strategy"] != strategy:
        raise ValueError("acceptance strategy mismatch")
    extra: dict = {}
    if lock is not None and (rejection := protected_test_rejection(worktree, lock, protected_roots)):
        return "rejected", rejection, live_hash, extra
    if strategy not in ("implement", "refactor", "docs"):
        return "rejected", "invalid strategy", live_hash, extra
    scope = request["paths"] if request else None
    violation = path_violation(entries, strategy, scope)
    gate, reason = _integrity(entries, live_hash, events, lock, ignored)
    if violation:
        if (strategy == "docs" and scope and valid_scope(scope, strategy)
                and gate == "passed" and tests_ok):
            extra["failureCode"] = "docs-scope"
        return "rejected", violation, live_hash, extra
    if gate == "passed" and not tests_ok:
        return "rejected", "tests failed", live_hash, {"failureCode": "tests"}
    if gate == "passed" and request:
        proof = mechanical_checks(worktree, entries, request)
        for check in request["checks"]:
            if check["required"] and proof["results"][check["id"]] != "VERIFIED":
                gate, reason = "rejected", f"FAILED criterion: {check['id']}"
                extra["failureCode"] = "criterion"
                detail = dict(scope=request['contractHash'], ids=sorted(
                    c['id'] for c in request['checks']
                    if c['required'] and proof['results'][c['id']] != 'VERIFIED'))
                if valid_detail('criterion', detail):
                    extra['failureDetail'] = detail
                break
        else:
            extra["acceptance"] = proof
    return gate, reason, live_hash, extra


async def run_verifier(args: argparse.Namespace) -> int:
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
        lock = None
        if args.tester_lock:
            lock = load_test_lock(Path(args.tester_lock))
            if rejection := protected_test_rejection(worktree, lock, args.protected_test_root or ()):
                await publish_event(
                    js, make_event(task_id, AGENT_VERIFIER, SUBJECTS["factory.gate.rejected"],
                                   {"reason": rejection,
                                    "changesetHash": changeset_hash(snapshot_changes(worktree))}),
                )
                return 1
        command = list(args.test_command)
        greens = args.green_exit or [0]
        result = run_command(worktree, command, timeout=args.timeout)
        output = result.output or result.execution_error or ""
        tests_ok = gate_is_green(command, result, greens)
        gate, reason, live_hash, extra = evaluate_worktree(
            worktree, tests_ok, events, lock,
            strategy=args.strategy, ignored_allow=args.ignored_allow or (),
            request=getattr(args, "acceptance", None),
            protected_roots=args.protected_test_root or (),
        )
        if extra.get("failureCode") == "tests":
            if result.execution_error is not None or result.timed_out or result.exit_code != 1:
                extra.pop("failureCode")
            elif detail := getattr(result, 'failure_detail', None):
                extra['failureDetail'] = detail
            reason = (f"test command failed to execute: {result.execution_error}"
                      if result.execution_error is not None else f"tests failed:\n{output[-2000:]}")
        if args.output_dir:
            try:
                artifact = write_output(Path(args.output_dir), "gate", "tests", output)
            except OSError as exc:
                logger.warning("could not store test output: %s", exc)
            else:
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
        subject = (
            SUBJECTS["factory.gate.passed"]
            if gate == "passed"
            else SUBJECTS["factory.gate.rejected"]
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_VERIFIER,
                subject,
                {
                    "reason": reason,
                    "eventCount": len(events),
                    "changesetHash": live_hash,
                    "testCommand": command,
                    "exitCode": result.exit_code,
                    **extra,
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
        logger.error(f"verifier failed: {exc}")
        return 1
    finally:
        await nc.close()


def main() -> None:
    configure_logging()
    raise SystemExit(asyncio.run(run_verifier(parse_args())))


if __name__ == "__main__":
    main()
