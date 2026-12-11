"""Stage-based, resumable factory pipeline.

``run_pipeline`` in :mod:`orchestrator.main` is a thin wrapper around
:class:`Pipeline`. A run advances through :data:`STAGES`; ``state.stage``
names the last **completed** milestone. After every completed stage the
pipeline stores the worktree changeset hash and the milestone next to it
in ``_meta/<task>/state.json``. A restart with the same task id skips
every milestone at or before ``state.stage`` and refuses to continue
when the worktree no longer matches that checkpoint (fail closed).

A crash inside a stage that already changed the worktree (for example
while the builder runs) therefore blocks a resume until the worktree is
restored. That is intentional: evidence is reused only while the
checkpoint still describes the tree. ``state.stage == "sealed"`` redoes
the pending apply only, ``"done"`` returns the recorded result without
publishing new events.

Events, the gate/review protocol and :class:`PipelineResult` are
unchanged; this module only moves the previous inline behaviour into
named stages.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from agents.harness import DEFAULT_MAX_TURNS
from agents.plan_schema import (
    format_plan_schema_reason,
    strategy_line,
    validate_plan,
)
from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event, new_task_id
from orchestrator.apply import (
    ApplyError,
    Receipt,
    apply_changes,
    load_receipt,
    write_receipt,
)
from orchestrator.changeset import (
    changeset_hash,
    freeze_paths,
    lock_after_tester,
    snapshot_baseline,
    snapshot_changes,
)
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.policy import is_valid_task_id
from orchestrator.sandbox import run_process
from orchestrator.strategies import (
    CATALOG_VERSION,
    HINT_OVERRIDABLE,
    PLANNER_REASON_CODES,
    Strategy,
    UnknownStrategyError,
    get_strategy,
    is_valid_hint,
)
from orchestrator.strategies import (
    STAGES as STRATEGY_STAGES,
)
from orchestrator.target_contract import (
    ContractError,
    TriageDecision,
    gate_cli_flags,
    is_green,
    load_contract,
    run_command,
    test_command_flags,
    tester_cli_flags,
    triage,
)
from orchestrator.worktree import (
    create_worktree,
    meta_dir,
    remove_worktree,
    worktree_path,
)

FACTORY_ROOT = Path(__file__).resolve().parents[1]

# STAGES stays the resume/checkpoint vocabulary. The closed strategy
# catalog (orchestrator.strategies) declares per-strategy stage
# subsequences of this tuple; the two are pinned together by a test.
STAGES: tuple[str, ...] = STRATEGY_STAGES

STATE_FILE = "state.json"


class StateError(ValueError):
    """The checkpoint on disk is unreadable or does not match this run."""


@dataclass
class PipelineState:
    """Durable progress of one task, stored next to the worktree."""

    task_id: str
    stage: str = "created"
    changeset_hash: str = ""
    gate: str = "rejected"
    reason: str = ""
    review: str = "missing"
    review_hash: str = ""
    review_mode: str = ""
    repairs: int = 0
    builder_attempts: int = 0
    attempt_repair_reason: str | None = None
    applied: tuple[str, ...] = ()
    apply_error: str | None = None
    strategy_id: str = "implement"
    strategy_catalog_version: int = CATALOG_VERSION
    strategy_hint: str = "auto"
    strategy_source: str = "deterministic"
    triage_outcome: str = ""
    triage_reason_code: str = ""
    triage_reason: str = ""
    baseline_exit_code: int | None = None
    output_artifacts: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "stage": self.stage,
            "changesetHash": self.changeset_hash,
            "gate": self.gate,
            "reason": self.reason,
            "review": self.review,
            "reviewHash": self.review_hash,
            "reviewMode": self.review_mode,
            "repairs": self.repairs,
            "builderAttempts": self.builder_attempts,
            "attemptRepairReason": self.attempt_repair_reason,
            "applied": list(self.applied),
            "applyError": self.apply_error,
            "strategyId": self.strategy_id,
            "strategyCatalogVersion": self.strategy_catalog_version,
            "strategyHint": self.strategy_hint,
            "strategySource": self.strategy_source,
            "triageOutcome": self.triage_outcome,
            "triageReasonCode": self.triage_reason_code,
            "triageReason": self.triage_reason,
            "baselineExitCode": self.baseline_exit_code,
            "outputArtifacts": [dict(item) for item in self.output_artifacts],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PipelineState:
        if not isinstance(data, dict):
            raise StateError("pipeline state must be a JSON object")
        task_id = data.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            raise StateError("pipeline state has no taskId")
        stage = data.get("stage", "created")
        if stage not in STAGES:
            raise StateError(f"unknown pipeline stage: {stage!r}")
        applied = data.get("applied") or []
        if not isinstance(applied, list) or not all(isinstance(item, str) for item in applied):
            raise StateError("pipeline state 'applied' must be a list of paths")
        repairs = data.get("repairs", 0)
        builder_attempts = data.get("builderAttempts", 0)
        for name, value in (("repairs", repairs), ("builderAttempts", builder_attempts)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise StateError(f"pipeline state {name!r} must be an integer")
        raw_version = data.get("strategyCatalogVersion", 0)
        if isinstance(raw_version, bool) or not isinstance(raw_version, int):
            raise StateError("pipeline state 'strategyCatalogVersion' must be an integer")
        raw_artifacts = data.get("outputArtifacts") or []
        if not isinstance(raw_artifacts, list) or not all(
            isinstance(item, dict) for item in raw_artifacts
        ):
            raise StateError("pipeline state 'outputArtifacts' must be a list of objects")
        baseline_code = data.get("baselineExitCode")
        if baseline_code is not None and (
            isinstance(baseline_code, bool) or not isinstance(baseline_code, int)
        ):
            raise StateError("pipeline state 'baselineExitCode' must be an integer or null")
        return cls(
            task_id=task_id,
            stage=stage,
            changeset_hash=_text(data, "changesetHash"),
            gate=_text(data, "gate") or "rejected",
            reason=_text(data, "reason"),
            review=_text(data, "review") or "missing",
            review_hash=_text(data, "reviewHash"),
            review_mode=_text(data, "reviewMode"),
            repairs=repairs,
            builder_attempts=builder_attempts,
            attempt_repair_reason=_optional_text(data, "attemptRepairReason"),
            applied=tuple(applied),
            apply_error=_optional_text(data, "applyError"),
            strategy_id=_text(data, "strategyId") or "implement",
            strategy_catalog_version=raw_version,
            strategy_hint=_text(data, "strategyHint") or "auto",
            strategy_source=_text(data, "strategySource") or "deterministic",
            triage_outcome=_text(data, "triageOutcome"),
            triage_reason_code=_text(data, "triageReasonCode"),
            triage_reason=_text(data, "triageReason"),
            baseline_exit_code=baseline_code,
            output_artifacts=tuple(dict(item) for item in raw_artifacts),
        )

    @classmethod
    def load(cls, path: Path | str) -> PipelineState:
        """Read a checkpoint; raises FileNotFoundError or StateError."""
        source = Path(path)
        raw = source.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise StateError(f"invalid pipeline state in {source}: {exc}") from exc
        return cls.from_dict(data)

    def save(self, path: Path | str) -> None:
        """Write the checkpoint atomically (temp file + replace)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def _text(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise StateError(f"pipeline state {key!r} must be a string")
    return value


def _optional_text(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise StateError(f"pipeline state {key!r} must be a string or null")
    return value


def ensure_checkpoint_matches(state: PipelineState, worktree: Path) -> None:
    """Fail closed when the worktree differs from the last checkpoint."""
    if state.stage == "created":
        return
    current = changeset_hash(snapshot_changes(worktree))
    if state.changeset_hash != current:
        raise RuntimeError("worktree changed since checkpoint")


def ensure_strategy_matches(state: PipelineState, hint: str) -> None:
    """Fail closed on a strategy or catalog-version mismatch at resume.

    A legacy checkpoint (no strategy fields, catalog version 0) may
    finish only as ``implement``; anything else fails closed.
    """
    if state.strategy_catalog_version == 0:
        if state.strategy_id != "implement":
            raise StateError(
                "legacy checkpoint carries no strategy; "
                f"refusing to resume as {state.strategy_id!r}"
            )
    elif state.strategy_catalog_version != CATALOG_VERSION:
        raise StateError(
            f"checkpoint catalog version {state.strategy_catalog_version} "
            f"does not match running catalog version {CATALOG_VERSION}"
        )
    if state.strategy_hint != hint:
        raise StateError(
            "resume --strategy hint differs from the recorded hint "
            f"({state.strategy_hint!r} != {hint!r})"
        )


@dataclass(frozen=True)
class PipelinePaths:
    """Sidecar files of one task. None of them live inside the worktree."""

    sidecar: Path
    plan: Path
    research: Path
    lock: Path
    baseline_lock: Path
    outputs: Path
    baseline: Path
    state: Path
    receipt: Path

    @classmethod
    def for_task(cls, worktree_root: Path, task_id: str) -> PipelinePaths:
        sidecar = meta_dir(worktree_root, task_id)
        return cls(
            sidecar=sidecar,
            plan=sidecar / "plan.md",
            research=sidecar / "research.md",
            lock=sidecar / "tester.lock.json",
            baseline_lock=sidecar / "baseline.lock.json",
            outputs=sidecar / "outputs",
            baseline=sidecar / "baseline.json",
            state=sidecar / STATE_FILE,
            receipt=sidecar / "receipt.json",
        )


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
    review_mode: str = ""
    strategy_id: str = "implement"
    strategy_source: str = "deterministic"
    triage_outcome: str = ""
    triage_reason_code: str = ""
    output_artifacts: tuple[dict[str, Any], ...] = ()


def _command(target: str) -> list[str]:
    if target.endswith(".py"):
        return [sys.executable, str(Path(target))]
    return [sys.executable, "-m", target]


async def _run_process(
    cmd: list[str], timeout: int, env: dict[str, str], role: str
) -> tuple[int, str, bool]:
    return await run_process(cmd, timeout, env, role)  # type: ignore[arg-type]


def _latest_gate(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return "passed", str(event.get("payload", {}).get("reason", ""))
        if event["type"] == SUBJECTS["factory.gate.rejected"]:
            return "rejected", str(event.get("payload", {}).get("reason", ""))
    return "rejected", "no gate event published"


def _latest_review(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        payload = event.get("payload") or {}
        if event["type"] == SUBJECTS["factory.review.passed"]:
            return "passed", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.rejected"]:
            return "rejected", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.unavailable"]:
            return "unavailable", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.needs_human"]:
            return "needs_human", str(payload.get("reason", ""))
    return "missing", "no review event published"


def _latest_review_hash(events: list[dict]) -> str:
    """Return changesetHash from the latest review event, or empty."""
    review_types = {
        SUBJECTS["factory.review.passed"],
        SUBJECTS["factory.review.rejected"],
        SUBJECTS["factory.review.unavailable"],
        SUBJECTS["factory.review.needs_human"],
    }
    for event in reversed(events):
        if event["type"] in review_types:
            return str((event.get("payload") or {}).get("changesetHash") or "")
    return ""


def _latest_review_mode(events: list[dict]) -> str:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.review.passed"]:
            return str((event.get("payload") or {}).get("mode") or "")
    return ""


def _has_type(events: list[dict], type_: str) -> bool:
    return any(event["type"] == type_ for event in events)


def _latest_event_id(events: list[dict], type_: str) -> str:
    for event in reversed(events):
        if event["type"] == type_:
            return str(event.get("eventId") or "")
    return ""


def _review_event_id(events: list[dict], review: str) -> str:
    subject = {
        "passed": SUBJECTS["factory.review.passed"],
        "rejected": SUBJECTS["factory.review.rejected"],
        "unavailable": SUBJECTS["factory.review.unavailable"],
        "needs_human": SUBJECTS["factory.review.needs_human"],
    }.get(review)
    return _latest_event_id(events, subject) if subject else ""


def gate_approved_hash(events: list[dict]) -> str:
    """Return changesetHash from the latest factory.gate.passed, or empty."""
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return str((event.get("payload") or {}).get("changesetHash") or "")
    return ""


class Pipeline:
    """One run: one worktree, six stages, one durable checkpoint per stage."""

    def __init__(
        self,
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
        review_mode: str = "strict",
        task_id: str | None = None,
        repair_reason: str | None = None,
        repair_of: str | None = None,
        strategy: str = "auto",
    ) -> None:
        self.ticket = Path(ticket).resolve()
        self.repo = Path(repo).resolve()
        self.worktree_root = Path(worktree_root)
        if task_id is None:
            task_id = new_task_id()
        elif not is_valid_task_id(task_id):
            raise ValueError(f"invalid task id: {task_id!r}")
        self.task_id = task_id
        # Strategy resolution (layers 0+1) runs before any NATS
        # connection, exactly where load_contract/preflight ran before.
        # Deterministic decisions never raise: Pipeline.__init__ cannot
        # publish events, so a reject/needs_human outcome is carried
        # into the run and published as evidence once connected.
        hint = str(strategy or "auto")
        if not is_valid_hint(hint):
            raise UnknownStrategyError(f"unknown strategy: {hint}")
        self.strategy_hint = hint
        try:
            ticket_text = self.ticket.read_text(encoding="utf-8")[:200_000]
        except (OSError, UnicodeDecodeError):
            ticket_text = ""
        self.contract = self._load_contract_for_triage()
        decision = triage(self.repo, ticket_text)
        if hint != "auto" and decision.outcome != "run" and decision.reason_code in HINT_OVERRIDABLE:
            # The operator asserts the Python default is intended.
            decision = TriageDecision(
                "run", None, "", hint, decision.warnings
            )
        if hint != "auto" and decision.outcome == "run":
            resolved_id, source = hint, "operator"
        elif decision.outcome == "run":
            resolved_id, source = "implement", "deterministic"
        elif decision.outcome == "reject":
            resolved_id, source = "reject", "deterministic"
        else:
            resolved_id, source = "implement", "deterministic"
        self.triage = decision
        self.strategy: Strategy = get_strategy(resolved_id)
        self.strategy_source = source
        if decision.outcome != "run":
            self.strategy_id = resolved_id
        elif hint != "auto":
            self.strategy_id = hint
        else:
            self.strategy_id = "implement"
        # --apply against an output/reject terminal is a usage error
        # surfaced before any stage runs (exit 2 at the CLI boundary).
        if apply and self.strategy.terminal != "merge":
            raise ContractError(
                f"--apply is not valid with strategy {self.strategy.id!r} "
                f"(terminal {self.strategy.terminal!r})"
            )
        for warning in decision.warnings:
            print(f"preflight warning: {warning}", file=sys.stderr)
        if decision.outcome != "run":
            print(
                f"strategy triage: {decision.outcome} ({decision.reason_code})",
                file=sys.stderr,
            )
        self.nats_url = nats_url
        self.max_turns = max_turns
        self.timeout = timeout
        self.cleanup = cleanup
        self.builder = builder
        self.verifier = verifier
        self.planner = planner
        self.tester = tester
        self.reviewer = reviewer
        self.researcher = researcher
        self.max_repairs = max_repairs
        self.apply = apply
        self.review_mode = review_mode
        self.repair_reason = repair_reason
        self.repair_of = repair_of

        self.worktree: Path | None = None
        self.sidecar: Path | None = None
        self.paths: PipelinePaths | None = None
        self.state = PipelineState(task_id=task_id)
        self.nc: Any = None
        self.js: Any = None
        self.env: dict[str, str] = {}
        self.common: list[str] = []

    def _load_contract_for_triage(self):
        """Frozen target contract, or the Python default when invalid/missing.

        The triage decision (not this loader) owns the reject outcome;
        the contract is still needed for the ``task.created`` payload on
        the reject path.
        """
        try:
            return load_contract(self.repo)
        except ContractError:
            from orchestrator.target_contract import TargetContract

            return TargetContract(
                command=(sys.executable, "-m", "pytest", "-q"),
                green_exit_codes=(0,),
                write_roots=("tests",),
                tester_red_exit_codes=(0, 5),
            )

    # -- run ---------------------------------------------------------------

    async def execute(self) -> PipelineResult:
        self.nc, self.js = await connect_js(self.nats_url)
        try:
            self.worktree = await self._open_worktree()
            self._prepare_env()
            finished = self.state.stage == "done"
            if not finished and self.triage.outcome != "run":
                # Deterministic reject / needs_human: evidence chain only,
                # zero agent turns. task.created was published (with the
                # triage fields) by _create_worktree before this point.
                await self._publish_triage_terminal()
                return self._terminal_result()
            if not finished:
                await self._run_stages()
                await self._publish_completed()
            return self._result()
        except Exception as exc:
            reason = f"orchestrator error: {exc}"
            # A crash must not rewrite an already published gate result: only
            # a run that never passed the gate gets a gate.rejected here.
            if self.state.gate != "passed":
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.gate.rejected"],
                        {"reason": reason},
                    ),
                )
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.task.completed"],
                    {
                        "gate": self.state.gate,
                        "reason": reason,
                        "strategyId": self.state.strategy_id,
                    },
                ),
            )
            return PipelineResult(
                self.task_id,
                self.state.gate,
                reason,
                self.worktree or Path("."),
                1,
                self.state.review,
                self.state.repairs,
                strategy_id=self.state.strategy_id,
                strategy_source=self.state.strategy_source,
                triage_outcome=self.state.triage_outcome,
                triage_reason_code=self.state.triage_reason_code,
                output_artifacts=self.state.output_artifacts,
            )
        finally:
            if self.cleanup and self.worktree is not None:
                remove_worktree(self.repo, self.worktree, self.task_id)
            await self.nc.close()

    async def _run_stages(self) -> None:
        handlers = {
            "research": self._research,
            "plan": self._plan,
            "test": self._test,
            "build_gate": self._build_gate,
            "review": self._review,
            "sealed": self._seal_apply,
        }
        if self.state.stage == "sealed":
            # Review is already done and sealed; finish the pending apply.
            await self._apply_sealed()
            self._advance("done")
            return
        # The strategy's stage list drives the walk; STAGES stays the
        # checkpoint vocabulary. The walk re-reads the current strategy
        # after every stage because the planner may adopt a new one
        # after the plan stage (layer 2). A stage the strategy does not
        # declare (e.g. test under docs) is skipped, never invented.
        # The optional researcher stage is not part of the implement/docs
        # stage lists: it runs before plan whenever the operator enabled
        # it, and the checkpoint milestone advances to "research".
        current = (
            STAGES.index(self.state.stage) if self.state.stage in STAGES else -1
        )
        while True:
            strategy = get_strategy(self.state.strategy_id)
            if (
                self.state.stage == "created"
                and strategy.allow_researcher
                and self.researcher
            ):
                if await self._research():
                    self._advance("research")
                    current = STAGES.index("research")
                    if self.state.triage_outcome == "needs_human":
                        return
                    continue
                return
            next_stage = None
            for stage in strategy.stages:
                if STAGES.index(stage) > current:
                    next_stage = stage
                    break
            if next_stage is None:
                self._advance("done")
                return
            completed = await handlers[next_stage]()
            if not completed:
                return
            self._advance(next_stage)
            current = STAGES.index(next_stage)
            if self.state.triage_outcome == "needs_human":
                return

    def _advance(self, stage: str) -> None:
        """Checkpoint: hash the worktree and record the completed milestone."""
        self.state.changeset_hash = changeset_hash(snapshot_changes(self.worktree_path))
        self.state.stage = stage
        self.state.save(self._paths().state)

    def _result(self) -> PipelineResult:
        strategy = get_strategy(self.state.strategy_id)
        if strategy.terminal == "output":
            ok = (
                self.state.triage_outcome == ""
                and self.state.stage == "done"
                and self.state.apply_error is None
                and not self.state.reason
            )
            exit_code = 0 if ok else 1
        elif strategy.terminal == "reject":
            exit_code = 1
        else:
            passed = (
                self.state.gate == "passed"
                and self.state.review == "passed"
                and self.state.apply_error is None
                and self.state.triage_outcome == ""
            )
            exit_code = 0 if passed else 1
        return PipelineResult(
            self.task_id,
            self.state.gate,
            self.state.reason,
            self.worktree or Path("."),
            exit_code,
            self.state.review,
            self.state.repairs,
            self.state.applied,
            self.state.apply_error,
            self.state.review_mode,
            strategy_id=self.state.strategy_id,
            strategy_source=self.state.strategy_source,
            triage_outcome=self.state.triage_outcome,
            triage_reason_code=self.state.triage_reason_code,
            output_artifacts=self.state.output_artifacts,
        )

    def _terminal_result(self) -> PipelineResult:
        return PipelineResult(
            self.task_id,
            self.state.gate,
            self.state.reason,
            self.worktree or Path("."),
            1,
            self.state.review,
            self.state.repairs,
            strategy_id=self.state.strategy_id,
            strategy_source=self.state.strategy_source,
            triage_outcome=self.state.triage_outcome,
            triage_reason_code=self.state.triage_reason_code,
            output_artifacts=self.state.output_artifacts,
        )

    async def _publish_triage_terminal(self) -> None:
        """Evidence chain for a deterministic reject / needs_human."""
        decision = self.triage
        self.state.reason = decision.reason
        self.state.gate = "rejected"
        self.state.review = "missing"
        self.state.save(self._paths().state)
        if decision.outcome == "reject":
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.triage.rejected"],
                    {
                        "reasonCode": decision.reason_code,
                        "reason": decision.reason,
                        "strategyId": "reject",
                        "strategyCatalogVersion": CATALOG_VERSION,
                    },
                ),
            )
        payload: dict[str, Any] = {
            "gate": "rejected",
            "review": "missing",
            "reason": decision.reason,
            "strategyId": self.state.strategy_id,
            "triageOutcome": decision.outcome,
            "reasonCode": decision.reason_code,
        }
        if decision.outcome == "needs_human":
            payload["awaitingHuman"] = True
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                payload,
            ),
        )
        self._advance("done")

    async def _publish_triage_decided(
        self,
        *,
        source: str,
        outcome: str,
        reason_code: str | None,
        reason: str,
        suggested: str | None,
    ) -> None:
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.triage.decided"],
                {
                    "strategyId": self.state.strategy_id,
                    "strategyCatalogVersion": CATALOG_VERSION,
                    "source": source,
                    "outcome": outcome,
                    "reasonCode": reason_code,
                    "reason": reason,
                    "suggestedStrategy": suggested,
                    "warnings": list(self.triage.warnings),
                },
            ),
        )

    async def _publish_completed(self) -> None:
        strategy = get_strategy(self.state.strategy_id)
        payload: dict[str, Any] = {
            "gate": self.state.gate,
            "review": self.state.review,
            "reason": self.state.reason,
            "awaitingHuman": self.state.review == "needs_human"
            or self.state.triage_outcome == "needs_human",
            "strategyId": self.state.strategy_id,
        }
        if strategy.terminal == "output":
            payload["outputArtifacts"] = [
                dict(item) for item in self.state.output_artifacts
            ]
        if self.state.triage_outcome:
            payload["triageOutcome"] = self.state.triage_outcome
            payload["reasonCode"] = self.state.triage_reason_code or None
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                payload,
            ),
        )

    # -- worktree / state --------------------------------------------------

    def _paths(self) -> PipelinePaths:
        assert self.paths is not None
        return self.paths

    async def _open_worktree(self) -> Path:
        self.paths = PipelinePaths.for_task(self.worktree_root, self.task_id)
        self.sidecar = self.paths.sidecar
        existing = worktree_path(self.worktree_root, self.task_id)
        if existing.exists():
            return await self._resume_worktree(existing)
        return await self._create_worktree()

    async def _resume_worktree(self, worktree: Path) -> Path:
        """Reopen a previous run: require its checkpoint and an unchanged tree."""
        if not self._paths().state.is_file():
            # Same outcome as before state files existed: do not adopt a tree
            # whose provenance is unknown.
            raise FileExistsError(f"worktree already exists: {worktree}")
        state = PipelineState.load(self._paths().state)
        if state.task_id != self.task_id:
            raise StateError(
                f"pipeline state belongs to {state.task_id!r}, not {self.task_id!r}"
            )
        ensure_strategy_matches(state, self.strategy_hint)
        ensure_checkpoint_matches(state, worktree)
        self.state = state
        return worktree

    async def _create_worktree(self) -> Path:
        paths = self._paths()
        worktree = create_worktree(self.repo, self.task_id, self.worktree_root)
        paths.sidecar.mkdir(parents=True, exist_ok=True)
        paths.baseline.write_text(
            json.dumps(snapshot_baseline(worktree), sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        self.state = PipelineState(
            task_id=self.task_id,
            attempt_repair_reason=self.repair_reason or None,
            strategy_id=self.strategy_id,
            strategy_catalog_version=CATALOG_VERSION,
            strategy_hint=self.strategy_hint,
            strategy_source=self.strategy_source,
            triage_outcome=self.triage.outcome if self.triage.outcome != "run" else "",
            triage_reason_code=self.triage.reason_code or "",
            triage_reason=self.triage.reason,
        )
        # Scoped lookup only: a brand-new task must not trigger a full-stream replay.
        events = await replay_task_events(self.js, self.task_id, include_legacy=False)
        if not _has_type(events, SUBJECTS["factory.task.created"]):
            await self._publish_task_created(worktree)
        if self.repair_reason and not _has_type(events, SUBJECTS["factory.repair.started"]):
            # A manual repair is evidence in its own right: the builder's
            # first attempt receives this reason instead of a gate reject.
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.repair.started"],
                    {
                        "attempt": 0,
                        "reason": self.repair_reason,
                        "manual": True,
                        "repairOf": self.repair_of or "",
                    },
                ),
            )
        self.state.save(paths.state)
        return worktree

    async def _publish_task_created(self, worktree: Path) -> None:
        contract = self.contract
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.created"],
                {
                    "ticketPath": str(self.ticket),
                    "repo": str(self.repo),
                    "worktree": str(worktree),
                    "testCommand": list(contract.command),
                    "greenExitCodes": list(contract.green_exit_codes),
                    "testerRedExitCodes": list(contract.tester_red_exit_codes),
                    "testerWriteRoots": list(contract.write_roots),
                    "repairOf": self.repair_of or "",
                    "strategyId": self.state.strategy_id,
                    "strategyCatalogVersion": CATALOG_VERSION,
                    "strategyHint": self.strategy_hint,
                    **(
                        {
                            "triageOutcome": self.triage.outcome,
                            "triageReasonCode": self.triage.reason_code,
                            "triageReason": self.triage.reason,
                        }
                        if self.triage.outcome != "run"
                        else {}
                    ),
                },
            ),
        )

    def _prepare_env(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(FACTORY_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["NATS_URL"] = self.nats_url
        env["FACTORY_REVIEW_MODE"] = (
            self.review_mode if self.review_mode in {"strict", "demo"} else "strict"
        )
        self.env = env
        self.common = [
            "--task-id",
            self.task_id,
            "--worktree",
            str(self.worktree),
            "--nats-url",
            self.nats_url,
        ]

    # -- stage helpers -----------------------------------------------------

    async def _echo(self, output: str) -> None:
        if output.strip():
            print(output, end="" if output.endswith("\n") else "\n")

    @property
    def worktree_path(self) -> Path:
        """The open worktree; assigned before any stage handler runs."""
        assert self.worktree is not None
        return self.worktree

    async def _publish_changeset(self, stage: str) -> str:
        entries = snapshot_changes(self.worktree_path)
        digest = changeset_hash(entries)
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.changeset"],
                {
                    "stage": stage,
                    "files": [
                        {
                            "path": item.path,
                            "digest": item.digest,
                            "action": item.action,
                        }
                        for item in entries
                    ],
                    "hash": digest,
                },
            ),
        )
        return digest

    async def _record_output(
        self, role: str, output: str, exit_code: int, timed_out: bool
    ) -> None:
        if not output.strip():
            return
        try:
            artifact = write_output(self._paths().outputs, role, "agent", output)
        except OSError as exc:
            print(f"could not store {role} output: {exc}", file=sys.stderr)
            return
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.output.published"],
                {
                    "role": role,
                    "kind": "agent",
                    **artifact,
                    "exitCode": exit_code,
                    "timedOut": timed_out,
                },
            ),
        )

    async def _reject(
        self, message: str, role: str | None = None, status: str = "error"
    ) -> None:
        self.state.gate = "rejected"
        self.state.reason = message
        self.state.review = "missing"
        if role:
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": role, "status": status, "output": message[-500:]},
                ),
            )
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.gate.rejected"],
                {"reason": message},
            ),
        )
        self.state.save(self._paths().state)

    # -- stages ------------------------------------------------------------

    async def _research(self) -> bool:
        if not self.researcher:
            if self.state.strategy_id == "research-only":
                # The strategy requires the researcher; without one the
                # plan sidecar is still a valid output artifact.
                return True
            return True
        cmd = _command(self.researcher) + self.common + [
            "--max-turns",
            str(DEFAULT_MAX_TURNS["researcher"]),
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().research),
        ]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "researcher")
        await self._echo(out)
        await self._record_output("researcher", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if (
            timed_out
            or code != 0
            or not _has_type(events, SUBJECTS["factory.research.published"])
        ):
            await self._reject(
                "timeout" if timed_out else f"researcher exit {code}",
                role="researcher",
                status="timeout" if timed_out else "crash",
            )
            return False
        return True

    async def _plan(self) -> bool:
        cmd = _command(self.planner) + self.common + [
            "--max-turns",
            str(DEFAULT_MAX_TURNS["planner"]),
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().plan),
        ]
        if self.researcher:
            cmd += ["--research", str(self._paths().research)]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "planner")
        await self._echo(out)
        await self._record_output("planner", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if timed_out or code != 0 or not _has_type(events, SUBJECTS["factory.plan.published"]):
            await self._reject(
                "timeout" if timed_out else f"planner exit {code}",
                role="planner",
                status="timeout" if timed_out else "crash",
            )
            return False
        try:
            plan_text = self._paths().plan.read_text(encoding="utf-8")
        except OSError:
            plan_text = ""
        errors = validate_plan(plan_text)
        if errors:
            await self._reject(
                format_plan_schema_reason(errors),
                role="planner",
                status="error",
            )
            return False
        await self._confirm_strategy(plan_text)
        if self.state.triage_outcome == "needs_human":
            return False
        if self.state.strategy_id == "research-only":
            self._collect_output_artifacts()
        return True

    def _collect_output_artifacts(self) -> None:
        artifacts: list[dict[str, Any]] = []
        candidates = (
            ("research", self._paths().research),
            ("plan", self._paths().plan),
        )
        for role, path in candidates:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            artifacts.append(
                {
                    "role": role,
                    "path": str(path),
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "chars": len(text),
                }
            )
        if self.state.strategy_id == "test-only":
            # The tester changeset and its lock are the deliverable of this
            # strategy: record file + digest per entry and the lock file.
            entries = snapshot_changes(self.worktree_path)
            for entry in entries:
                artifacts.append(
                    {
                        "role": "tester",
                        "path": entry.path,
                        "sha256": entry.digest,
                        "chars": 0,
                        "action": entry.action,
                    }
                )
            lock_path = self._paths().lock
            if lock_path.is_file():
                text = lock_path.read_text(encoding="utf-8")
                artifacts.append(
                    {
                        "role": "tester-lock",
                        "path": str(lock_path),
                        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        "chars": len(text),
                    }
                )
        self.state.output_artifacts = tuple(artifacts)

    async def _confirm_strategy(self, plan_text: str) -> None:
        """Planner confirmation of the resolved strategy (layer 2).

        The planner's strategy line may adopt ``docs``/``research-only``
        over an ``implement`` default suggestion, or escalate to
        ``needs_human``. It never produces the terminal reject. An
        explicit operator hint always wins; a planner deviation is then
        only recorded in the plan sidecar (already evidence) plus a
        printed warning.
        """
        line = strategy_line(plan_text)
        planner_id = line.strategy_id
        reason_code = line.reason_code
        current = self.state.strategy_id
        explicit_hint = self.strategy_hint != "auto"

        if planner_id == "reject" and not explicit_hint:
            code = reason_code if reason_code in PLANNER_REASON_CODES else "ambiguous_ticket"
            self.state.triage_outcome = "needs_human"
            self.state.triage_reason_code = code
            self.state.triage_reason = (
                f"planner classified the ticket as reject ({code}); "
                "a human decides whether this run should continue"
            )
            self.state.strategy_source = "planner"
            await self._publish_triage_decided(
                source="planner",
                outcome="needs_human",
                reason_code=code,
                reason=self.state.triage_reason,
                suggested=self.state.strategy_id,
            )
            return

        if (
            planner_id in ("docs", "refactor", "research-only", "test-only")
            and not explicit_hint
            and current == "implement"
        ):
            if planner_id in ("research-only", "test-only"):
                # Output terminals never apply.
                self.apply = False
            self.state.strategy_id = planner_id
            self.state.strategy_source = "planner"
            self.strategy = get_strategy(planner_id)
            await self._publish_triage_decided(
                source="planner",
                outcome="run",
                reason_code=None,
                reason=f"planner adopted strategy {planner_id!r} over the implement default",
                suggested=planner_id,
            )
            return

        if explicit_hint and planner_id and planner_id != current:
            print(
                f"strategy hint {self.strategy_hint!r} wins over planner "
                f"strategy {planner_id!r} (recorded in the plan sidecar)",
                file=sys.stderr,
            )
        if planner_id == current:
            self.state.strategy_source = (
                "operator" if explicit_hint else self.state.strategy_source
            )

    async def _test(self) -> bool:
        contract = self.contract
        # Existing files under the write roots are the test asset: snapshot
        # their digests before the tester runs so a tester that rewrites or
        # deletes them is rejected here instead of locking the damage in.
        existing_before = freeze_paths(self.worktree_path, contract.write_roots)
        cmd = (
            _command(self.tester)
            + self.common
            + tester_cli_flags(contract)
            + test_command_flags(contract)
            + [
                "--max-turns",
                str(DEFAULT_MAX_TURNS["tester"]),
                "--strategy",
                self.state.strategy_id,
                "--ticket",
                str(self.ticket),
                "--plan",
                str(self._paths().plan),
            ]
        )
        if self.researcher:
            cmd += ["--research", str(self._paths().research)]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "tester")
        await self._echo(out)
        await self._record_output("tester", out, code, timed_out)
        if timed_out or code != 0:
            await self._reject(
                "timeout" if timed_out else f"tester exit {code}",
                role="tester",
                status="timeout" if timed_out else "crash",
            )
            return False
        if is_green(
            run_command(self.worktree_path, contract.command, timeout=self.timeout)[0],
            contract.tester_red_exit_codes or contract.green_exit_codes,
        ):
            await self._reject("tester did not leave failing tests")
            return False
        existing_after = freeze_paths(self.worktree_path, contract.write_roots)
        for path in sorted(existing_before):
            if existing_after.get(path) != existing_before[path]:
                await self._reject(f"tester modified existing tests: {path}")
                return False
        await self._publish_changeset("tester")
        lock = lock_after_tester(
            self.worktree_path,
            contract.write_roots,
            snapshot_changes(self.worktree_path),
        )
        self._paths().lock.write_text(
            json.dumps(lock, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        if self.state.strategy_id == "test-only":
            # Confirmed RED is the deliverable: collect the tester changeset
            # and lock digests as output artifacts, then end as output.
            self._collect_output_artifacts()
        return True

    async def _build_gate(self) -> bool:
        contract = self.contract
        strategy = get_strategy(self.state.strategy_id)
        contract_mode = strategy.gate_mode == "contract"
        baseline_mode = strategy.gate_mode == "baseline"
        lock_path: Path | None = None
        if baseline_mode:
            # Refactor protects the existing suite instead of a tester RED:
            # the frozen command must be green on the pristine tree before
            # the builder starts, and the suite files under the write roots
            # are frozen so the builder cannot weaken them afterwards.
            if self.state.baseline_exit_code is None:
                exit_code, output = run_command(
                    self.worktree_path,
                    contract.command,
                    timeout=self.timeout,
                )
                tests_ok = is_green(exit_code, contract.green_exit_codes)
                if exit_code == 5 and any(
                    "pytest" in part for part in contract.command
                ):
                    tests_ok = False
                self.state.baseline_exit_code = exit_code
                self.state.save(self._paths().state)
                if not tests_ok:
                    await self._reject(
                        f"baseline suite is not green: {output[-2000:]}"
                    )
                    return False
            if "." in contract.write_roots:
                # A whole-tree lock would freeze the product code too; the
                # reviewer checklist is the only guard in this case.
                print(
                    "refactor baseline lock skipped: write_roots=['.']",
                    file=sys.stderr,
                )
            else:
                baseline_lock = freeze_paths(
                    self.worktree_path, contract.write_roots
                )
                self._paths().baseline_lock.write_text(
                    json.dumps(baseline_lock, sort_keys=True, indent=2) + "\n",
                    encoding="utf-8",
                )
                lock_path = self._paths().baseline_lock
        while True:
            cmd = (
                _command(self.builder)
                + self.common
                + tester_cli_flags(contract)
                + test_command_flags(contract)
                + [
                    "--max-turns",
                    str(self.max_turns),
                    "--strategy",
                    self.state.strategy_id,
                    "--ticket",
                    str(self.ticket),
                    "--plan",
                    str(self._paths().plan),
                ]
            )
            if self.researcher:
                cmd += ["--research", str(self._paths().research)]
            if self.state.attempt_repair_reason:
                cmd += ["--repair-reason", self.state.attempt_repair_reason]
            code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "builder")
            await self._echo(out)
            await self._record_output("builder", out, code, timed_out)
            self.state.builder_attempts += 1
            builder_failed = bool(timed_out or code != 0)
            await self._publish_changeset("builder")
            if timed_out:
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.agent.finished"],
                        {"role": "builder", "status": "timeout", "output": out[-500:]},
                    ),
                )
            elif code != 0:
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.agent.finished"],
                        {
                            "role": "builder",
                            "status": "crash",
                            "exitCode": code,
                            "output": out[-500:],
                        },
                    ),
                )

            v_cmd = _command(self.verifier) + self.common + gate_cli_flags(contract) + [
                "--timeout",
                str(self.timeout),
                "--output-dir",
                str(self._paths().outputs),
            ]
            if not contract_mode:
                if baseline_mode:
                    # The verifier enforces the baseline lock with the same
                    # --tester-lock contract; no lock when write_roots=['.'].
                    if lock_path is not None:
                        v_cmd += ["--tester-lock", str(lock_path)]
                else:
                    # tester-red mode: the verifier enforces the tester lock.
                    v_cmd += ["--tester-lock", str(self._paths().lock)]
            v_code, v_out, v_timeout = await _run_process(
                v_cmd, self.timeout, self.env, "verifier"
            )
            await self._echo(v_out)
            await self._record_output("verifier", v_out, v_code, v_timeout)
            if v_timeout:
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.agent.finished"],
                        {"role": "verifier", "status": "timeout"},
                    ),
                )

            events = await replay_task_events(self.js, self.task_id)
            self.state.gate, self.state.reason = _latest_gate(events)
            if self.state.gate == "passed" and builder_failed:
                self.state.reason = "builder failed"
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.gate.rejected"],
                        {"reason": self.state.reason},
                    ),
                )
                self.state.gate = "rejected"
            if not any(
                event["type"]
                in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]}
                for event in events
            ):
                self.state.reason = self.state.reason or f"verifier exit {v_code}"
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.gate.rejected"],
                        {"reason": self.state.reason},
                    ),
                )
                self.state.gate = "rejected"

            if self.state.gate == "passed":
                return True
            if self.state.builder_attempts > 0 and self.state.repairs < self.max_repairs:
                self.state.repairs += 1
                self.state.attempt_repair_reason = self.state.reason
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.repair.started"],
                        {"attempt": self.state.repairs, "reason": self.state.reason},
                    ),
                )
                continue
            return False

    async def _review(self) -> bool:
        if self.state.gate != "passed":
            return True
        cmd = _command(self.reviewer) + self.common + [
            "--max-turns",
            str(DEFAULT_MAX_TURNS["reviewer"]),
            "--output-dir",
            str(self._paths().outputs),
        ]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "reviewer")
        await self._echo(out)
        await self._record_output("reviewer", out, code, timed_out)
        if timed_out or code not in (0, 1):
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {
                        "role": "reviewer",
                        "status": "timeout" if timed_out else "crash",
                    },
                ),
            )
        events = await replay_task_events(self.js, self.task_id)
        review, review_reason = _latest_review(events)
        self.state.review_hash = _latest_review_hash(events)
        self.state.review_mode = _latest_review_mode(events)
        if review in {"passed", "needs_human"} and (
            not self.state.review_hash or self.state.review_hash != gate_approved_hash(events)
        ):
            self.state.reason = "review changeset does not match gate"
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.review.unavailable"],
                    {
                        "reason": self.state.reason,
                        "changesetHash": self.state.review_hash,
                    },
                ),
            )
            review = "unavailable"
        elif review == "missing":
            self.state.reason = review_reason or f"reviewer exit {code}"
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.review.unavailable"],
                    {"reason": self.state.reason},
                ),
            )
            review = "unavailable"
        elif review in {"rejected", "unavailable"}:
            self.state.reason = review_reason or self.state.reason
        self.state.review = review
        return True

    async def _seal_apply(self) -> bool:
        if self.state.gate != "passed" or self.state.review not in {
            "passed",
            "needs_human",
        }:
            return True
        events = await replay_task_events(self.js, self.task_id)
        if not _has_type(events, SUBJECTS["factory.run.sealed"]):
            entries = snapshot_changes(self.worktree_path)
            digest = changeset_hash(entries)
            approved = gate_approved_hash(events)
            if not approved or approved != digest:
                # Not sealed: no receipt, no sealed event. Stop here instead
                # of checkpointing a "sealed" stage that never sealed.
                self.state.apply_error = "worktree changed after gate"
                self.state.reason = self.state.apply_error
                return False
            baseline = json.loads(self._paths().baseline.read_text(encoding="utf-8"))
            receipt = Receipt(
                task_id=self.task_id,
                changeset_hash=digest,
                files=entries,
                baseline=baseline,
                gate_event_id=_latest_event_id(events, SUBJECTS["factory.gate.passed"]),
                review_event_id=_review_event_id(events, self.state.review),
                review_verdict=self.state.review,
                target=str(self.repo),
                review_changeset_hash=self.state.review_hash,
            )
            write_receipt(self._paths().receipt, receipt)
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.run.sealed"],
                    {
                        "changesetHash": digest,
                        "gateEventId": receipt.gate_event_id,
                        "reviewEventId": receipt.review_event_id,
                        "reviewVerdict": self.state.review,
                        "reviewChangesetHash": self.state.review_hash,
                        "awaitingHuman": self.state.review == "needs_human",
                        "baselineHash": hashlib.sha256(
                            json.dumps(
                                baseline, sort_keys=True, separators=(",", ":")
                            ).encode()
                        ).hexdigest(),
                    },
                ),
            )
        await self._apply_sealed()
        return True

    async def _apply_sealed(self) -> None:
        """Apply a sealed receipt; safe to call again after a crash."""
        if not self.apply or self.state.review != "passed" or self.state.applied:
            return
        try:
            receipt = load_receipt(self._paths().receipt)
            self.state.applied = tuple(
                apply_changes(self.worktree_path, self.repo, receipt)
            )
        except (ApplyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
            # load_receipt already wraps OSError into ApplyError; snapshot and
            # git failures in verify_worktree surface as PathError (a
            # ValueError) or CalledProcessError. All of them are an apply
            # failure, not an orchestrator crash after sealing.
            self.state.apply_error = str(exc) or exc.__class__.__name__
        self.state.save(self._paths().state)
