"""Factory orchestrator.

Starts one isolated worktree, then planner, tester, builder, gate, and
reviewer as separate processes. Merge is allowed only after gate.passed
and review.passed appear on the FACTORY stream. The orchestrator never
inspects builder memory.

The pipeline itself lives in :mod:`orchestrator.pipeline`; this module
only parses CLI arguments, runs one pipeline and prints the result.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from pathlib import Path

from dotenv import load_dotenv

from orchestrator.pipeline import (
    FACTORY_ROOT,
    Pipeline,
    PipelineResult,
)
from orchestrator.pipeline import (
    gate_approved_hash as gate_approved_hash,
)
from orchestrator.sandbox import kill_active_processes
from orchestrator.strategies import HINT_IDS, RESEARCH_MODES
from orchestrator.target_contract import ContractError


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Software-factory pipeline MVP")
    parser.add_argument("--ticket", required=True, help="Path to the ticket markdown file")
    parser.add_argument(
        "--task-id",
        default=None,
        help="Pre-assigned task id (the monitor UI knows it before the run starts)",
    )
    parser.add_argument(
        "--repo",
        default=str(FACTORY_ROOT / "examples" / "target"),
        help="Git repo (or directory) the builder worktree is created from",
    )
    parser.add_argument("--nats-url", default=os.environ.get("NATS_URL", "nats://127.0.0.1:4222"))
    parser.add_argument(
        "--max-turns",
        type=int,
        default=int(os.environ["FACTORY_MAX_TURNS"]) if os.environ.get("FACTORY_MAX_TURNS") else None,
        help="Operator turn budget; omit to let the triage classification decide",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=int(os.environ["FACTORY_TIMEOUT_SECONDS"])
        if os.environ.get("FACTORY_TIMEOUT_SECONDS")
        else None,
        help="Per-agent timeout in seconds; omit for classification-derived timeout",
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
        "--triage",
        default="agents.triage",
        help="Triage agent module (-m) or path to a .py script",
    )
    parser.add_argument(
        "--research-mode",
        choices=RESEARCH_MODES,
        default=None,
        help="auto: follow the triage classification; on: always research; off: suppress (except research-only)",
    )
    parser.add_argument(
        "--max-repairs",
        type=int,
        default=int(os.environ["FACTORY_MAX_REPAIRS"]) if os.environ.get("FACTORY_MAX_REPAIRS") else None,
        help="Extra Builder+Gate runs after a gate reject; omit for classification-derived cap",
    )
    parser.add_argument(
        "--review-mode",
        choices=("strict", "demo"),
        default=os.environ.get("FACTORY_REVIEW_MODE", "strict"),
        help="strict: live review required; demo: opt-in pass without a key",
    )
    parser.add_argument(
        "--repair-reason",
        default=None,
        help="Seed the first builder attempt with a human repair reason",
    )
    parser.add_argument(
        "--repair-of",
        default=None,
        help="Task id this run continues as a manual repair",
    )
    parser.add_argument(
        "--strategy",
        choices=HINT_IDS,
        default="auto",
        help="Operator override: auto (triage agent classifies) or a catalog workflow id",
    )
    return parser.parse_args(argv)


async def run_pipeline(
    ticket: Path | str,
    repo: Path | str,
    nats_url: str,
    worktree_root: Path | str,
    max_turns: int | None,
    timeout: int | None,
    cleanup: bool,
    builder: str,
    verifier: str,
    planner: str,
    tester: str,
    reviewer: str,
    researcher: str | None = None,
    max_repairs: int | None = None,
    apply: bool = False,
    review_mode: str = "strict",
    task_id: str | None = None,
    repair_reason: str | None = None,
    repair_of: str | None = None,
    strategy: str = "auto",
    triage_agent: str | None = None,
    research_mode: str | None = None,
) -> PipelineResult:
    """Run one task through the stage pipeline (see orchestrator.pipeline)."""
    pipeline = Pipeline(
        ticket=ticket,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=max_turns,
        timeout=timeout,
        cleanup=cleanup,
        builder=builder,
        verifier=verifier,
        planner=planner,
        tester=tester,
        reviewer=reviewer,
        researcher=researcher,
        max_repairs=max_repairs,
        apply=apply,
        review_mode=review_mode,
        task_id=task_id,
        repair_reason=repair_reason,
        repair_of=repair_of,
        strategy=strategy,
        triage_agent=triage_agent,
        research_mode=research_mode,
    )
    return await pipeline.execute()


def _print_result(result: PipelineResult, repo: Path) -> None:
    allowed = "yes" if result.exit_code == 0 else "no"
    print()
    print(f"taskId:        {result.task_id}")
    print(f"strategy:      {result.strategy_id} (source: {result.strategy_source})")
    classification = result.classification or {}
    if classification:
        print(f"classified:    {classification.get('artifactType')} · {classification.get('scope')}/{classification.get('risk')} · effort {result.effort_class or classification.get('effortClass')}")
    if result.architecture_shape:
        print(f"architecture:  {result.architecture_shape}")
    print(f"gate:          {result.gate}")
    review_label = result.review
    if result.review == "passed" and result.review_mode == "demo":
        review_label = "passed (demo)"
    print(f"review:        {review_label}")
    print(f"repairs:       {result.repairs}")
    if result.review == "needs_human" or result.triage_outcome == "needs_human":
        print("human:         waiting for a decision in the monitor")
    if result.triage_outcome:
        label = f"triage:        {result.triage_outcome}"
        if result.triage_reason_code:
            label += f" ({result.triage_reason_code})"
        print(label)
    if result.output_artifacts:
        print("output:        ")
        for artifact in result.output_artifacts:
            role = artifact.get("role") or "output"
            path = artifact.get("path") or ""
            digest = str(artifact.get("sha256") or "")[:12]
            print(f"  {role}: {path} sha256={digest}")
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
            f" --task-id {result.task_id}"
        )
        print(
            "Apply dry-run: "
            f"python -m orchestrator.apply --worktree {result.worktree} --repo {repo}"
            f" --task-id {result.task_id} --dry-run"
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
        review_mode=args.review_mode,
        task_id=args.task_id,
        repair_reason=args.repair_reason,
        repair_of=args.repair_of,
        strategy=args.strategy,
        triage_agent=args.triage,
        research_mode=args.research_mode,
    )
    _print_result(result, Path(args.repo))
    return result.exit_code


def _install_termination_handler() -> None:
    """Kill agent/test process groups when the monitor cancels the run.

    Agents and test commands intentionally start their own sessions, so a
    signal to the orchestrator's group would leave them behind. The
    registered PIDs are terminated before the orchestrator exits.
    """
    if os.name == "nt":
        return

    def _terminate(signum, _frame):
        kill_active_processes()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, _terminate)


def main() -> None:
    load_dotenv()
    args = parse_args()
    _install_termination_handler()
    try:
        code = asyncio.run(_amain(args))
    except ContractError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2) from exc
    raise SystemExit(code)


if __name__ == "__main__":
    main()
