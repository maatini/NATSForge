"""Pipeline path layout and result value objects (extracted from pipeline.py)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orchestrator.worktree import (
    meta_dir,
)

logger = logging.getLogger(__name__)


STATE_FILE = "state.json"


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
    triage: Path
    architecture: Path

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
            triage=sidecar / "triage.json",
            architecture=sidecar / "architecture.md",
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
    classification: dict[str, Any] | None = None
    effort_class: str = ""
    architecture_shape: str = ""
    merge_allowed: bool = False
    pending: bool = False
    cleaned_up: bool = False
    cleanup_note: str = ""
    handoff: str = ""
