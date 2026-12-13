"""PipelineSetupMixin: pipeline stage methods extracted verbatim from Pipeline
(plan Phase 3A). Behaviour is unchanged; Pipeline composes the mixins."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.changeset import (
    changeset_hash,
    snapshot_baseline,
    snapshot_changes,
)
from orchestrator.evidence import intact_history
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _has_type
from orchestrator.pipeline_state import (
    PipelineState,
    StateError,
    ensure_checkpoint_matches,
    ensure_strategy_matches,
)
from orchestrator.pipeline_types import PipelinePaths
from orchestrator.sealing import ensure_seal_matches
from orchestrator.strategies import (
    CATALOG_VERSION,
)
from orchestrator.worktree import (
    create_worktree,
    worktree_path,
)

logger = logging.getLogger(__name__)

FACTORY_ROOT = Path(__file__).resolve().parents[1]


class PipelineSetupMixin(PipelineContextBase):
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
        history = await replay_task_events(self.js, self.task_id)
        # A receipt at the review checkpoint can mean a crash on either
        # side of publication. Never recreate a seal missing from history.
        if state.review in ("passed", "needs_human") and (
            state.stage in ("sealed", "done")
            or (state.stage == "review" and self._paths().receipt.exists())
        ):
            ensure_seal_matches(history, state, self._paths().receipt, self.repo)
        elif not intact_history(history):
            raise StateError(
                "incomplete evidence: cannot resume without task origin and retained seal references"
            )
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
        if self.repair_reason and not _has_type(
            events, SUBJECTS["factory.repair.started"]
        ):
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

    async def _echo(self, output: str) -> None:
        if output.strip():
            print(output, end="" if output.endswith("\n") else "\n")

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
            logger.warning("could not store %s output: %s", role, exc)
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
