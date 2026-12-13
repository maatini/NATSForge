"""Refactor baseline, builder attempts, verifier and bounded repair loop."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.acceptance import gate_proof, verifier_input
from orchestrator.changeset import changeset_hash, freeze_paths, snapshot_changes
from orchestrator.checkpoint import bind_files
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _latest_gate, _run_process
from orchestrator.sandbox import CommandResult
from orchestrator.strategies import get_strategy
from orchestrator.target_contract import (
    gate_cli_flags,
    gate_is_green,
    run_command,
    test_command_flags,
    tester_cli_flags,
)

logger = logging.getLogger(__name__)


class BuildGateMixin(PipelineContextBase):
    async def _build_gate(self) -> bool:
        strategy = get_strategy(self.state.strategy_id)
        lock_path = None
        if strategy.gate_mode == "baseline":
            if not await self._prepare_baseline():
                return False
            if "." not in self.contract.write_roots:
                lock_path = self._paths().baseline_lock
        elif strategy.gate_mode != "contract":
            lock_path = self._paths().lock
        while True:
            builder_failed = await self._build_once()
            await self._verify_attempt(lock_path, builder_failed)
            if self.state.gate == "passed":
                return True
            _turns, _timeout, repair_budget = self._budgets()
            if self.state.builder_attempts > 0 and self.state.repairs < repair_budget:
                self.state.repairs += 1
                self.state.attempt_repair_reason = self.state.reason
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.repair.started"],
                        {"attempt": self.state.repairs, "reason": self.state.reason},
                    ),
                )
                continue
            return False

    async def _prepare_baseline(self) -> bool:
        """Re-evaluate cached exits too: a failed baseline can be checkpointed."""
        contract = self.contract
        exit_code = self.state.baseline_exit_code
        if exit_code is None:
            result = run_command(
                self.worktree_path, contract.command, timeout=self._stage_timeout()
            )
            if result.execution_error is not None:
                await self._reject(
                    f"baseline test command failed to execute: {result.execution_error}"
                )
                return False
            self.state.baseline_exit_code = result.exit_code
            self.state.save(self._paths().state)
        else:
            result = CommandResult(exit_code, f"cached exit {exit_code}")
        if not gate_is_green(contract.command, result, contract.green_exit_codes):
            await self._reject(f"baseline suite is not green: {result.output[-2000:]}")
            return False
        if "." in contract.write_roots:
            logger.warning("refactor baseline lock skipped: write_roots=['.']")
        else:
            if self._paths().baseline_lock.name in self.state.files:
                return True
            baseline_lock = freeze_paths(self.worktree_path, contract.write_roots)
            self._paths().baseline_lock.write_text(
                json.dumps(baseline_lock, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
            if self.state.order:
                bind_files(self.state, self._paths(), self._paths().baseline_lock.name)
                self.state.save(self._paths().state)
        return True

    async def _build_once(self) -> bool:
        """Run one builder attempt; return whether the process failed."""
        contract = self.contract
        builder_turns = self._role_turns("builder")
        cmd = (
            _command(self.builder)
            + self.common
            + tester_cli_flags(contract)
            + test_command_flags(contract)
            + [
                "--max-turns",
                str(builder_turns),
                "--strategy",
                self.state.strategy_id,
                "--ticket",
                str(self.ticket),
                "--plan",
                str(self._paths().plan),
            ]
            + self._effort_flag("builder")
        )
        if self._paths().triage.is_file():
            cmd += ["--triage", str(self._paths().triage)]
        if self._paths().research.is_file():
            cmd += ["--research", str(self._paths().research)]
        if self.state.attempt_repair_reason:
            cmd += ["--repair-reason", self.state.attempt_repair_reason]
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "builder"
        )
        await self._echo(out)
        await self._record_output("builder", out, code, timed_out)
        self.state.builder_attempts += 1
        builder_failed = bool(timed_out or code != 0)
        await self._publish_changeset("builder")
        if timed_out:
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": "builder", "status": "timeout", "output": out[-500:]},
                ),
            )
        elif code != 0:
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {
                        "role": "builder",
                        "status": "crash",
                        "exitCode": code,
                        "output": out[-500:],
                    },
                ),
            )

        return builder_failed

    async def _verify_attempt(
        self, lock_path: Path | None, builder_failed: bool
    ) -> None:
        v_cmd = (
            _command(self.verifier)
            + self.common
            + ["--strategy", self.state.strategy_id]
            + gate_cli_flags(self.contract)
            + [
                "--timeout",
                str(self._stage_timeout()),
                "--output-dir",
                str(self._paths().outputs),
            ]
        )
        if self.state.acceptance:
            v_cmd += ["--acceptance", json.dumps(verifier_input(self.state.acceptance))]
        if lock_path is not None:
            v_cmd += ["--tester-lock", str(lock_path)]
        v_code, v_out, v_timeout = await _run_process(
            v_cmd, self._stage_timeout(), self.env, "verifier"
        )
        await self._echo(v_out)
        await self._record_output("verifier", v_out, v_code, v_timeout)
        if v_timeout:
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.agent.finished"],
                    {"role": "verifier", "status": "timeout"},
                ),
            )

        events = self._stage_events(await replay_task_events(self.js, self.task_id))
        self.state.gate, self.state.reason = _latest_gate(events)
        failure = "builder failed" if builder_failed else ""
        if self.state.gate == "passed" and self.state.acceptance and not failure:
            try:
                gate_proof(
                    self.state.acceptance,
                    events,
                    changeset_hash(snapshot_changes(self.worktree_path)),
                )
            except ValueError as exc:
                failure = str(exc)
            if v_timeout or v_code:
                failure = "verifier did not finish successfully"
        if self.state.gate == "passed" and failure:
            self.state.reason = failure
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.gate.rejected"],
                    {"reason": self.state.reason},
                ),
            )
            self.state.gate = "rejected"
        if not any(
            event["type"]
            in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]}
            for event in events
        ):
            self.state.reason = self.state.reason or f"verifier exit {v_code}"
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.gate.rejected"],
                    {"reason": self.state.reason},
                ),
            )
            self.state.gate = "rejected"
