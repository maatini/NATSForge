"""Shared attribute/method surface for the pipeline stage mixins.

Stage modules (pipeline_setup, stages_*) hold the Pipeline methods
verbatim; they inherit this base so cross-stage calls and the many
self.* attributes type-check without importing the facade.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orchestrator.classification import Classification, RepoSignals
from orchestrator.pipeline_state import PipelineState
from orchestrator.pipeline_types import PipelinePaths, PipelineResult


class PipelineContextBase:
    apply: Any
    builder: Any
    cleanup: Any
    common: Any
    contract: Any
    env: Any
    js: Any
    max_repairs: Any
    max_turns: Any
    nats_url: Any
    nc: Any
    operator_max_repairs: Any
    operator_max_turns: Any
    operator_timeout: Any
    planner: Any
    repair_of: Any
    repair_reason: Any
    repo: Any
    research_mode: Any
    researcher: Any
    review_mode: Any
    reviewer: Any
    sidecar: Any
    strategy: Any
    strategy_hint: Any
    strategy_id: Any
    strategy_source: Any
    task_id: Any
    tester: Any
    ticket: Any
    timeout: Any
    triage: Any
    triage_agent: Any
    verifier: Any
    worktree: Any
    worktree_root: Any
    state: PipelineState
    paths: PipelinePaths | None

    @property
    def worktree_path(self) -> Path:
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

    def _load_contract_for_triage(self):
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

    def _result(self) -> PipelineResult:
        raise NotImplementedError

    def _terminal_result(self) -> PipelineResult:
        raise NotImplementedError

    def _paths(self) -> PipelinePaths:
        raise NotImplementedError

