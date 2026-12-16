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
checkpoint still describes the tree. An interrupted apply requires proof
from the target and receipt. A terminal checkpoint returns the recorded
result after reconciling any outstanding completion with JetStream.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from agents.harness import role_max_turns
from events.schema import new_task_id
from orchestrator.apply import incomplete_apply_tasks
from orchestrator.changeset import (
    changeset_hash,
    snapshot_changes,
)
from orchestrator.checkpoint import bind_files, check_files
from orchestrator.classification import (
    resolve_role_turns,
)
from orchestrator.delivery import verify_artifacts
from orchestrator.handoff import local_handoff
from orchestrator.nats_client import connect_js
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
from orchestrator.recovery import RecoveryExpired, remaining, task_owner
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
    next_stage,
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
    """One worktree with a durable checkpoint after each stage."""

    def __init__(self, spec: RunSpec | None = None, **kwargs: Any) -> None:
        # One specification for every launcher (orchestrator.run_spec);
        # legacy ``Pipeline(**kwargs)`` construction keeps working for
        # tests and older callers.
        if spec is None:
            spec = RunSpec.from_kwargs(kwargs)
        elif kwargs:
            raise TypeError("Pipeline takes either spec or keyword arguments, not both")
        self.task_id = spec.task_id or new_task_id()
        if not is_valid_task_id(self.task_id):
            raise ValueError(f"invalid task id: {self.task_id!r}")
        self._configure(spec)
        self.worktree: Path | None = None
        self.sidecar: Path | None = None
        self.paths: PipelinePaths | None = None
        self.state = PipelineState(task_id=self.task_id)
        self.nc: Any = None
        self.js: Any = None
        self.env: dict[str, str] = {}
        self.common: list[str] = []

    def _configure(self, spec: RunSpec) -> None:
        self.spec = spec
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
        repair_reason = spec.repair_reason
        repair_of = spec.repair_of
        strategy = spec.strategy
        triage_agent = spec.triage_agent
        research_mode = spec.research_mode
        self.ticket = Path(ticket).resolve()
        self.repo = Path(repo).resolve()
        self.worktree_root = Path(worktree_root)
        self.original_ticket = self.ticket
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
            self.ticket_bytes = self.ticket.read_bytes()
            ticket_text = self.ticket_bytes.decode("utf-8")[:200_000]
        except (OSError, UnicodeDecodeError):
            self.ticket_bytes = None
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
        self.strategy_id = resolved_id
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
        if (apply and self.strategy.terminal != "merge"
                and not PipelinePaths.for_task(self.worktree_root, self.task_id).state.exists()):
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

    # -- run ---------------------------------------------------------------

    async def execute(self) -> PipelineResult:
        try:
            with task_owner(self.worktree_root, self.task_id):
                return await self._execute_owned()
        except (StateError, OSError) as exc:
            return self._result(error=str(exc))

    async def _execute_owned(self) -> PipelineResult:
        try:
            self.nc, self.js = await connect_js(self.nats_url)
        except Exception:
            return self._result(error='JetStream connection unavailable; admission unconfirmed')
        self.worktree = None
        self.completion_seen = False
        try:
            try:
                self.worktree = await self._open_worktree()
            except Exception as exc:
                # A failed admission cannot append evidence to the old run.
                return self._result(error=f"orchestrator error: {exc}. Use a new task ID.")
            try:
                self._prepare_env()
                if self.state.completion is not None and not self.state.delivered:
                    # Only reconcile this attempt. Even a retryable failure must
                    # be reported before a later invocation can retry its stage.
                    await self._publish_completed()
                elif self.state.recovery.get('stop') and not self.state.completion:
                    return self._result(error='interrupted stop; inspect checkpoint and task evidence')
                elif self.state.stage != "done" and not self.state.recovery.get('stop'):
                    await self._execute_attempt()
                    await self._publish_completed()
            except Exception as exc:
                detail = str(exc) or type(exc).__name__
                if self.state.completion is not None:
                    return self._result(error=(
                        "completion delivery unconfirmed; reconcile with the same task ID"
                    ))
                return self._result(error=f"orchestrator error: {detail}")
            result = self._result()
            if self.cleanup and self.state.stage == "done" and self.state.delivered:
                self._cleanup_completed(result)
            return result
        finally:
            try:
                await self.nc.close()
            except Exception:
                logger.warning('JetStream connection close failed')

    def _cleanup_completed(self, result: PipelineResult) -> None:
        """Only discard settled results that no longer need local evidence."""
        if result.pending or result.triage_outcome == "needs_human":
            result.cleanup_note = "cleanup deferred: human action required"
            return
        if get_strategy(result.strategy_id).terminal == "output" and result.output_artifacts:
            result.cleanup_note = "cleanup deferred: output files retained"
            return
        if result.exit_code and self.state.recovery.get('stop'):
            result.cleanup_note = 'cleanup deferred: unresolved task evidence retained'
            return
        sidecar = self._paths().sidecar
        try:
            if (self.state.applying or result.apply_error is not None
                    or self.task_id in incomplete_apply_tasks(self.repo)):
                result.cleanup_note = "cleanup deferred: check apply recovery"
                return
            remove_worktree(self.repo, result.worktree, self.task_id)
            if result.worktree.exists():
                raise OSError(f"worktree retained at {result.worktree}")
            remove_task_metadata(self.worktree_root, self.task_id)
            if sidecar.exists():
                raise OSError(f"metadata retained at {sidecar}")
        except OSError as exc:
            result.cleanup_note = f"cleanup incomplete: {exc}; inspect {sidecar} before retrying"
            result.exit_code = 1
            return
        result.cleaned_up = True

    async def _execute_attempt(self) -> None:
        if self.state.delivered:
            await self._remember_history()
            self.state.completion = None
            self.state.delivered = self.completion_seen = False
            self.state.reason = ""
            self.state.save(self._paths().state)
        try:
            if self.triage.outcome != "run":
                self.current_stage = 'preflight'
                await self._publish_triage_terminal()
            else:
                await self._run_stages()
        except RecoveryExpired as exc:
            # Never grant a milestone or spend a pending repair on deadline expiry.
            if self.state.completion or self.state.applying:
                raise
            self.state.repairs = max(0, self.state.builder_attempts - 1)
            self.state.recovery['stop'] = 'deadline'
            await self._reject(str(exc))
            await self._remember_history()
            self._advance('done')
        except Exception as exc:
            if self.state.completion or self.state.applying or isinstance(exc, StateError):
                raise
            # Reuse the last durable milestone. Never checkpoint an unfinished
            # stage's mutated files or a partially resolved classification.
            self.state = PipelineState.load(self._paths().state)
            self.state.reason = f"orchestrator error: {exc}"
        if self.state.completion is None:
            await self._remember_history()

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
        if self.state.triage_outcome == "needs_human":
            self._advance("done")
            return
        if self.state.stage == "sealed":
            # Review is already done and sealed; finish the pending apply.
            await self._apply_sealed()
            self._advance("done")
            return
        if (
            STAGES.index(self.state.stage) >= STAGES.index("triage")
            and self.state.classification is None
            and self.state.strategy_catalog_version == CATALOG_VERSION
            and self.state.strategy_id != "reject"
        ):
            raise StateError(
                "checkpoint is at or past the triage stage but carries no "
                "classification; refusing to resume on guessed evidence"
            )
        while True:
            # Triage may change both the workflow and the research budget.
            stage = next_stage(
                get_strategy(self.state.strategy_id),
                self.state.stage,
                self._research_required_now(),
            )
            if stage is None:
                self._advance("done")
                return
            self.current_stage = stage
            if not await handlers[stage]():
                if self.state.recovery and self.state.stage != 'done' and not self.state.recovery['stop']:
                    self.state.recovery['stop'] = 'rejected'
                if stage == "build_gate" and self.state.builder_attempts:
                    await self._remember_history()
                    self._advance("done")
                return
            await self._remember_history()
            self._advance(stage)

    def _advance(self, stage: str) -> None:
        """Checkpoint: hash the worktree and record the completed milestone."""
        self.state.changeset_hash = changeset_hash(snapshot_changes(self.worktree_path))
        if self.state.order:
            paths = self._paths()
            required = {
                "triage": (paths.triage.name, paths.architecture.name),
                "research": (paths.research.name,),
                "plan": (paths.plan.name,),
                "test": (paths.lock.name,),
            }
            bind_files(self.state, paths, *required.get(stage, ()))
            check_files(self.state, paths)
            if stage == "done":
                verify_artifacts(self.state, paths, self.worktree_path)
        if self.state.recovery:
            self.state.recovery["active"] = None
            if stage != 'done' and not self.state.recovery['stop']:
                self.state.recovery['milestone'] = stage
        self.state.stage = stage
        if stage == "done":
            self.state.completion = self._completion_event()
            self.state.delivered = False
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
        if role in self.state.roles:
            return int(self.state.roles[role]["turns"])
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
        return remaining(self.state, timeout)

    def _research_module(self) -> str:
        return self.researcher or "agents.researcher"

    def _result(self, *, error: str = "") -> PipelineResult:
        state = self.state
        done = state.stage == "done"
        summary = self._classification_dict()
        outcome = state.outcome(aborted=bool(error))
        reason = error or state.reason or state.triage_reason
        if (done and not reason and not outcome.success
                and get_strategy(state.strategy_id).terminal == "output"):
            reason = "incomplete output artifacts"
        return PipelineResult(
            task_id=self.task_id,
            gate=state.gate,
            reason=reason,
            worktree=self.worktree or Path("."),
            exit_code=0 if outcome.success else 1,
            review=state.review,
            repairs=state.repairs,
            applied=state.applied,
            apply_error=state.apply_error,
            review_mode=state.review_mode,
            strategy_id=state.strategy_id,
            strategy_source=state.strategy_source,
            triage_outcome=state.triage_outcome,
            triage_reason_code=state.triage_reason_code,
            output_artifacts=() if error else state.output_artifacts,
            classification=summary,
            effort_class=state.effort_class,
            architecture_shape=(summary or {}).get("architectureShape", ""),
            merge_allowed=outcome.merge_allowed,
            pending=outcome.pending,
            handoff=(local_handoff(self.task_id, state, self.current_stage) if error
                     else (state.completion or {}).get('payload', {}).get('handoff', '')),
        )

    def _paths(self) -> PipelinePaths:
        assert self.paths is not None
        return self.paths

    @property
    def worktree_path(self) -> Path:
        """The open worktree; assigned before any stage handler runs."""
        assert self.worktree is not None
        return self.worktree
