"""TriageStageMixin: pipeline stage methods extracted verbatim from Pipeline
(plan Phase 3A). Behaviour is unchanged; Pipeline composes the mixins."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.acceptance import contract_for
from orchestrator.checkpoint import model_settings, resolve_roles
from orchestrator.classification import (
    EFFORT_FLOOR,
    Classification,
    RepoSignals,
    classification_from_dict,
    classification_summary,
    classification_to_dict,
    effort_at_least,
    escalation_reason_code,
    parse_classification,
    render_architecture_md,
    resolve_max_repairs,
    resolve_role_turns,
    resolve_timeout,
    validate_classification,
    workflow_for,
)
from orchestrator.models import agent_effort
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.outcome import triage_guidance
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _has_type, _run_process
from orchestrator.pipeline_state import StateError
from orchestrator.strategies import (
    CATALOG_VERSION,
    get_strategy,
)
from orchestrator.target_contract import (
    ContractError,
    TargetContract,
    load_contract,
)

logger = logging.getLogger(__name__)


class TriageStageMixin(PipelineContextBase):

    def _load_contract_for_triage(self) -> TargetContract:
        """Frozen target contract, or the Python default when invalid/missing.

        The triage decision (not this loader) owns the reject outcome;
        the contract is still needed for the ``task.created`` payload on
        the reject path.
        """
        try:
            return load_contract(self.repo)
        except ContractError:
            return TargetContract(
                command=(sys.executable, "-m", "pytest", "-q"),
                green_exit_codes=(0,),
                write_roots=("tests",),
                tester_red_exit_codes=(0, 5),
            )

    async def _triage_stage(self) -> bool:
        """Autonomous classification (catalog v3 layer 1).

        Runs the triage agent, validates its record mechanically, and
        resolves workflow + budgets from it. The result is persisted in
        the checkpoint (via _advance) and published as evidence:
        factory.triage.assessed (agent report) followed by
        factory.triage.decided (orchestrator resolution). Failures —
        agent crash, invalid record, escalation — end the run as a
        human decision; after the first sidecar appears the remaining
        turns are never spent on a guess.
        """
        # On resume the classification is already stored; _run_stages
        # skips this stage by index, so reaching here means a fresh run.
        cmd = _command(self.triage_agent) + self.common + [
            "--max-turns",
            str(self._role_turns("triage")),
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().triage),
        ]
        if self._classification_signals().has_write_roots:
            cmd.append("--has-write-roots")
        cmd += self._effort_flag("triage")
        if self.state.recovery:
            cmd += ["--triage-retries", str(self.state.order["recovery"]["triageRetries"])]
        await self._reserve("triage")
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "triage"
        )
        await self._echo(out)
        await self._record_output("triage", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        assessed = _has_type(self._stage_events(events), SUBJECTS["factory.triage.assessed"])

        cls: Classification | None = None
        errors: list[str] = []
        if not timed_out and code == 0 and assessed:
            try:
                raw = json.loads(self._paths().triage.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors = [f"triage.json unreadable: {exc}"]
            else:
                cls, errors = parse_classification(raw)
                if cls is not None:
                    errors = validate_classification(
                        cls, self._classification_signals()
                    )
        if cls is None or errors:
            reason = (
                "timeout" if timed_out
                else f"triage exit {code}" if code != 0
                else "triage did not publish a classification"
                if not assessed
                else "triage classification invalid: " + ", ".join(errors)
            )
            await self._reject(reason, role="triage", status="timeout" if timed_out else "crash")
            return False

        self._apply_classification(cls)
        # Render the human-readable decision record next to the machine
        # record; both are sidecar evidence, never worktree files.
        self._paths().architecture.write_text(render_architecture_md(cls), encoding="utf-8")
        if self.state.order:
            resolve_roles(self)
            self.state.research_required = (
                self.state.strategy_id == "research-only" or self._research_required_now()
            )
        await self._publish_triage_decided(
            # The event source mirrors the resolved strategySource so the
            # evidence chain and the checkpoint never disagree: an
            # explicit operator hint wins the workflow (source operator),
            # otherwise the triage classification decided it.
            source=self.strategy_source,
            outcome=self.state.triage_outcome or "run",
            reason_code=self.state.triage_reason_code or None,
            reason=self.state.triage_reason
            or f"triage classified work intent {cls.work_intent!r}",
            suggested=self.state.strategy_id,
        )
        if self.state.triage_outcome == "needs_human":
            await self._remember_history()
            self._advance("triage")
            self._advance("done")
            return False
        return True

    def _apply_classification(self, cls: Classification) -> None:
        """Resolve workflow, budgets and research duty from a record."""
        summary = classification_summary(cls)
        workflow = workflow_for(cls)
        explicit_hint = self.strategy_hint != "auto"
        # Budgets always resolve from the record; explicit operator
        # values keep winning (resolve_* honour the operator value).
        # effective_max_turns is the Builder budget: the class floor
        # resolved against the operator value (None operator -> floor).
        self.state.classification = classification_to_dict(cls)
        self.state.effort_class = summary["effortClass"]
        self.state.effective_max_turns = resolve_role_turns(
            "builder", self.state.effort_class, self.operator_max_turns
        )
        self.state.effective_timeout = (
            resolve_timeout(self.state.effort_class, None)
            if self.operator_timeout is None
            else self.operator_timeout
        )
        self.state.effective_max_repairs = (
            resolve_max_repairs(self.state.effort_class, None)
            if self.operator_max_repairs is None
            else self.operator_max_repairs
        )
        self.state.research_required = bool(
            cls.needs_research
            or workflow == "research-only"
            or self.research_mode == "on"
        )
        escalation = escalation_reason_code(cls)
        effective = self.strategy_hint if explicit_hint else workflow
        if self.state.order and not escalation:
            try:
                self.state.acceptance = contract_for(self.ticket_bytes or b"", effective)
            except (ValueError, RecursionError):
                escalation = "ambiguous_ticket"
        if escalation:
            self.state.triage_outcome = "needs_human"
            self.state.triage_reason_code = escalation
            self.state.triage_reason = triage_guidance("needs_human", escalation)
            self.strategy_source = self.state.strategy_source = "triage-agent"
            self.state.reason = self.state.triage_reason
            return
        if explicit_hint:
            # Operator hint wins the workflow; the classification (and
            # its budgets/research duty) is still recorded as evidence.
            self.state.strategy_id = self.strategy_hint
            self.state.strategy_source = "operator"
        else:
            self.state.strategy_id = workflow
            self.state.strategy_source = "triage-agent"
        self.strategy_source = self.state.strategy_source
        self.strategy_id = self.state.strategy_id
        self.strategy = get_strategy(self.state.strategy_id)
        if self.strategy.terminal != "merge" and self.apply:
            # An adopted output terminal never applies; clearing is
            # evidence-visible via triage.decided, unlike a usage error.
            self.apply = False
            self.state.triage_reason = (
                "apply cleared: classified workflow is an output terminal"
            )

    def _classification_dict(self) -> dict[str, Any] | None:
        if not self.state.classification:
            return None
        try:
            return classification_summary(
                classification_from_dict(self.state.classification)
            )
        except ValueError:
            return None

    def _classification_signals(self) -> RepoSignals:
        if self.state.order:
            return RepoSignals(**self.state.order["signals"])
        root = self.repo
        try:
            entries = [entry for entry in root.iterdir() if entry.name != ".git"]
        except OSError:
            entries = []
        has_suite = any(
            path.is_file()
            and (
                path.name.startswith("test_")
                or path.name.endswith("_test.go")
                or path.name.endswith("Test.java")
                or path.name.endswith(".test.ts")
                or path.name.endswith(".test.js")
            )
            for path in root.rglob("*")
        ) if entries else False
        return RepoSignals(
            repo_empty=not entries,
            has_test_suite=has_suite,
            has_write_roots=bool(self.contract.write_roots),
        )

    def _effort_flag(self, role: str) -> list[str]:
        settings = getattr(self.state, "roles", {}).get(role)
        if settings is not None:
            if model_settings() != self.state.order["models"]:
                raise StateError("models changed during run. Use a new task ID.")
            return ["--effort", settings["effort"]] if settings["effort"] else []
        # Without a class floor the agent resolves its own configuration.
        floor = EFFORT_FLOOR.get(self.state.effort_class)
        if floor is None:
            return []
        return ["--effort", effort_at_least(agent_effort(role), floor) or floor]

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
        await self._remember_history()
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
        payload: dict[str, Any] = {
            "strategyId": self.state.strategy_id,
            "strategyCatalogVersion": CATALOG_VERSION,
            "source": source,
            "outcome": outcome,
            "reasonCode": reason_code,
            "reason": reason,
            "suggestedStrategy": suggested,
            "warnings": list(self.triage.warnings),
        }
        summary = self._classification_dict()
        if summary:
            payload["classification"] = summary
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.triage.decided"],
                payload,
            ),
        )

    def _research_required_now(self) -> bool:
        if not self._research_module():
            return False
        if self.research_mode == "on":
            return True
        if self.research_mode == "off":
            # The strategy itself may still require research (catalog
            # research-only); the mode only governs the optional stage.
            return self.state.strategy_id == "research-only"
        return bool(self.state.research_required)
