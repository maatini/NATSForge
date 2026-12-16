"""Durable pipeline checkpoint (PipelineState) and its fail-closed checks.

Legacy checkpoints remain readable for inspection. Only bound orders resume."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from orchestrator.changeset import (
    changeset_hash,
    snapshot_changes,
)
from orchestrator.classification import (
    classification_from_dict,
    classification_to_dict,
)
from orchestrator.outcome import Outcome, decide_outcome
from orchestrator.strategies import (
    CATALOG_VERSION,
    STAGES,
)

logger = logging.getLogger(__name__)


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
    recovery: dict[str, Any] = field(default_factory=dict)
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
    classification: dict[str, Any] | None = None
    effort_class: str = ""
    research_required: bool = False
    effective_max_turns: int | None = None
    effective_timeout: int | None = None
    effective_max_repairs: int | None = None

    acceptance: dict[str, Any] = field(default_factory=dict)
    order: dict[str, Any] = field(default_factory=dict)
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    evidence: tuple[str, ...] = ()
    completion: dict[str, Any] | None = None
    delivered: bool = False
    applying: bool = False

    def outcome(self, *, aborted: bool = False) -> Outcome:
        done = self.stage == 'done'
        return decide_outcome(
            strategy_id=self.strategy_id,
            completed=done,
            gate=self.gate,
            review=self.review,
            # Merge workflows can only reach done through _seal_apply.
            # Resume additionally validates the receipt and retained seal.
            sealed=done and self.review in ("passed", "needs_human"),
            triage_outcome=self.triage_outcome,
            artifacts=self.output_artifacts,
            reason=self.reason,
            aborted=aborted,
            apply_error=self.apply_error,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "order": self.order,
            "acceptance": self.acceptance,
            "roles": self.roles,
            "files": self.files,
            "evidence": list(self.evidence),
            "completion": self.completion,
            "delivered": self.delivered,
            "applying": self.applying,
            "taskId": self.task_id,
            "stage": self.stage,
            "changesetHash": self.changeset_hash,
            "gate": self.gate,
            "reason": self.reason,
            "review": self.review,
            "reviewHash": self.review_hash,
            "reviewMode": self.review_mode,
            "recovery": self.recovery,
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
            "classification": (
                dict(self.classification) if self.classification is not None else None
            ),
            "effortClass": self.effort_class,
            "researchRequired": self.research_required,
            "effectiveMaxTurns": self.effective_max_turns,
            "effectiveTimeout": self.effective_timeout,
            "effectiveMaxRepairs": self.effective_max_repairs,
        }

        if self.order:
            # Older workers must not silently read this as an unbound checkpoint.
            data["stage"] = f"v1/{self.stage}"
            data["checksums"] = _checksums(data)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PipelineState:
        if not isinstance(data, dict):
            raise StateError("pipeline state must be a JSON object")
        task_id = data.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            raise StateError("pipeline state has no taskId")
        stage = _validate_checkpoint(data)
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
        raw_classification = data.get("classification")
        classification: dict[str, Any] | None = None
        if raw_classification is not None:
            if not isinstance(raw_classification, dict):
                raise StateError("pipeline state 'classification' must be an object or null")
            try:
                classification = classification_to_dict(
                    classification_from_dict(raw_classification)
                )
            except ValueError as exc:
                raise StateError(f"invalid stored classification: {exc}") from exc
        effort_class = _text(data, "effortClass")
        if effort_class not in ("", "lean", "standard", "thorough"):
            raise StateError(f"unknown pipeline effort class: {effort_class!r}")
        research_required = data.get("researchRequired", False)
        if not isinstance(research_required, bool):
            raise StateError("pipeline state 'researchRequired' must be a boolean")
        effective_counts: dict[str, int | None] = {}
        for key in ("effectiveMaxTurns", "effectiveTimeout", "effectiveMaxRepairs"):
            value = data.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                raise StateError(f"pipeline state '{key}' must be an integer or null")
            effective_counts[key] = value
        return cls(
            acceptance=data.get("acceptance", {}),
            order=data.get("order", {}),
            roles=data.get("roles", {}),
            files=data.get("files", {}),
            evidence=tuple(data.get("evidence", [])),
            completion=data.get("completion"),
            delivered=data.get("delivered", False),
            applying=data.get("applying", False),
            task_id=task_id,
            stage=stage,
            changeset_hash=_text(data, "changesetHash"),
            gate=_text(data, "gate") or "rejected",
            reason=_text(data, "reason"),
            review=_text(data, "review") or "missing",
            review_hash=_text(data, "reviewHash"),
            review_mode=_text(data, "reviewMode"),
            recovery=data.get("recovery", {}),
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
            classification=classification,
            effort_class=effort_class,
            research_required=research_required,
            effective_max_turns=effective_counts["effectiveMaxTurns"],
            effective_timeout=effective_counts["effectiveTimeout"],
            effective_max_repairs=effective_counts["effectiveMaxRepairs"],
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
            if os.name == "posix":
                directory = os.open(target.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def _validate_checkpoint(data: Mapping[str, Any]) -> str:
    stage = data.get("stage", "created")
    if data.get("order") or "checksums" in data:
        expected = data.get("checksums")
        if not isinstance(expected, dict):
            raise StateError("missing checkpoint checksums")
        actual = _checksums(data)
        changed = [key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)]
        if changed:
            raise StateError(f"checkpoint fields changed: {', '.join(sorted(changed))}")
        if not isinstance(stage, str) or not stage.startswith("v1/"):
            raise StateError("unsupported checkpoint format")
        stage = stage[3:]
    if stage not in STAGES:
        raise StateError(f"unknown pipeline stage: {stage!r}")
    for key in ("order", "roles", "files", "acceptance", "recovery"):
        if not isinstance(data.get(key, {}), dict):
            raise StateError(f"invalid checkpoint {key}")
    for key in ("delivered", "applying"):
        if not isinstance(data.get(key, False), bool):
            raise StateError(f"invalid checkpoint {key}")
    if data.get("completion") is not None and not isinstance(data["completion"], dict):
        raise StateError("invalid checkpoint completion")
    return stage


def _checksums(data: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        for key, value in data.items() if key != "checksums"
    }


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
    if state.stage == "created" and not state.order:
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
