"""Create and validate worktrees, checkpoints and task origins."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.changeset import (
    changeset_hash,
    snapshot_baseline,
    snapshot_changes,
)
from orchestrator.checkpoint import (
    bind_files,
    check_files,
    check_order,
    fingerprint,
    order_record,
    resolve_roles,
    resume_spec,
)
from orchestrator.delivery import verify_artifacts
from orchestrator.evidence import intact_history
from orchestrator.models import models_config_path
from orchestrator.nats_client import (
    completion_present,
    history_hashes,
    publish_event,
    replay_task_events,
    verify_history,
)
from orchestrator.outputs import write_output
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_state import (
    PipelineState,
    StateError,
    ensure_checkpoint_matches,
    ensure_strategy_matches,
)
from orchestrator.pipeline_types import PipelinePaths
from orchestrator.recovery import check_recovery, initial, reserve
from orchestrator.sealing import ensure_seal_matches
from orchestrator.strategies import (
    CATALOG_VERSION,
    get_strategy,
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
        if existing.is_symlink() or self.paths.sidecar.resolve() != self.paths.sidecar:
            raise StateError("redirected task directory")
        if existing.exists():
            return await self._resume_worktree(existing)
        if self.paths.state.exists() or self.paths.receipt.exists():
            raise StateError("missing worktree for existing checkpoint or receipt")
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
        self._configure(resume_spec(self.spec, state))
        check_order(self, worktree, state)
        ensure_strategy_matches(state, self.strategy_hint)
        check_files(state, self._paths())
        verify_artifacts(state, self._paths(), worktree)
        ensure_checkpoint_matches(state, worktree)
        history = await replay_task_events(self.js, self.task_id)
        verify_history(history, state.evidence)
        if history[0]["payload"].get("orderHash") != fingerprint(state.order):
            raise StateError("task origin evidence differs from the saved order")
        if any(row["type"] == "factory.task.cancelled" for row in history):
            raise StateError("task cancelled")
        expected = state.completion
        for row in history[len(state.evidence):]:
            if row["type"] == "factory.task.completed" and row != expected:
                raise StateError("unexpected completion evidence after checkpoint")
        if state.completion is not None:
            present = completion_present(history, state.completion)
            if state.delivered and not present:
                raise StateError("incomplete evidence: confirmed completion missing")
            self.completion_seen = present
        elif state.delivered or state.stage == "done":
            raise StateError("incomplete evidence: checkpoint completion missing")
        # A receipt at the review checkpoint can mean a crash on either
        # side of publication. Never recreate a seal missing from history.
        if state.review in ("passed", "needs_human") and (
            state.stage in ("sealed", "done")
            or state.applying or state.applied or state.apply_error is not None
            or (state.stage == "review" and self._paths().receipt.exists())
        ):
            ensure_seal_matches(history, state, self._paths().receipt, self.repo)
        elif not intact_history(history):
            raise StateError(
                "incomplete evidence: cannot resume without task origin and retained seal references"
            )
        check_recovery(state)
        self.state = state
        self.current_stage = state.stage
        self.ticket = self._paths().sidecar / "ticket.md"
        self.strategy_id, self.strategy_source = state.strategy_id, state.strategy_source
        self.strategy = get_strategy(state.strategy_id)
        self.apply = self.apply and self.strategy.allow_apply
        return worktree

    async def _reserve(self, role: str) -> None:
        if not self.state.recovery:
            return
        paths = self._paths()
        if paths.receipt.exists() or paths.receipt.is_symlink():
            raise StateError("cannot reopen receipt for recovery")
        check_files(self.state, paths)
        check_order(self, self.worktree_path, self.state)
        self._stage_timeout()
        await self._remember_history()
        digest = changeset_hash(snapshot_changes(self.worktree_path))
        if self.state.recovery["active"] is None and digest != self.state.changeset_hash:
            raise StateError("worktree changed before reservation")
        reserve(self.state, role, digest)
        self.state.save(paths.state)

    async def _remember_history(self) -> None:
        if self.state.order:
            events = await replay_task_events(self.js, self.task_id, include_legacy=False)
            verify_history(events, self.state.evidence)
            if any(e["type"] == "factory.task.cancelled" for e in events):
                raise StateError("task cancelled")
            if self.state.stage not in ("review", "sealed", "done") and any(
                e["type"] == "factory.run.sealed" for e in events
            ):
                raise StateError("unexpected seal before stage completion")
            self.state.evidence = history_hashes(events)

    async def _create_worktree(self) -> Path:
        paths = self._paths()
        events = await replay_task_events(self.js, self.task_id, include_legacy=False)
        if events:
            raise StateError("existing task evidence without a local checkpoint")
        if self.triage.reason_code == "repo_missing":
            # Use an isolated empty source for preflight evidence only. Never
            # create the missing target or point Git at its parent.
            with tempfile.TemporaryDirectory() as empty:
                worktree = create_worktree(Path(empty), self.task_id, self.worktree_root)
        else:
            worktree = create_worktree(self.repo, self.task_id, self.worktree_root)
        paths.sidecar.mkdir(parents=True, exist_ok=True)
        paths.baseline.write_text(
            json.dumps(snapshot_baseline(worktree), sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        self.state = PipelineState(
            task_id=self.task_id,
            recovery=initial(),
            attempt_repair_reason=self.repair_reason or None,
            strategy_id=self.strategy_id,
            strategy_catalog_version=CATALOG_VERSION,
            strategy_hint=self.strategy_hint,
            strategy_source=self.strategy_source,
            triage_outcome=self.triage.outcome if self.triage.outcome != "run" else "",
            triage_reason_code=self.triage.reason_code or "",
            triage_reason=self.triage.reason,
        )
        self.state.order = order_record(self, worktree)
        resolve_roles(self)
        self.state.changeset_hash = changeset_hash(snapshot_changes(worktree))
        self.ticket = paths.sidecar / "ticket.md"
        with self.ticket.open("xb") as handle:
            handle.write(self.ticket_bytes or b"")
        bind_files(self.state, paths, "ticket.md", paths.baseline.name)
        await self._publish_task_created(worktree)
        if self.repair_reason:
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
            await self._remember_history()
        self.state.save(paths.state)
        return worktree

    async def _publish_task_created(self, worktree: Path) -> None:
        contract = self.contract
        origin = make_event(
            self.task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {
                "ticketPath": str(self.original_ticket),
                "orderHash": fingerprint(self.state.order),
                "reviewProtocol": self.state.order["reviewProtocol"],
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
        )
        await publish_event(self.js, origin)
        self.state.evidence = history_hashes([origin])

    def _prepare_env(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(FACTORY_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["NATS_URL"] = self.nats_url
        env["FACTORY_MODELS"] = str(models_config_path().absolute())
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
        if self.state.recovery and not self.state.recovery['stop']:
            self.state.recovery['stop'] = 'rejected'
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
        event = make_event(self.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.gate.rejected"],
                           {"reason": message})
        await publish_event(self.js, event)
        if self.state.recovery:
            self.state.recovery['gateRef'] = event['eventId']
        self.state.save(self._paths().state)
