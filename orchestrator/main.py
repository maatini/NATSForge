"""Factory orchestrator.

Starts one isolated worktree, then planner, tester, builder, gate, and
reviewer as separate processes. Merge is allowed only after gate.passed
and review.passed and a matching seal appear on the FACTORY stream. The orchestrator never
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

from orchestrator.logsetup import configure_logging
from orchestrator.pipeline import (
    FACTORY_ROOT,
    Pipeline,
    PipelineResult,
)
from orchestrator.pipeline import (
    gate_approved_hash as gate_approved_hash,
)
from orchestrator.run_spec import RunSpec
from orchestrator.sandbox import kill_active_processes
from orchestrator.strategies import HINT_IDS, RESEARCH_MODES, get_strategy
from orchestrator.target_contract import ContractError


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Software-factory pipeline MVP")
    parser.add_argument("--ticket", required=True, help="Path to the ticket markdown file")
    parser.add_argument(
        "--task-id",
        default=None,
        help="Pre-assigned task id (the monitor UI knows it before the run starts)",
    )
    parser.add_argument(
        "--repo",
        default=str(FACTORY_ROOT / "targets" / "target"),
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
        help="Discard settled worktree and metadata (no later apply); retain outputs and pending decisions",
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
    # Environment defaults apply to fresh runs. Resume needs to distinguish
    # an explicit default (e.g. --strategy auto) from an omitted flag.
    raw = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(raw)
    args.supplied = frozenset(
        token[2:].split("=", 1)[0].replace("-", "_")
        for token in raw if token.startswith("--")
    )
    return args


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
    return await run_pipeline_spec(
        RunSpec(
            ticket=Path(ticket),
            repo=Path(repo),
            task_id=task_id or "",
            worktree_root=Path(worktree_root),
            nats_url=nats_url,
            max_turns=max_turns,
            timeout=timeout,
            max_repairs=max_repairs,
            cleanup=cleanup,
            apply=apply,
            builder=builder,
            verifier=verifier,
            planner=planner,
            tester=tester,
            reviewer=reviewer,
            researcher_module=researcher,
            review_mode=review_mode,
            repair_reason=repair_reason,
            repair_of=repair_of,
            strategy=strategy,
            triage_agent=triage_agent or "agents.triage",
            research_mode=research_mode,
        )
    )


async def run_pipeline_spec(spec: RunSpec) -> PipelineResult:
    """Run one task from a validated :class:`RunSpec`."""
    return await Pipeline(spec).execute()


def _print_result(result: PipelineResult, repo: Path) -> None:
    from orchestrator.outcome import triage_guidance

    allowed = "yes" if result.merge_allowed else "pending" if result.pending else "no"
    print()
    print(f"taskId:        {result.task_id}")
    print(f"strategy:      {result.strategy_id} (source: {result.strategy_source})")
    classification = result.classification or {}
    if classification:
        print(f"classified:    {classification.get('artifactType')} · {classification.get('scope')}/{classification.get('risk')} · effort {result.effort_class or classification.get('effortClass')}")
    if result.architecture_shape:
        print(f"architecture:  {result.architecture_shape}")
    output_only = get_strategy(result.strategy_id).terminal == "output"
    gate_label = "not run" if output_only else result.gate
    print(f"gate:          {gate_label}")
    review_label = "not run" if output_only else result.review
    if result.review == "passed" and result.review_mode == "demo":
        review_label = "passed (demo)"
    print(f"review:        {review_label}")
    print(f"repairs:       {result.repairs}")
    if result.pending:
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
    guidance = triage_guidance(result.triage_outcome, result.triage_reason_code)
    if guidance and guidance != result.reason:
        print(f"next:          {guidance}")
    removed = result.cleaned_up or (result.cleanup_note and not result.worktree.exists())
    print(f"worktree:      {'removed by --cleanup' if removed else result.worktree}")
    if result.cleanup_note:
        print(f"cleanup:       {result.cleanup_note}")
    elif result.cleaned_up and result.merge_allowed and not result.applied:
        print("cleanup:       later apply is no longer available")
    if result.applied:
        print(f"applied:       {len(result.applied)} file(s) -> {repo}")
    elif result.apply_error:
        print(f"apply:         failed: {result.apply_error}")
    elif result.merge_allowed and not result.cleaned_up and not result.cleanup_note:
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
    if result.handoff:
        print(f"Handoff: {result.handoff}")
    print(f"Merge allowed: {allowed}")


async def _amain(args: argparse.Namespace) -> int:
    result = await run_pipeline_spec(RunSpec.from_namespace(args))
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


def _require_repo(repo: str) -> None:
    """Fail closed before any worktree or NATS connection when repo is missing."""
    path = Path(repo)
    if not path.is_dir():
        print(
            f"repository does not exist: {path}. "
            "Create it with New project or: mise run seed",
            file=sys.stderr,
        )
        raise SystemExit(2)


def main() -> None:
    load_dotenv()
    configure_logging()
    args = parse_args()
    _require_repo(args.repo)
    _install_termination_handler()
    try:
        code = asyncio.run(_amain(args))
    except ContractError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2) from exc
    raise SystemExit(code)


if __name__ == "__main__":
    main()
