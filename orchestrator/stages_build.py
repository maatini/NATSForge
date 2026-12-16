"""Refactor baseline, builder attempts, verifier and bounded repair loop."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from events.diagnostics import valid_detail
from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.acceptance import gate_proof, verifier_input
from orchestrator.changeset import changeset_hash, freeze_paths, snapshot_changes
from orchestrator.checkpoint import bind_files
from orchestrator.diagnosis import Finding, safe_ref
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _latest_gate, _run_process
from orchestrator.recovery import allow_repair
from orchestrator.sandbox import CommandResult
from orchestrator.strategies import get_strategy
from orchestrator.target_contract import (
    gate_cli_flags,
    gate_is_green,
    run_command,
    test_command_flags,
    tester_cli_flags,
)
from orchestrator.test_contract import (
    load_test_lock,
    protected_test_rejection,
)

logger = logging.getLogger(__name__)


class BuildGateMixin(PipelineContextBase):
    async def _build_gate(self) -> bool:
        strategy = get_strategy(self.state.strategy_id)
        lock_path = None
        if strategy.gate_mode == "baseline":
            if not await self._prepare_baseline():
                if self.state.recovery:
                    self.state.recovery['stop'] = 'baseline'
                return False
            if "." not in self.contract.write_roots:
                lock_path = self._paths().baseline_lock
        elif strategy.gate_mode != "contract":
            lock_path = self._paths().lock
        record = self.state.recovery or {"history": [], "failures": []}
        while True:
            if not await self._protected_tests(lock_path):
                return False
            builder_failed = await self._build_once()
            if not await self._protected_tests(lock_path):
                return False
            self.finding = None
            diagnosis = await self._verify_attempt(lock_path, builder_failed)
            if not await self._protected_tests(lock_path):
                return False
            if self.state.gate == "passed":
                return True
            if not diagnosis:
                if self.state.recovery:
                    self.state.recovery['stop'] = 'builder' if builder_failed else 'verifier'
                return False
            entries = snapshot_changes(self.worktree_path)
            if not allow_repair(
                self.state, budget=self._budgets()[2], record=record, finding=self.finding,
                entries=tuple(entries), roots=self.contract.write_roots, hint=diagnosis,
            ):
                return False
            self.state.repairs += 1

    async def _start_repair(self) -> None:
        event = make_event(
            self.task_id, AGENT_ORCHESTRATOR, SUBJECTS["factory.repair.started"],
            {"attempt": self.state.repairs, "reason": self.state.attempt_repair_reason},
        )
        await publish_event(self.js, event)
        history = await replay_task_events(self.js, self.task_id)
        if history[-1:] != [event] or (self.state.order and self._stage_events(history) != [event]):
            raise ValueError("unconfirmed repair invalidation")
        await self._remember_history()

    async def _protected_tests(self, lock_path: Path | None) -> bool:
        if lock_path is None:
            return True
        try:
            expected = self.state.files.get(lock_path.name, "") if self.state.order else None
            lock = load_test_lock(lock_path, expected)
            reason = protected_test_rejection(self.worktree_path, lock, self.contract.write_roots)
        except (ValueError, OSError) as exc:
            reason = str(exc)
        if reason:
            if self.state.recovery:
                self.state.recovery['stop'] = 'protection'
            await self._reject(reason)
            return False
        return True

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
        if not self.state.recovery:
            self.state.builder_attempts += 1
        await self._reserve("builder")
        if self.state.repairs:
            await self._start_repair()
            if self.state.recovery:
                self.state.recovery.update(gateRef='', reviewRef='')
            self.state.reason = ""
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "builder"
        )
        await self._echo(out)
        await self._record_output("builder", out, code, timed_out)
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
    ) -> str:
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
            for root in self.contract.write_roots:
                v_cmd += ["--protected-test-root", root]
        await self._reserve("verifier")
        before = list(await replay_task_events(self.js, self.task_id))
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

        history = await replay_task_events(self.js, self.task_id)
        events = history[len(before):]
        gates = [e for e in events if e["type"] in ("factory.gate.passed", "factory.gate.rejected")]
        if builder_failed:
            await self._reject("builder failed")
            return ""
        if (v_timeout or history[:len(before)] != before or len(gates) != 1
                or gates[0].get("agentId") != "verifier"
                or gates[0].get("taskId") != self.task_id
                or any(e["type"] == "factory.repair.started" for e in events)
                or any(e.get("eventId") == gates[0].get("eventId") for e in before)):
            await self._reject(f"missing or ambiguous verifier evidence (exit {v_code})")
            return ""
        payload = gates[0]["payload"]
        digest = changeset_hash(snapshot_changes(self.worktree_path))
        self.state.gate, self.state.reason = _latest_gate(events)
        passed = self.state.gate == "passed"
        if (v_code != (0 if passed else 1) or payload.get("changesetHash") != digest
                or payload.get("testCommand") != list(self.contract.command)
                or type(payload.get("exitCode")) is not int):
            await self._reject("verifier outcome does not match the current attempt")
            return ""
        if self.state.recovery:
            self.state.recovery['gateRef'] = safe_ref(gates[0])
        if passed:
            if not gate_is_green(self.contract.command, CommandResult(payload["exitCode"], ""),
                                 self.contract.green_exit_codes):
                await self._reject("gate pass with non-green command")
            elif self.state.acceptance:
                try:
                    gate_proof(self.state.acceptance, events, digest)
                except ValueError as exc:
                    await self._reject(str(exc))
            return ""
        return self._repair_hint(gates[0])

    def _repair_hint(self, event: dict) -> str:
        """Only called after the current verifier's rejection has been bound."""
        payload = event['payload']
        failure = payload.get("failureCode")
        detail = payload.get('failureDetail')
        if detail is not None and not valid_detail(failure, detail):
            return ''
        if detail and failure == 'criterion':
            if not self.state.acceptance:
                return ''
            request = verifier_input(self.state.acceptance)
            required = {c['id'] for c in request['checks'] if c['required']}
            if detail['scope'] != request['contractHash'] or not set(detail['ids']) <= required:
                return ''
        self.finding = Finding(failure, safe_ref(event), detail)
        if gate_is_green(self.contract.command, CommandResult(payload["exitCode"], ""),
                         self.contract.green_exit_codes):
            if failure == "docs-scope" and self.state.strategy_id == "docs":
                return "Keep documentation changes within the confirmed ticket scope"
            if failure == "criterion" and self.state.strategy_id == "implement":
                return "Satisfy the confirmed required mechanical criteria in the ticket"
        if (failure == "tests" and payload["exitCode"] == 1
                and 1 not in self.contract.green_exit_codes and self.contract.builtin_pytest):
            return "pytest failed (exit 1); reproduce using the frozen test command"
        return ""
