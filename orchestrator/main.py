"""Factory orchestrator.

Starts one isolated worktree, then planner, tester, builder, gate, and
reviewer as separate processes. Merge is allowed only after gate.passed
and review.passed appear on the FACTORY stream. The orchestrator never
inspects builder memory.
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
from orchestrator.apply import ApplyError, apply_changes
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.target_contract import (
    ContractError,
    gate_cli_flags,
    is_green,
    load_contract,
    run_command,
    tester_cli_flags,
)
from orchestrator.worktree import create_worktree, meta_dir, remove_worktree

FACTORY_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class PipelineResult:
    task_id: str
    gate: str
    reason: str
    worktree: Path
    exit_code: int
    review: str = "missing"
    repairs: int = 0
    applied: tuple[str, ...] = ()
    apply_error: str | None = None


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
        "--apply",
        action="store_true",
        help="Copy a passed run's worktree changes into --repo",
    )
    parser.add_argument(
        "--worktree-root",
        default=os.environ.get("FACTORY_WORKTREE_ROOT", str(FACTORY_ROOT / ".factory-worktrees")),
    )
    parser.add_argument(
        "--planner",
        default="agents.planner",
        help="Planner module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--tester",
        default="agents.tester",
        help="Tester module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--builder",
        default="agents.builder",
        help="Builder module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--verifier",
        default="agents.verifier",
        help="Gate/verifier module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--reviewer",
        default="agents.reviewer",
        help="Reviewer module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--researcher",
        nargs="?",
        const="agents.researcher",
        default=None,
        help="Optional researcher module; omit the value to use agents.researcher",
    )
    parser.add_argument(
        "--max-repairs",
        type=int,
        default=int(os.environ.get("FACTORY_MAX_REPAIRS", "2")),
        help="Extra Builder+Gate runs after a gate reject",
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


def _latest_review(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.review.passed"]:
            return "passed", str(event.get("payload", {}).get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.rejected"]:
            return "rejected", str(event.get("payload", {}).get("reason", ""))
    return "missing", "no review event published"


def _has_type(events: list[dict], type_: str) -> bool:
    return any(event["type"] == type_ for event in events)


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
    planner: str,
    tester: str,
    reviewer: str,
    researcher: str | None = None,
    max_repairs: int = 2,
    apply: bool = False,
) -> PipelineResult:
    ticket = Path(ticket).resolve()
    repo = Path(repo).resolve()
    worktree_root = Path(worktree_root)
    task_id = new_task_id()
    contract = load_contract(repo)
    nc, js = await connect_js(nats_url)
    worktree: Path | None = None
    gate = "rejected"
    reason = ""
    review = "missing"
    repairs = 0
    try:
        worktree = create_worktree(repo, task_id, worktree_root)
        sidecar = meta_dir(worktree_root, task_id)
        sidecar.mkdir(parents=True, exist_ok=True)
        plan_path = sidecar / "plan.md"
        research_path = sidecar / "research.md"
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
                    "testCommand": list(contract.command),
                    "greenExitCodes": list(contract.green_exit_codes),
                    "testerWriteRoots": list(contract.write_roots),
                },
            ),
        )

        env = os.environ.copy()
        env["PYTHONPATH"] = str(FACTORY_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["NATS_URL"] = nats_url

        common = [
            "--task-id",
            task_id,
            "--worktree",
            str(worktree),
            "--nats-url",
            nats_url,
            "--max-turns",
            str(max_turns),
        ]

        async def _echo(output: str) -> None:
            if output.strip():
                print(output, end="" if output.endswith("\n") else "\n")

        async def _reject(message: str, role: str | None = None, status: str = "error") -> None:
            nonlocal gate, reason, review
            gate = "rejected"
            reason = message
            review = "missing"
            if role:
                await publish_event(
                    js,
                    make_event(
                        task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.agent.finished"],
                        {"role": role, "status": status, "output": message[-500:]},
                    ),
                )
            await publish_event(
                js,
                make_event(
                    task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.gate.rejected"],
                    {"reason": reason},
                ),
            )

        if researcher:
            r_cmd = _command(researcher) + common + [
                "--ticket",
                str(ticket),
                "--output",
                str(research_path),
            ]
            r_code, r_out, r_timeout = await _run_process(r_cmd, timeout, env)
            await _echo(r_out)
            events = await replay_task_events(js, task_id)
            if r_timeout or r_code != 0 or not _has_type(events, SUBJECTS["factory.research.published"]):
                await _reject(
                    "timeout" if r_timeout else f"researcher exit {r_code}",
                    role="researcher",
                    status="timeout" if r_timeout else "crash",
                )
            else:
                pass

        if gate != "rejected" or reason == "":
            p_cmd = _command(planner) + common + [
                "--ticket",
                str(ticket),
                "--output",
                str(plan_path),
            ]
            if researcher:
                p_cmd += ["--research", str(research_path)]
            p_code, p_out, p_timeout = await _run_process(p_cmd, timeout, env)
            await _echo(p_out)
            events = await replay_task_events(js, task_id)
            if p_timeout or p_code != 0 or not _has_type(events, SUBJECTS["factory.plan.published"]):
                await _reject(
                    "timeout" if p_timeout else f"planner exit {p_code}",
                    role="planner",
                    status="timeout" if p_timeout else "crash",
                )
            else:
                t_cmd = _command(tester) + common + tester_cli_flags(contract) + [
                    "--ticket",
                    str(ticket),
                    "--plan",
                    str(plan_path),
                ]
                if researcher:
                    t_cmd += ["--research", str(research_path)]
                t_code, t_out, t_timeout = await _run_process(t_cmd, timeout, env)
                await _echo(t_out)
                if t_timeout or t_code != 0:
                    await _reject(
                        "timeout" if t_timeout else f"tester exit {t_code}",
                        role="tester",
                        status="timeout" if t_timeout else "crash",
                    )
                elif is_green(run_command(worktree, contract.command)[0], contract.green_exit_codes):
                    await _reject("tester did not leave failing tests")
                else:
                    builder_attempts = 0
                    repair_reason: str | None = None
                    while True:
                        b_cmd = _command(builder) + common + [
                            "--ticket",
                            str(ticket),
                            "--plan",
                            str(plan_path),
                        ]
                        if researcher:
                            b_cmd += ["--research", str(research_path)]
                        if repair_reason:
                            b_cmd += ["--repair-reason", repair_reason]
                        b_code, b_out, b_timeout = await _run_process(b_cmd, timeout, env)
                        await _echo(b_out)
                        builder_attempts += 1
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
                                    {
                                        "role": "builder",
                                        "status": "crash",
                                        "exitCode": b_code,
                                        "output": b_out[-500:],
                                    },
                                ),
                            )

                        v_cmd = _command(verifier) + common + gate_cli_flags(contract)
                        v_code, v_out, v_timeout = await _run_process(v_cmd, timeout, env)
                        await _echo(v_out)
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

                        events = await replay_task_events(js, task_id)
                        gate, reason = _latest_gate(events)
                        if not any(
                            e["type"] in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]}
                            for e in events
                        ):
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

                        if gate == "passed":
                            break
                        if builder_attempts > 0 and repairs < max_repairs:
                            repairs += 1
                            repair_reason = reason
                            await publish_event(
                                js,
                                make_event(
                                    task_id,
                                    AGENT_ORCHESTRATOR,
                                    SUBJECTS["factory.repair.started"],
                                    {"attempt": repairs, "reason": reason},
                                ),
                            )
                            continue
                        break

                    if gate == "passed":
                        rev_cmd = _command(reviewer) + common
                        rev_code, rev_out, rev_timeout = await _run_process(rev_cmd, timeout, env)
                        await _echo(rev_out)
                        if rev_timeout or rev_code not in (0, 1):
                            await publish_event(
                                js,
                                make_event(
                                    task_id,
                                    AGENT_ORCHESTRATOR,
                                    SUBJECTS["factory.agent.finished"],
                                    {
                                        "role": "reviewer",
                                        "status": "timeout" if rev_timeout else "crash",
                                    },
                                ),
                            )
                        events = await replay_task_events(js, task_id)
                        review, review_reason = _latest_review(events)
                        if review == "missing":
                            reason = review_reason or f"reviewer exit {rev_code}"
                            await publish_event(
                                js,
                                make_event(
                                    task_id,
                                    AGENT_ORCHESTRATOR,
                                    SUBJECTS["factory.review.rejected"],
                                    {"reason": reason},
                                ),
                            )
                            review = "rejected"
                        elif review == "rejected":
                            reason = review_reason or reason

        exit_code = 0 if gate == "passed" and review == "passed" else 1
        applied: tuple[str, ...] = ()
        apply_error: str | None = None
        if apply and exit_code == 0:
            try:
                applied = tuple(apply_changes(worktree, repo))
            except ApplyError as exc:
                apply_error = str(exc)
                exit_code = 1
        await publish_event(
            js,
            make_event(
                task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {"gate": gate, "review": review, "reason": reason},
            ),
        )
        return PipelineResult(
            task_id,
            gate,
            reason,
            worktree,
            exit_code,
            review,
            repairs,
            applied,
            apply_error,
        )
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
        return PipelineResult(task_id, "rejected", reason, worktree or Path("."), 1, "missing", repairs)
    finally:
        if cleanup and worktree is not None:
            remove_worktree(repo, worktree, task_id)
        await nc.close()


def _print_result(result: PipelineResult, repo: Path) -> None:
    allowed = "yes" if result.exit_code == 0 else "no"
    print()
    print(f"taskId:        {result.task_id}")
    print(f"gate:          {result.gate}")
    print(f"review:        {result.review}")
    print(f"repairs:       {result.repairs}")
    print(f"reason:        {result.reason}")
    print(f"worktree:      {result.worktree}")
    if result.applied:
        print(f"applied:       {len(result.applied)} file(s) -> {repo}")
    elif result.apply_error:
        print(f"apply:         failed: {result.apply_error}")
    elif allowed == "yes":
        print(
            "Apply:         "
            f"python -m orchestrator.apply --worktree {result.worktree} --repo {repo}"
        )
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
        planner=args.planner,
        tester=args.tester,
        builder=args.builder,
        verifier=args.verifier,
        reviewer=args.reviewer,
        researcher=args.researcher,
        max_repairs=args.max_repairs,
        apply=args.apply,
    )
    _print_result(result, Path(args.repo))
    return result.exit_code


def main() -> None:
    load_dotenv()
    args = parse_args()
    try:
        code = asyncio.run(_amain(args))
    except ContractError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(code)


if __name__ == "__main__":
    main()
