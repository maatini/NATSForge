"""PlanStageMixin: pipeline stage methods extracted verbatim from Pipeline
(plan Phase 3A). Behaviour is unchanged; Pipeline composes the mixins."""

from __future__ import annotations

import json
import logging

from agents.plan_schema import (
    format_plan_schema_reason,
    task_class_line,
    validate_plan,
)
from events.schema import SUBJECTS, plan_publication
from orchestrator.changeset import (
    changed_paths,
    freeze_paths,
    lock_after_tester,
    snapshot_changes,
)
from orchestrator.checkpoint import check_acceptance, check_files, read_artifact
from orchestrator.delivery import collect_artifacts
from orchestrator.nats_client import replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _has_type, _run_process
from orchestrator.plan_modules import planned_new_modules
from orchestrator.target_contract import run_tester_command as run_command
from orchestrator.target_contract import (
    test_command_flags,
    tester_cli_flags,
    write_allowed,
)
from orchestrator.test_contract import test_contract_rejection

logger = logging.getLogger(__name__)


class PlanStageMixin(PipelineContextBase):

    async def _research(self) -> bool:
        module = self._research_module()
        cmd = _command(module) + self.common + [
            "--max-turns",
            str(self._role_turns("researcher")),
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().research),
        ] + self._effort_flag("researcher")
        await self._reserve("researcher")
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "researcher"
        )
        await self._echo(out)
        await self._record_output("researcher", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if (
            timed_out
            or code != 0
            or not _has_type(self._stage_events(events), SUBJECTS["factory.research.published"])
        ):
            await self._reject(
                "timeout" if timed_out else f"researcher exit {code}",
                role="researcher",
                status="timeout" if timed_out else "crash",
            )
            return False
        return True

    async def _plan(self) -> bool:
        if self.state.order:
            check_acceptance(self.state, read_artifact(self.ticket))
        cmd = _command(self.planner) + self.common + [
            "--max-turns",
            str(self._role_turns("planner")),
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().plan),
            "--triage",
            str(self._paths().triage),
        ] + self._effort_flag("planner")
        if self._research_module() and self._paths().research.is_file():
            cmd += ["--research", str(self._paths().research)]
        if self.state.recovery:
            cmd += ["--planner-retries", str(self.state.order["recovery"]["plannerRetries"])]
            if self._paths().plan.exists() or self._paths().plan.is_symlink():
                await self._reject("unbound planner output")
                return False
        await self._reserve("planner")
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "planner"
        )
        await self._echo(out)
        await self._record_output("planner", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if timed_out or code != 0 or not _has_type(self._stage_events(events), SUBJECTS["factory.plan.published"]):
            await self._reject(
                "timeout" if timed_out else f"planner exit {code}",
                role="planner",
                status="timeout" if timed_out else "crash",
            )
            return False
        try:
            plan_text = self._paths().plan.read_bytes().decode()
        except OSError:
            plan_text = ""
        if self.state.recovery:
            plans = [e for e in self._stage_events(events) if e["type"] == "factory.plan.published"]
            if (len(plans) != 1 or plans[0].get("agentId") != "planner"
                    or self._paths().plan.is_symlink()
                    or plans[0]["payload"] != plan_publication(str(self._paths().plan), plan_text)):
                await self._reject("planner artifact differs from publication")
                return False
        errors = validate_plan(plan_text)
        if errors:
            await self._reject(
                format_plan_schema_reason(errors),
                role="planner",
                status="error",
            )
            return False
        # Plan schema v3: the plan must carry the triage classification.
        # A mismatch is a planner error rejected exactly like a missing
        # section — the planner no longer chooses the workflow.
        if self.state.classification is not None:
            line = task_class_line(plan_text)
            stored = self._classification_dict() or {}
            if line.task_class is None:
                await self._reject(
                    "invalid plan schema: missing task_class line",
                    role="planner",
                    status="error",
                )
                return False
            if line.task_class != stored.get("artifactType"):
                await self._reject(
                    "invalid plan schema: task_class does not match triage classification",
                    role="planner",
                    status="error",
                )
                return False
            if line.architecture and line.architecture != stored.get("architectureShape"):
                await self._reject(
                    "invalid plan schema: architecture does not match triage classification",
                    role="planner",
                    status="error",
                )
                return False
        if self.state.strategy_id == "research-only":
            self._collect_output_artifacts()
        return True

    def _collect_output_artifacts(self) -> None:
        self.state.output_artifacts = collect_artifacts(
            self._paths(), self.worktree_path, self.state.strategy_id,
            snapshot_changes(self.worktree_path) if self.state.strategy_id == "test-only" else (),
        )

    async def _confirm_strategy(self, plan_text: str) -> None:
        """Catalog v3: classification already resolved the workflow.

        Kept as a no-op anchor for callers that still invoke it; the
        plan schema check in ``_plan`` enforces the classification.
        """
        return None

    def _test_contract_rejection(self) -> str | None:
        paths = (entry.path for entry in snapshot_changes(self.worktree_path)
                 if entry.action == "write" and write_allowed(entry.path, self.contract.write_roots))
        return test_contract_rejection(self.worktree_path, paths)

    def _tester_violation(self, existing_before: dict, worktree_before: dict) -> str:
        contract = self.contract
        existing_after = freeze_paths(self.worktree_path, contract.write_roots)
        for path in sorted(existing_before):
            if existing_after.get(path) != existing_before[path]:
                return f"tester modified existing tests: {path}"
        worktree_after = freeze_paths(self.worktree_path, (".",))
        outside = [
            path
            for path in changed_paths(
                worktree_before, worktree_after, contract.ignored_allow
            )
            if not write_allowed(path, contract.write_roots)
        ]
        if outside:
            return f"tester modified files outside write_roots: {outside[0]}"
        return ""

    async def _test(self) -> bool:
        contract = self.contract
        if self._paths().lock.exists() or self._paths().lock.is_symlink():
            await self._reject("tester lock already exists")
            return False
        # Existing files under the write roots are the test asset: snapshot
        # their digests before the tester runs so a tester that rewrites or
        # deletes them is rejected here instead of locking the damage in.
        # Files listed in [tester].mutable_existing are the declared
        # exception: the tester may rewrite exactly those, and their new
        # version is then frozen by the lock like every other test file.
        mutable_existing = set(contract.mutable_existing)
        worktree_before = freeze_paths(self.worktree_path, (".",))
        existing_before = {
            path: digest
            for path, digest in freeze_paths(
                self.worktree_path, contract.write_roots
            ).items()
            if path not in mutable_existing
        }
        cmd = (
            _command(self.tester)
            + self.common
            + tester_cli_flags(contract)
            + test_command_flags(contract)
            + [
                "--max-turns",
                str(self._role_turns("tester")),
                "--strategy",
                self.state.strategy_id,
                "--ticket",
                str(self.ticket),
                "--plan",
                str(self._paths().plan),
            ]
            + self._effort_flag("tester")
        )
        if self._paths().triage.is_file():
            cmd += ["--triage", str(self._paths().triage)]
        if self._paths().research.is_file():
            cmd += ["--research", str(self._paths().research)]
        await self._reserve("tester")
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "tester"
        )
        await self._echo(out)
        await self._record_output("tester", out, code, timed_out)
        if timed_out or code != 0:
            await self._reject(
                "timeout" if timed_out else f"tester exit {code}",
                role="tester",
                status="timeout" if timed_out else "crash",
            )
            return False
        if violation := self._tester_violation(existing_before, worktree_before):
            if self.state.recovery:
                self.state.recovery['stop'] = 'protection'
            await self._reject(violation)
            return False
        if self.state.recovery:
            check_files(self.state, self._paths())
        new_tests = {
            entry.path
            for entry in snapshot_changes(self.worktree_path)
            if entry.action == "write"
            and entry.path not in existing_before
            and write_allowed(entry.path, contract.write_roots)
        } if contract.builtin_pytest else set()
        if rejection := self._test_contract_rejection():
            if self.state.recovery:
                self.state.recovery['stop'] = ('test-conflict' if rejection.startswith('test contract conflict:')
                                               else 'test-unavailable')
            await self._reject(rejection)
            return False
        result = run_command(self.worktree_path, contract, timeout=self._stage_timeout())
        if violation := self._tester_violation(existing_before, worktree_before):
            if self.state.recovery:
                self.state.recovery['stop'] = 'protection'
            await self._reject(violation)
            return False
        try:
            plan_text = self._paths().plan.read_text(encoding="utf-8")
        except OSError:
            plan_text = ""
        planned_modules = planned_new_modules(
            plan_text,
            self.worktree_path,
            excluded_roots=contract.write_roots,
        )
        rejection = contract.red_rejection(
            result, new_tests, planned_modules=planned_modules
        )
        if rejection:
            if self.state.recovery:
                self.state.recovery['stop'] = 'red'
            await self._reject(rejection)
            return False
        if rejection := self._test_contract_rejection():
            if self.state.recovery:
                self.state.recovery['stop'] = ('test-conflict' if rejection.startswith('test contract conflict:')
                                               else 'test-unavailable')
            await self._reject(rejection)
            return False
        await self._publish_changeset("tester")
        lock = lock_after_tester(
            self.worktree_path,
            contract.write_roots,
            snapshot_changes(self.worktree_path),
            mutable_existing=tuple(sorted(mutable_existing)),
        )
        with self._paths().lock.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(lock, sort_keys=True, indent=2) + "\n")
        if self.state.strategy_id == "test-only":
            # Confirmed RED is the deliverable: collect the tester changeset
            # and lock digests as output artifacts, then end as output.
            self._collect_output_artifacts()
        return True
