"""Shared attribute/method surface for the pipeline stage mixins.

Stage modules (pipeline_setup, stages_*) inherit this base so calls and
self.* attributes type-check without importing the facade.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orchestrator.classification import Classification, RepoSignals
from orchestrator.diagnosis import Finding
from orchestrator.pipeline_state import PipelineState
from orchestrator.pipeline_types import PipelinePaths, PipelineResult
from orchestrator.run_spec import RunSpec
from orchestrator.strategies import Strategy
from orchestrator.target_contract import TargetContract, TriageDecision


class PipelineContextBase:
    completion_seen: bool = False
    finding: Finding | None = None
    current_stage: str = "created"
    spec: RunSpec
    original_ticket: Path
    ticket_bytes: bytes | None
    apply: bool
    builder: str
    cleanup: bool
    common: list[str]
    contract: TargetContract
    env: dict[str, str]
    js: Any
    max_repairs: int
    max_turns: int
    nats_url: str
    nc: Any
    operator_max_repairs: int | None
    operator_max_turns: int | None
    operator_timeout: int | None
    planner: str
    repair_of: str | None
    repair_reason: str | None
    repo: Path
    research_mode: str
    researcher: str | None
    review_mode: str
    reviewer: str
    sidecar: Path | None
    strategy: Strategy
    strategy_hint: str
    strategy_id: str
    strategy_source: str
    task_id: str
    tester: str
    ticket: Path
    timeout: int
    triage: TriageDecision
    triage_agent: str
    verifier: str
    worktree: Path | None
    worktree_root: Path
    state: PipelineState
    paths: PipelinePaths | None

    @property
    def worktree_path(self) -> Path:
        raise NotImplementedError

    def _configure(self, spec: RunSpec) -> None:
        raise NotImplementedError

    def _stage_events(self, history: list[dict]) -> list[dict]:
        """Only evidence after the last checkpoint can satisfy a new stage."""
        return history[len(self.state.evidence):]

    async def _reserve(self, role: str) -> None:
        raise NotImplementedError

    async def _remember_history(self) -> None:
        raise NotImplementedError

    def _completion_event(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _open_worktree(self) -> Path:
        raise NotImplementedError

    async def _resume_worktree(self, worktree: Path) -> Path:
        raise NotImplementedError

    async def _create_worktree(self) -> Path:
        raise NotImplementedError

    async def _publish_task_created(self, worktree: Path) -> None:
        raise NotImplementedError

    def _prepare_env(self) -> None:
        raise NotImplementedError

    async def _echo(self, output: str) -> None:
        raise NotImplementedError

    async def _publish_changeset(self, stage: str) -> str:
        raise NotImplementedError

    async def _record_output(
        self, role: str, output: str, exit_code: int, timed_out: bool
    ) -> None:
        raise NotImplementedError

    async def _reject(
        self, message: str, role: str | None = None, status: str = "error"
    ) -> None:
        raise NotImplementedError

    def _load_contract_for_triage(self) -> TargetContract:
        raise NotImplementedError

    async def _triage_stage(self) -> bool:
        raise NotImplementedError

    def _apply_classification(self, cls: Classification) -> None:
        raise NotImplementedError

    def _classification_dict(self) -> dict[str, Any] | None:
        raise NotImplementedError

    def _classification_signals(self) -> RepoSignals:
        raise NotImplementedError

    def _effort_flag(self, role: str) -> list[str]:
        raise NotImplementedError

    async def _publish_triage_terminal(self) -> None:
        raise NotImplementedError

    async def _publish_triage_decided(
        self,
        *,
        source: str,
        outcome: str,
        reason_code: str | None,
        reason: str,
        suggested: str | None,
    ) -> None:
        raise NotImplementedError

    def _research_required_now(self) -> bool:
        raise NotImplementedError

    async def _research(self) -> bool:
        raise NotImplementedError

    async def _plan(self) -> bool:
        raise NotImplementedError

    def _collect_output_artifacts(self) -> None:
        raise NotImplementedError

    async def _confirm_strategy(self, plan_text: str) -> None:
        raise NotImplementedError

    async def _test(self) -> bool:
        raise NotImplementedError

    async def _build_gate(self) -> bool:
        raise NotImplementedError

    async def _review(self) -> bool:
        raise NotImplementedError

    async def _seal_apply(self) -> bool:
        raise NotImplementedError

    async def _apply_sealed(self) -> None:
        raise NotImplementedError

    async def _publish_completed(self) -> None:
        raise NotImplementedError

    async def execute(self) -> PipelineResult:
        raise NotImplementedError

    async def _run_stages(self) -> None:
        raise NotImplementedError

    def _advance(self, stage: str) -> None:
        raise NotImplementedError

    def _budgets(self) -> tuple[int, int, int]:
        raise NotImplementedError

    def _role_turns(self, role: str) -> int:
        raise NotImplementedError

    def _stage_timeout(self) -> int:
        raise NotImplementedError

    def _research_module(self) -> str:
        raise NotImplementedError

    def _result(self, *, error: str = "") -> PipelineResult:
        raise NotImplementedError

    def _paths(self) -> PipelinePaths:
        raise NotImplementedError
