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

import logging
from pathlib import Path
from typing import Any

from agents.harness import role_max_turns
from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event, new_task_id
from orchestrator.changeset import (
    changeset_hash,
    snapshot_changes,
)
from orchestrator.classification import (
    resolve_role_turns,
)
from orchestrator.nats_client import connect_js, publish_event
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import (  # noqa: F401  (re-exported)
    _command,
    _has_type,
    _latest_event_id,
    _latest_gate,
    _latest_review,
    _latest_review_hash,
    _latest_review_mode,
    _review_event_id,
    _run_process,
    gate_approved_hash,
)
from orchestrator.pipeline_setup import PipelineSetupMixin
from orchestrator.pipeline_state import (  # noqa: F401  (re-exported)
    PipelineState,
    StateError,
    ensure_checkpoint_matches,
    ensure_strategy_matches,
)
from orchestrator.pipeline_types import PipelinePaths, PipelineResult  # noqa: F401  (re-exported)
from orchestrator.policy import is_valid_task_id
from orchestrator.run_spec import RunSpec
from orchestrator.stages_build import BuildGateMixin
from orchestrator.stages_plan import PlanStageMixin
from orchestrator.stages_review import ReviewStageMixin
from orchestrator.stages_triage import TriageStageMixin
from orchestrator.strategies import (
    CATALOG_VERSION,
    HINT_OVERRIDABLE,
    RESEARCH_MODES,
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
    triage,
)
from orchestrator.worktree import (
    remove_task_metadata,
    remove_worktree,
)

logger = logging.getLogger(__name__)

FACTORY_ROOT = Path(__file__).resolve().parents[1]

# STAGES stays the resume/checkpoint vocabulary. The closed strategy
# catalog (orchestrator.strategies) declares per-strategy stage
# subsequences of this tuple; the two are pinned together by a test.
STAGES: tuple[str, ...] = STRATEGY_STAGES





































class Pipeline(
    PipelineSetupMixin,
    TriageStageMixin,
    PlanStageMixin,
    BuildGateMixin,
    ReviewStageMixin,
    PipelineContextBase,
):
    """One run: one worktree, six stages, one durable checkpoint per stage."""

    def __init__(self, spec: RunSpec | None = None, **kwargs: Any) -> None:
        # One specification for every launcher (orchestrator.run_spec);
        # legacy ``Pipeline(**kwargs)`` construction keeps working for
        # tests and older callers.
        if spec is None:
            spec = RunSpec.from_kwargs(kwargs)
        elif kwargs:
            raise TypeError("Pipeline takes either spec or keyword arguments, not both")
        ticket = spec.ticket
        repo = spec.repo
        nats_url = spec.nats_url
        worktree_root = spec.worktree_root
        max_turns = spec.max_turns
        timeout = spec.timeout
        cleanup = spec.cleanup
        builder = spec.builder
        verifier = spec.verifier
        planner = spec.planner
        tester = spec.tester
        reviewer = spec.reviewer
        researcher = spec.researcher_module
        max_repairs = spec.max_repairs
        apply = spec.apply
        review_mode = spec.review_mode
        task_id = spec.task_id or None
        repair_reason = spec.repair_reason
        repair_of = spec.repair_of
        strategy = spec.strategy
        triage_agent = spec.triage_agent
        research_mode = spec.research_mode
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
        # Provisional resolution before the triage agent runs (catalog v3):
        # the operator hint wins the workflow, hard layer-0 rejects stay
        # terminal, and ``auto`` starts from the implement default until
        # the classification stage resolves the real workflow. The
        # provisional source for a runnable auto run is "triage-agent":
        # _apply_classification may overwrite it with "operator" for an
        # explicit hint, so evidence never claims the deterministic
        # layer decided a workflow the triage agent actually chose.
        if hint != "auto" and decision.outcome == "run":
            resolved_id, source = hint, "operator"
        elif decision.outcome == "run":
            resolved_id, source = "implement", "triage-agent"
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
        if research_mode is None:
            research_mode = "on" if researcher is not None else "auto"
        if research_mode not in RESEARCH_MODES:
            raise ValueError(
                f"unknown research mode: {research_mode!r} "
                f"(expected one of {', '.join(RESEARCH_MODES)})"
            )
        self.research_mode = research_mode
        # --apply against an output/reject terminal is a usage error
        # surfaced before any stage runs (exit 2 at the CLI boundary).
        # The check runs again after classification: an adopted output
        # terminal clears apply with evidence instead of raising here.
        if apply and self.strategy.terminal != "merge":
            raise ContractError(
                f"--apply is not valid with strategy {self.strategy.id!r} "
                f"(terminal {self.strategy.terminal!r})"
            )
        for warning in decision.warnings:
            logger.warning("preflight warning: %s", warning)
        if decision.outcome != "run":
            logger.warning(
                "strategy triage: %s (%s)", decision.outcome, decision.reason_code
            )
        self.nats_url = nats_url
        # Sentinel budgets: None means "operator did not set it" and the
        # classification profile (or the historical default) fills in.
        self.operator_max_turns = max_turns
        self.operator_timeout = timeout
        self.operator_max_repairs = max_repairs
        self.max_turns = max_turns if max_turns is not None else 20
        self.timeout = timeout if timeout is not None else 600
        self.max_repairs = max_repairs if max_repairs is not None else 2
        self.cleanup = cleanup
        self.builder = builder
        self.verifier = verifier
        self.planner = planner
        self.tester = tester
        self.reviewer = reviewer
        self.researcher = researcher
        self.triage_agent = triage_agent or "agents.triage"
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
                remove_task_metadata(self.worktree_root, self.task_id)
            await self.nc.close()

    async def _run_stages(self) -> None:
        handlers = {
            "triage": self._triage_stage,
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
        # after every stage because the triage stage may resolve a new
        # workflow (catalog v3 layer 1). A stage the strategy does not
        # declare (e.g. test under docs) is skipped, never invented.
        # The researcher stage is not part of the implement/docs stage
        # lists: it runs before plan when the classification (or the
        # operator) requires it, and advances to the "research" milestone.
        # Fail closed on resume: a checkpoint past "triage" without a
        # stored classification cannot be trusted.
        if (
            STAGES.index(self.state.stage) > STAGES.index("triage")
            and self.state.classification is None
            and self.state.strategy_catalog_version == CATALOG_VERSION
            and self.state.strategy_id != "reject"
        ):
            raise StateError(
                "checkpoint is past the triage stage but carries no "
                "classification; refusing to resume on guessed evidence"
            )
        current = (
            STAGES.index(self.state.stage) if self.state.stage in STAGES else -1
        )
        while True:
            strategy = get_strategy(self.state.strategy_id)
            if (
                self.state.stage in ("created", "triage")
                and strategy.allow_researcher
                and self._research_required_now()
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

    # -- classification helpers -------------------------------------------

    def _budgets(self) -> tuple[int, int, int]:
        """Resolved (max_turns, timeout, max_repairs) for this run."""
        return (
            self.state.effective_max_turns or self.max_turns,
            self.state.effective_timeout or self.timeout,
            self.state.effective_max_repairs
            if self.state.effective_max_repairs is not None
            else self.max_repairs,
        )

    def _role_turns(self, role: str) -> int:
        if self.state.effort_class:
            # Operator value only when explicitly set; otherwise the
            # effort-class floor decides (resolve_role_turns with None).
            return resolve_role_turns(
                role, self.state.effort_class, self.operator_max_turns
            )
        turns, _timeout, _repairs = self._budgets()
        return role_max_turns(role, turns)

    def _stage_timeout(self) -> int:
        _turns, timeout, _repairs = self._budgets()
        return timeout


    def _research_module(self) -> str:
        return self.researcher or "agents.researcher"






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




    # -- worktree / state --------------------------------------------------

    def _paths(self) -> PipelinePaths:
        assert self.paths is not None
        return self.paths






    # -- stage helpers -----------------------------------------------------


    @property
    def worktree_path(self) -> Path:
        """The open worktree; assigned before any stage handler runs."""
        assert self.worktree is not None
        return self.worktree




    # -- stages ------------------------------------------------------------









