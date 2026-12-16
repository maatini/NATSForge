"""Review the gated changeset, seal its receipt and optionally apply it."""

from __future__ import annotations

import json
import logging
import subprocess
from typing import Any

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.acceptance import contract_hash
from orchestrator.apply import (
    ApplyError,
    Receipt,
    apply_changes,
    confirmed_target,
    load_receipt,
    write_receipt,
)
from orchestrator.changeset import (
    changeset_hash,
    snapshot_changes,
)
from orchestrator.diagnosis import Finding, safe_ref
from orchestrator.evidence import intact_history
from orchestrator.handoff import handoff
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import (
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
from orchestrator.pipeline_state import StateError
from orchestrator.recovery import allow_repair, product_finding
from orchestrator.sealing import checked_review, ensure_seal_matches, seal_payload
from orchestrator.strategies import get_strategy

logger = logging.getLogger(__name__)


class ReviewStageMixin(PipelineContextBase):
    async def _review(self) -> bool:
        if self.state.gate != "passed":
            return True
        while True:
            self.finding = None
            hint = await self._review_once()
            if not hint or not allow_repair(
                self.state, budget=self._budgets()[2], record=self.state.recovery, finding=self.finding,
                entries=tuple(snapshot_changes(self.worktree_path)), roots=self.contract.write_roots, hint=hint,
            ):
                if (self.state.review not in ('passed', 'needs_human') and self.state.recovery
                        and not self.state.recovery['stop']):
                    self.state.recovery['stop'] = 'review'
                return True
            self.state.gate = "rejected"
            self.state.review = "missing"
            self.state.review_hash = self.state.review_mode = ""
            self.state.repairs += 1
            if not await self._build_gate():
                return True

    async def _review_once(self) -> str:
        cmd = (
            _command(self.reviewer)
            + self.common
            + [
                "--max-turns",
                str(self._role_turns("reviewer")),
                "--output-dir",
                str(self._paths().outputs),
            ]
            + self._effort_flag("reviewer")
        )
        if self.state.acceptance:
            request = dict(
                criteria=self.state.acceptance["criteria"],
                contractHash=contract_hash(self.state.acceptance),
            )
            cmd += ["--acceptance", json.dumps(request)]
        summary = self._classification_dict()
        if summary:
            cmd += ["--architecture", str(summary.get("architectureShape") or "")]
        await self._reserve("reviewer")
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "reviewer"
        )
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
        current = self._stage_events(events)
        review, review_reason = _latest_review(current)
        self.state.review_hash = _latest_review_hash(current)
        self.state.review_mode = _latest_review_mode(current)
        if review in {"passed", "needs_human"} and (
            not self.state.review_hash
            or self.state.review_hash != gate_approved_hash(events)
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
        verified = checked_review(events, self.state, review)
        pair = None
        if self.state.recovery and verified != "unavailable":
            rows = [e for e in current if e["type"].startswith("factory.review.")]
            rounds = self.state.recovery["rounds"]
            if (len(rows) != 1 or rows[0].get("agentId") != "reviewer"
                    or rows[0].get("taskId") != self.task_id
                    or any(e["type"].startswith("factory.gate.") for e in current)):
                verified = "unavailable"
            else:
                pair = rows[0]["payload"].get("reviewPair")
                if not pair or pair["roundId"] in rounds:
                    verified = "unavailable"
                else:
                    rounds.append(pair["roundId"])
                    self.state.recovery['reviewRef'] = safe_ref(rows[0])
        if review in ("passed", "needs_human", "rejected") and (
            timed_out or code != (0 if review == "passed" else 1)
        ):
            verified = "unavailable"
        if verified != review:
            self.state.reason = f"acceptance criteria: {verified}"
            payload: dict[str, Any] = dict(
                reason=self.state.reason, changesetHash=self.state.review_hash
            )
            if verified == "needs_human":
                payload.update(
                    requiresDecision=True,
                    acceptance=next(
                        e["payload"]["acceptance"]
                        for e in reversed(events)
                        if e["type"] == "factory.review.passed"
                    ),
                )
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    "factory.review." + verified,
                    payload,
                ),
            )
        self.state.review = verified
        if verified == "rejected" and pair and self.state.strategy_id == "implement":
            entries = snapshot_changes(self.worktree_path)
            if changeset_hash(entries) != self.state.review_hash:
                raise StateError("worktree changed during review")
            hint = product_finding(pair, self.state.acceptance, self.worktree_path,
                                   tuple(entries), self.contract.write_roots)
            if hint:
                detail = dict(scope=contract_hash(self.state.acceptance),
                              ids=[pair['reviews'][1]['finding']['criterion']])
                self.finding = Finding('review', self.state.recovery['reviewRef'], detail)
            return hint
        return ""

    async def _seal_apply(self) -> bool:
        if self.state.gate != "passed" or self.state.review not in {
            "passed",
            "needs_human",
        }:
            return True
        events = await replay_task_events(self.js, self.task_id)
        if not intact_history(events):
            self.state.reason = (
                "sealing failed: incomplete evidence for task origin or seal"
            )
            return False
        if checked_review(events, self.state, self.state.review) != self.state.review:
            self.state.reason = "sealing failed: incomplete evidence for acceptance"
            return False
        if _has_type(events, SUBJECTS["factory.run.sealed"]):
            try:
                ensure_seal_matches(
                    events, self.state, self._paths().receipt, self.repo
                )
            except StateError as exc:
                self.state.reason = str(exc)
                return False
        else:
            gate_id = _latest_event_id(events, SUBJECTS["factory.gate.passed"])
            review_id = _review_event_id(events, self.state.review)
            if not gate_id or not review_id:
                self.state.reason = (
                    "sealing failed: incomplete evidence for gate or review ID"
                )
                return False
            if self._paths().receipt.exists():
                self.state.reason = "incomplete evidence: receipt exists without a seal"
                return False
            if self.state.order.get("reviewProtocol"):
                base = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], cwd=self.worktree_path, text=True
                ).strip()
                if base != self.state.order.get("baseCommit"):
                    self.state.reason = "sealing failed: reviewed baseline changed"
                    return False
            entries = snapshot_changes(self.worktree_path)
            digest = changeset_hash(entries)
            approved = gate_approved_hash(events)
            if _latest_gate(events)[0] != "passed":
                self.state.reason = "sealing failed: gate approval withdrawn"
                return False
            if not approved or approved != digest:
                self.state.reason = "sealing failed: worktree changed after gate"
                return False
            if (
                self.state.review_hash != digest
                or _latest_review_hash(events) != digest
                or _latest_review(events)[0] != self.state.review
            ):
                self.state.reason = (
                    "sealing failed: review no longer matches the gated changeset"
                )
                return False
            baseline = json.loads(self._paths().baseline.read_text(encoding="utf-8"))
            receipt = Receipt(
                task_id=self.task_id,
                changeset_hash=digest,
                files=entries,
                baseline=baseline,
                gate_event_id=gate_id,
                review_event_id=review_id,
                review_verdict=self.state.review,
                target=str(self.repo),
                review_changeset_hash=self.state.review_hash,
                review_protocol=self.state.order.get("reviewProtocol", ""),
                review_pair=next(e["payload"].get("reviewPair") for e in reversed(events)
                                 if e.get("eventId") == review_id),
            )
            write_receipt(self._paths().receipt, receipt)
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.run.sealed"],
                    seal_payload(receipt),
                ),
            )
        await self._apply_sealed()
        return True

    async def _apply_sealed(self) -> None:
        """Apply a sealed receipt; safe to call again after a crash."""
        if (
            not self.apply
            or self.state.review != "passed"
            or self.state.applied
            or self.state.apply_error is not None
        ):
            return
        if self.state.applying:
            try:
                self.state.applied = confirmed_target(
                    self.repo, load_receipt(self._paths().receipt)
                )
            except (ApplyError, OSError) as exc:
                raise StateError(
                    f"uncertain apply, inspect target and receipt: {exc}"
                ) from exc
            self.state.applying = False
            self.state.save(self._paths().state)
            return
        self.state.applying = True
        self.state.save(self._paths().state)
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
        self.state.applying = False
        self.state.save(self._paths().state)

    def _completion_event(self) -> dict[str, Any]:
        strategy = get_strategy(self.state.strategy_id)
        payload: dict[str, Any] = {
            "gate": self.state.gate,
            "review": self.state.review,
            "reason": self.state.reason,
            "awaitingHuman": self.state.review == "needs_human"
            and self._paths().receipt.is_file(),
            "retryable": self.state.stage != "done" and not self.state.recovery.get("active")
            and not self.state.recovery.get('stop'),
            "strategyId": self.state.strategy_id,
        }
        if self.state.recovery:
            payload['handoff'] = handoff(self.state, self.current_stage, payload['retryable'])
        if self.state.apply_error is not None:
            payload["applyError"] = self.state.apply_error
        if strategy.terminal == "output":
            payload["outputArtifacts"] = [
                dict(item) for item in self.state.output_artifacts
            ]
        if self.state.triage_outcome:
            payload["triageOutcome"] = self.state.triage_outcome
            payload["reasonCode"] = self.state.triage_reason_code or None
        summary = self._classification_dict()
        if summary:
            payload["classification"] = summary
            payload["effortClass"] = summary.get("effortClass", "")
            payload["architectureShape"] = summary.get("architectureShape", "")
        return make_event(
            self.task_id,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.completed"],
            payload,
        )

    async def _publish_completed(self) -> None:
        if self.state.delivered:
            return
        if self.state.completion is None:
            self.state.completion = self._completion_event()
            self.state.save(self._paths().state)
        if not self.completion_seen:
            await publish_event(self.js, self.state.completion)
        self.state.delivered = True
        self.state.save(self._paths().state)
