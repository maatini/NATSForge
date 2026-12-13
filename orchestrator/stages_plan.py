"""PlanStageMixin: pipeline stage methods extracted verbatim from Pipeline
(plan Phase 3A). Behaviour is unchanged; Pipeline composes the mixins."""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from agents.plan_schema import (
    format_plan_schema_reason,
    task_class_line,
    validate_plan,
)
from events.schema import SUBJECTS
from orchestrator.changeset import (
    freeze_paths,
    lock_after_tester,
    snapshot_changes,
)
from orchestrator.nats_client import replay_task_events
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_events import _command, _has_type, _run_process
from orchestrator.target_contract import (
    run_command,
    test_command_flags,
    tester_cli_flags,
)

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
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "researcher"
        )
        await self._echo(out)
        await self._record_output("researcher", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if (
            timed_out
            or code != 0
            or not _has_type(events, SUBJECTS["factory.research.published"])
        ):
            await self._reject(
                "timeout" if timed_out else f"researcher exit {code}",
                role="researcher",
                status="timeout" if timed_out else "crash",
            )
            return False
        return True

    async def _plan(self) -> bool:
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
        code, out, timed_out = await _run_process(
            cmd, self._stage_timeout(), self.env, "planner"
        )
        await self._echo(out)
        await self._record_output("planner", out, code, timed_out)
        events = await replay_task_events(self.js, self.task_id)
        if timed_out or code != 0 or not _has_type(events, SUBJECTS["factory.plan.published"]):
            await self._reject(
                "timeout" if timed_out else f"planner exit {code}",
                role="planner",
                status="timeout" if timed_out else "crash",
            )
            return False
        try:
            plan_text = self._paths().plan.read_text(encoding="utf-8")
        except OSError:
            plan_text = ""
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
        artifacts: list[dict[str, Any]] = []
        candidates = (
            ("triage", self._paths().triage),
            ("architecture", self._paths().architecture),
            ("research", self._paths().research),
            ("plan", self._paths().plan),
        )
        for role, path in candidates:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            artifacts.append(
                {
                    "role": role,
                    "path": str(path),
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "chars": len(text),
                }
            )
        if self.state.strategy_id == "test-only":
            # The tester changeset and its lock are the deliverable of this
            # strategy: record file + digest per entry and the lock file.
            entries = snapshot_changes(self.worktree_path)
            for entry in entries:
                artifacts.append(
                    {
                        "role": "tester",
                        "path": entry.path,
                        "sha256": entry.digest,
                        "chars": 0,
                        "action": entry.action,
                    }
                )
            lock_path = self._paths().lock
            if lock_path.is_file():
                text = lock_path.read_text(encoding="utf-8")
                artifacts.append(
                    {
                        "role": "tester-lock",
                        "path": str(lock_path),
                        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        "chars": len(text),
                    }
                )
        self.state.output_artifacts = tuple(artifacts)

    async def _confirm_strategy(self, plan_text: str) -> None:
        """Catalog v3: classification already resolved the workflow.

        Kept as a no-op anchor for callers that still invoke it; the
        plan schema check in ``_plan`` enforces the classification.
        """
        return None

    async def _test(self) -> bool:
        contract = self.contract
        # Existing files under the write roots are the test asset: snapshot
        # their digests before the tester runs so a tester that rewrites or
        # deletes them is rejected here instead of locking the damage in.
        # Files listed in [tester].mutable_existing are the declared
        # exception: the tester may rewrite exactly those, and their new
        # version is then frozen by the lock like every other test file.
        mutable_existing = set(contract.mutable_existing)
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
        result = run_command(
            self.worktree_path, contract.command, timeout=self._stage_timeout()
        )
        if result.execution_error is not None:
            await self._reject(f"tester test command failed to execute: {result.execution_error}")
            return False
        if not contract.confirms_red(result):
            await self._reject("tester did not leave failing tests")
            return False
        existing_after = freeze_paths(self.worktree_path, contract.write_roots)
        for path in sorted(existing_before):
            if existing_after.get(path) != existing_before[path]:
                await self._reject(f"tester modified existing tests: {path}")
                return False
        await self._publish_changeset("tester")
        lock = lock_after_tester(
            self.worktree_path,
            contract.write_roots,
            snapshot_changes(self.worktree_path),
            mutable_existing=tuple(sorted(mutable_existing)),
        )
        self._paths().lock.write_text(
            json.dumps(lock, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        if self.state.strategy_id == "test-only":
            # Confirmed RED is the deliverable: collect the tester changeset
            # and lock digests as output artifacts, then end as output.
            self._collect_output_artifacts()
        return True
