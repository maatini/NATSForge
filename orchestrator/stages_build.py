"""BuildGateMixin: pipeline stage methods extracted verbatim from Pipeline
(plan Phase 3A). Behaviour is unchanged; Pipeline composes the mixins."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event
from orchestrator.changeset import (
    freeze_paths,
)
from orchestrator.nats_client import publish_event, replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _latest_gate, _run_process
from orchestrator.strategies import (
    get_strategy,
)
from orchestrator.target_contract import (
    gate_cli_flags,
    is_green,
    run_command,
    test_command_flags,
    tester_cli_flags,
)

logger = logging.getLogger(__name__)


class BuildGateMixin(PipelineContextBase):

    async def _build_gate(self) -> bool:
        contract = self.contract
        strategy = get_strategy(self.state.strategy_id)
        contract_mode = strategy.gate_mode == "contract"
        baseline_mode = strategy.gate_mode == "baseline"
        lock_path: Path | None = None
        if baseline_mode:
            # Refactor protects the existing suite instead of a tester RED:
            # the frozen command must be green on the pristine tree before
            # the builder starts, and the suite files under the write roots
            # are frozen so the builder cannot weaken them afterwards.
            if self.state.baseline_exit_code is None:
                exit_code, output = run_command(
                    self.worktree_path,
                    contract.command,
                    timeout=self._stage_timeout(),
                )
                tests_ok = is_green(exit_code, contract.green_exit_codes)
                if exit_code == 5 and any(
                    "pytest" in part for part in contract.command
                ):
                    tests_ok = False
                self.state.baseline_exit_code = exit_code
                self.state.save(self._paths().state)
                if not tests_ok:
                    await self._reject(
                        f"baseline suite is not green: {output[-2000:]}"
                    )
                    return False
            if "." in contract.write_roots:
                # A whole-tree lock would freeze the product code too; the
                # reviewer checklist is the only guard in this case.
                logger.warning("refactor baseline lock skipped: write_roots=['.']")
            else:
                baseline_lock = freeze_paths(
                    self.worktree_path, contract.write_roots
                )
                self._paths().baseline_lock.write_text(
                    json.dumps(baseline_lock, sort_keys=True, indent=2) + "\n",
                    encoding="utf-8",
                )
                lock_path = self._paths().baseline_lock
        while True:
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

            v_cmd = _command(self.verifier) + self.common + gate_cli_flags(contract) + [
                "--timeout",
                str(self._stage_timeout()),
                "--output-dir",
                str(self._paths().outputs),
            ]
            if not contract_mode:
                if baseline_mode:
                    # The verifier enforces the baseline lock with the same
                    # --tester-lock contract; no lock when write_roots=['.'].
                    if lock_path is not None:
                        v_cmd += ["--tester-lock", str(lock_path)]
                else:
                    # tester-red mode: the verifier enforces the tester lock.
                    v_cmd += ["--tester-lock", str(self._paths().lock)]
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

            events = await replay_task_events(self.js, self.task_id)
            self.state.gate, self.state.reason = _latest_gate(events)
            if self.state.gate == "passed" and builder_failed:
                self.state.reason = "builder failed"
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
