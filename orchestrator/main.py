"""Factory orchestrator.

Starts one isolated worktree, then builder and verifier as separate
processes. Merge is allowed only after `factory.gate.passed` appears
on the FACTORY stream. The orchestrator never inspects builder memory.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event, new_task_id
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.worktree import create_worktree, remove_worktree

FACTORY_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class PipelineResult:
    task_id: str
    gate: str
    reason: str
    worktree: Path
    exit_code: int


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Software-factory pipeline MVP")
    parser.add_argument("--ticket", required=True, help="Path to the ticket markdown file")
    parser.add_argument(
        "--repo",
        default=str(FACTORY_ROOT / "examples" / "target"),
        help="Git repo (or directory) the builder worktree is created from",
    )
    parser.add_argument("--nats-url", default=os.environ.get("NATS_URL", "nats://127.0.0.1:4222"))
    parser.add_argument("--max-turns", type=int, default=int(os.environ.get("FACTORY_MAX_TURNS", "20")))
    parser.add_argument(
        "--timeout",
        type=int,
        default=int(os.environ.get("FACTORY_TIMEOUT_SECONDS", "600")),
        help="Per-agent timeout in seconds",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Remove the git worktree after the run",
    )
    parser.add_argument(
        "--worktree-root",
        default=os.environ.get("FACTORY_WORKTREE_ROOT", str(FACTORY_ROOT / ".factory-worktrees")),
    )
    parser.add_argument(
        "--builder",
        default="agents.builder",
        help="Builder module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--verifier",
        default="agents.verifier",
        help="Verifier module (-m) or path to a .py script",
    )
    return parser.parse_args(argv)


def _command(target: str) -> list[str]:
    if target.endswith(".py"):
        return [sys.executable, str(Path(target))]
    return [sys.executable, "-m", target]


async def _run_process(cmd: list[str], timeout: int, env: dict[str, str]) -> tuple[int, str, bool]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        text = (stdout or b"").decode("utf-8", errors="replace")
        return proc.returncode or 0, text, False
    except asyncio.TimeoutError:
        proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass
        return 124, "timeout", True


def _latest_gate(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return "passed", str(event.get("payload", {}).get("reason", ""))
        if event["type"] == SUBJECTS["factory.gate.rejected"]:
            return "rejected", str(event.get("payload", {}).get("reason", ""))
    return "rejected", "no gate event published"


async def run_pipeline(
    ticket: Path | str,
    repo: Path | str,
    nats_url: str,
    worktree_root: Path | str,
    max_turns: int,
    timeout: int,
    cleanup: bool,
    builder: str,
    verifier: str,
) -> PipelineResult:
    ticket = Path(ticket).resolve()
    repo = Path(repo).resolve()
    worktree_root = Path(worktree_root)
    task_id = new_task_id()
    nc, js = await connect_js(nats_url)
    worktree: Path | None = None
    gate = "rejected"
    reason = ""
    try:
        worktree = create_worktree(repo, task_id, worktree_root)
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.created"],
                {
                    "ticketPath": str(ticket),
                    "repo": str(repo),
                    "worktree": str(worktree),
                },
            ),
        )

        env = os.environ.copy()
        env["PYTHONPATH"] = str(FACTORY_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["NATS_URL"] = nats_url

        builder_cmd = _command(builder) + [
            "--task-id",
            task_id,
            "--worktree",
            str(worktree),
            "--ticket",
            str(ticket),
            "--nats-url",
            nats_url,
            "--max-turns",
            str(max_turns),
        ]
        b_code, b_out, b_timeout = await _run_process(builder_cmd, timeout, env)
        if b_timeout:
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": "builder", "status": "timeout", "output": b_out[-500:]},
                ),
            )
        elif b_code != 0:
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": "builder", "status": "crash", "exitCode": b_code, "output": b_out[-500:]},
                ),
            )
        if b_out.strip():
            print(b_out, end="" if b_out.endswith("\n") else "\n")

        verifier_cmd = _command(verifier) + [
            "--task-id",
            task_id,
            "--worktree",
            str(worktree),
            "--nats-url",
            nats_url,
            "--max-turns",
            str(max_turns),
        ]
        # Verifier isolation: the command has no --ticket and is a new process.
        v_code, v_out, v_timeout = await _run_process(verifier_cmd, timeout, env)
        if v_timeout:
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": "verifier", "status": "timeout"},
                ),
            )
        if v_out.strip():
            print(v_out, end="" if v_out.endswith("\n") else "\n")

        events = await replay_task_events(js, task_id)
        gate, reason = _latest_gate(events)
        if not any(e["type"] in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]} for e in events):
            reason = reason or f"verifier exit {v_code}"
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.gate.rejected"],
                    {"reason": reason},
                ),
            )
            gate = "rejected"

        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {"gate": gate, "reason": reason},
            ),
        )
        exit_code = 0 if gate == "passed" else 1
        return PipelineResult(task_id, gate, reason, worktree, exit_code)
    except Exception as exc:
        reason = f"orchestrator error: {exc}"
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.gate.rejected"],
                {"reason": reason},
            ),
        )
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {"gate": "rejected", "reason": reason},
            ),
        )
        return PipelineResult(task_id, "rejected", reason, worktree or Path("."), 1)
    finally:
        if cleanup and worktree is not None:
            remove_worktree(repo, worktree, task_id)
        await nc.close()


def _print_result(result: PipelineResult) -> None:
    allowed = "yes" if result.gate == "passed" else "no"
    print()
    print(f"taskId:        {result.task_id}")
    print(f"gate:          {result.gate}")
    print(f"reason:        {result.reason}")
    print(f"worktree:      {result.worktree}")
    print(f"Merge allowed: {allowed}")


async def _amain(args: argparse.Namespace) -> int:
    result = await run_pipeline(
        ticket=args.ticket,
        repo=args.repo,
        nats_url=args.nats_url,
        worktree_root=args.worktree_root,
        max_turns=args.max_turns,
        timeout=args.timeout,
        cleanup=args.cleanup,
        builder=args.builder,
        verifier=args.verifier,
    )
    _print_result(result)
    return result.exit_code


def main() -> None:
    load_dotenv()
    args = parse_args()
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
