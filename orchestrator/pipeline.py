"""Stage-based, resumable factory pipeline.

``run_pipeline`` in :mod:`orchestrator.main` is a thin wrapper around
:class:`Pipeline`. A run advances through :data:`STAGES`; ``state.stage``
names the last **completed** milestone. After every completed stage the
pipeline stores the worktree changeset hash and the milestone next to it
in ``_meta/<task>/state.json``. A restart with the same task id skips
every milestone at or before ``state.stage`` and refuses to continue
when the worktree no longer matches that checkpoint (fail closed).

A crash inside a stage that already changed the worktree (for example
while the builder runs) therefore blocks a resume until the worktree is
restored. That is intentional: evidence is reused only while the
checkpoint still describes the tree. ``state.stage == "sealed"`` redoes
the pending apply only, ``"done"`` returns the recorded result without
publishing new events.

Events, the gate/review protocol and :class:`PipelineResult` are
unchanged; this module only moves the previous inline behaviour into
named stages.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from agents.plan_schema import format_plan_schema_reason, validate_plan
from events.schema import AGENT_ORCHESTRATOR, SUBJECTS, make_event, new_task_id
from orchestrator.apply import (
    ApplyError,
    Receipt,
    apply_changes,
    load_receipt,
    write_receipt,
)
from orchestrator.changeset import (
    changeset_hash,
    lock_after_tester,
    snapshot_baseline,
    snapshot_changes,
)
from orchestrator.nats_client import connect_js, publish_event, replay_task_events
from orchestrator.outputs import write_output
from orchestrator.policy import is_valid_task_id
from orchestrator.sandbox import run_process
from orchestrator.target_contract import (
    ContractError,
    gate_cli_flags,
    is_green,
    load_contract,
    preflight,
    run_command,
    test_command_flags,
    tester_cli_flags,
)
from orchestrator.worktree import (
    create_worktree,
    meta_dir,
    remove_worktree,
    worktree_path,
)

FACTORY_ROOT = Path(__file__).resolve().parents[1]

STAGES: tuple[str, ...] = (
    "created",
    "research",
    "plan",
    "test",
    "build_gate",
    "review",
    "sealed",
    "done",
)

STATE_FILE = "state.json"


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
    repairs: int = 0
    builder_attempts: int = 0
    attempt_repair_reason: str | None = None
    applied: tuple[str, ...] = ()
    apply_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "stage": self.stage,
            "changesetHash": self.changeset_hash,
            "gate": self.gate,
            "reason": self.reason,
            "review": self.review,
            "reviewHash": self.review_hash,
            "reviewMode": self.review_mode,
            "repairs": self.repairs,
            "builderAttempts": self.builder_attempts,
            "attemptRepairReason": self.attempt_repair_reason,
            "applied": list(self.applied),
            "applyError": self.apply_error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PipelineState:
        if not isinstance(data, dict):
            raise StateError("pipeline state must be a JSON object")
        task_id = data.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            raise StateError("pipeline state has no taskId")
        stage = data.get("stage", "created")
        if stage not in STAGES:
            raise StateError(f"unknown pipeline stage: {stage!r}")
        applied = data.get("applied") or []
        if not isinstance(applied, list) or not all(isinstance(item, str) for item in applied):
            raise StateError("pipeline state 'applied' must be a list of paths")
        repairs = data.get("repairs", 0)
        builder_attempts = data.get("builderAttempts", 0)
        for name, value in (("repairs", repairs), ("builderAttempts", builder_attempts)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise StateError(f"pipeline state {name!r} must be an integer")
        return cls(
            task_id=task_id,
            stage=stage,
            changeset_hash=_text(data, "changesetHash"),
            gate=_text(data, "gate") or "rejected",
            reason=_text(data, "reason"),
            review=_text(data, "review") or "missing",
            review_hash=_text(data, "reviewHash"),
            review_mode=_text(data, "reviewMode"),
            repairs=repairs,
            builder_attempts=builder_attempts,
            attempt_repair_reason=_optional_text(data, "attemptRepairReason"),
            applied=tuple(applied),
            apply_error=_optional_text(data, "applyError"),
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
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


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
    if state.stage == "created":
        return
    current = changeset_hash(snapshot_changes(worktree))
    if state.changeset_hash != current:
        raise RuntimeError("worktree changed since checkpoint")


@dataclass(frozen=True)
class PipelinePaths:
    """Sidecar files of one task. None of them live inside the worktree."""

    sidecar: Path
    plan: Path
    research: Path
    lock: Path
    outputs: Path
    baseline: Path
    state: Path
    receipt: Path

    @classmethod
    def for_task(cls, worktree_root: Path, task_id: str) -> PipelinePaths:
        sidecar = meta_dir(worktree_root, task_id)
        return cls(
            sidecar=sidecar,
            plan=sidecar / "plan.md",
            research=sidecar / "research.md",
            lock=sidecar / "tester.lock.json",
            outputs=sidecar / "outputs",
            baseline=sidecar / "baseline.json",
            state=sidecar / STATE_FILE,
            receipt=sidecar / "receipt.json",
        )


@dataclass
class PipelineResult:
    task_id: str
    gate: str
    reason: str
    worktree: Path
    exit_code: int
    review: str = "missing"
    repairs: int = 0
    applied: tuple[str, ...] = ()
    apply_error: str | None = None
    review_mode: str = ""


def _command(target: str) -> list[str]:
    if target.endswith(".py"):
        return [sys.executable, str(Path(target))]
    return [sys.executable, "-m", target]


async def _run_process(
    cmd: list[str], timeout: int, env: dict[str, str], role: str
) -> tuple[int, str, bool]:
    return await run_process(cmd, timeout, env, role)  # type: ignore[arg-type]


def _latest_gate(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return "passed", str(event.get("payload", {}).get("reason", ""))
        if event["type"] == SUBJECTS["factory.gate.rejected"]:
            return "rejected", str(event.get("payload", {}).get("reason", ""))
    return "rejected", "no gate event published"


def _latest_review(events: list[dict]) -> tuple[str, str]:
    for event in reversed(events):
        payload = event.get("payload") or {}
        if event["type"] == SUBJECTS["factory.review.passed"]:
            return "passed", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.rejected"]:
            return "rejected", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.unavailable"]:
            return "unavailable", str(payload.get("reason", ""))
        if event["type"] == SUBJECTS["factory.review.needs_human"]:
            return "needs_human", str(payload.get("reason", ""))
    return "missing", "no review event published"


def _latest_review_hash(events: list[dict]) -> str:
    """Return changesetHash from the latest review event, or empty."""
    review_types = {
        SUBJECTS["factory.review.passed"],
        SUBJECTS["factory.review.rejected"],
        SUBJECTS["factory.review.unavailable"],
        SUBJECTS["factory.review.needs_human"],
    }
    for event in reversed(events):
        if event["type"] in review_types:
            return str((event.get("payload") or {}).get("changesetHash") or "")
    return ""


def _latest_review_mode(events: list[dict]) -> str:
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.review.passed"]:
            return str((event.get("payload") or {}).get("mode") or "")
    return ""


def _has_type(events: list[dict], type_: str) -> bool:
    return any(event["type"] == type_ for event in events)


def _latest_event_id(events: list[dict], type_: str) -> str:
    for event in reversed(events):
        if event["type"] == type_:
            return str(event.get("eventId") or "")
    return ""


def _review_event_id(events: list[dict], review: str) -> str:
    subject = {
        "passed": SUBJECTS["factory.review.passed"],
        "rejected": SUBJECTS["factory.review.rejected"],
        "unavailable": SUBJECTS["factory.review.unavailable"],
        "needs_human": SUBJECTS["factory.review.needs_human"],
    }.get(review)
    return _latest_event_id(events, subject) if subject else ""


def gate_approved_hash(events: list[dict]) -> str:
    """Return changesetHash from the latest factory.gate.passed, or empty."""
    for event in reversed(events):
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return str((event.get("payload") or {}).get("changesetHash") or "")
    return ""


class Pipeline:
    """One run: one worktree, six stages, one durable checkpoint per stage."""

    def __init__(
        self,
        ticket: Path | str,
        repo: Path | str,
        nats_url: str,
        worktree_root: Path | str,
        max_turns: int,
        timeout: int,
        cleanup: bool,
        builder: str,
        verifier: str,
        planner: str,
        tester: str,
        reviewer: str,
        researcher: str | None = None,
        max_repairs: int = 2,
        apply: bool = False,
        review_mode: str = "strict",
        task_id: str | None = None,
        repair_reason: str | None = None,
        repair_of: str | None = None,
    ) -> None:
        self.ticket = Path(ticket).resolve()
        self.repo = Path(repo).resolve()
        self.worktree_root = Path(worktree_root)
        if task_id is None:
            task_id = new_task_id()
        elif not is_valid_task_id(task_id):
            raise ValueError(f"invalid task id: {task_id!r}")
        self.task_id = task_id
        # Raises before any NATS connection or worktree is created.
        self.contract = load_contract(self.repo)
        try:
            ticket_text = self.ticket.read_text(encoding="utf-8")[:200_000]
        except (OSError, UnicodeDecodeError):
            ticket_text = ""
        pf_errors, pf_warnings = preflight(self.repo, ticket_text)
        if pf_errors:
            raise ContractError("; ".join(pf_errors))
        for warning in pf_warnings:
            print(f"preflight warning: {warning}", file=sys.stderr)
        self.nats_url = nats_url
        self.max_turns = max_turns
        self.timeout = timeout
        self.cleanup = cleanup
        self.builder = builder
        self.verifier = verifier
        self.planner = planner
        self.tester = tester
        self.reviewer = reviewer
        self.researcher = researcher
        self.max_repairs = max_repairs
        self.apply = apply
        self.review_mode = review_mode
        self.repair_reason = repair_reason
        self.repair_of = repair_of

        self.worktree: Path | None = None
        self.sidecar: Path | None = None
        self.paths: PipelinePaths | None = None
        self.state = PipelineState(task_id=task_id)
        self.nc: Any = None
        self.js: Any = None
        self.env: dict[str, str] = {}
        self.common: list[str] = []

    # -- run ---------------------------------------------------------------

    async def execute(self) -> PipelineResult:
        self.nc, self.js = await connect_js(self.nats_url)
        try:
            self.worktree = await self._open_worktree()
            self._prepare_env()
            finished = self.state.stage == "done"
            if not finished:
                await self._run_stages()
                await self._publish_completed()
            return self._result()
        except Exception as exc:
            reason = f"orchestrator error: {exc}"
            # A crash must not rewrite an already published gate result: only
            # a run that never passed the gate gets a gate.rejected here.
            if self.state.gate != "passed":
                await publish_event(
                    self.js,
                    make_event(
                        self.task_id,
                        AGENT_ORCHESTRATOR,
                        SUBJECTS["factory.gate.rejected"],
                        {"reason": reason},
                    ),
                )
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.task.completed"],
                    {"gate": self.state.gate, "reason": reason},
                ),
            )
            return PipelineResult(
                self.task_id,
                self.state.gate,
                reason,
                self.worktree or Path("."),
                1,
                self.state.review,
                self.state.repairs,
            )
        finally:
            if self.cleanup and self.worktree is not None:
                remove_worktree(self.repo, self.worktree, self.task_id)
            await self.nc.close()

    async def _run_stages(self) -> None:
        handlers = {
            "research": self._research,
            "plan": self._plan,
            "test": self._test,
            "build_gate": self._build_gate,
            "review": self._review,
            "sealed": self._seal_apply,
        }
        if self.state.stage == "sealed":
            # Review is already done and sealed; finish the pending apply.
            await self._apply_sealed()
            self._advance("done")
            return
        for stage in STAGES[STAGES.index(self.state.stage) + 1 :]:
            if stage == "done":
                self._advance("done")
                break
            completed = await handlers[stage]()
            if not completed:
                return
            self._advance(stage)

    def _advance(self, stage: str) -> None:
        """Checkpoint: hash the worktree and record the completed milestone."""
        self.state.changeset_hash = changeset_hash(snapshot_changes(self.worktree_path))
        self.state.stage = stage
        self.state.save(self._paths().state)

    def _result(self) -> PipelineResult:
        passed = (
            self.state.gate == "passed"
            and self.state.review == "passed"
            and self.state.apply_error is None
        )
        return PipelineResult(
            self.task_id,
            self.state.gate,
            self.state.reason,
            self.worktree or Path("."),
            0 if passed else 1,
            self.state.review,
            self.state.repairs,
            self.state.applied,
            self.state.apply_error,
            self.state.review_mode,
        )

    async def _publish_completed(self) -> None:
        await publish_event(
            self.js,
            make_event(
                self.task_id,
                AGENT_ORCHESTRATOR,
                SUBJECTS["factory.task.completed"],
                {
                    "gate": self.state.gate,
                    "review": self.state.review,
                    "reason": self.state.reason,
                    "awaitingHuman": self.state.review == "needs_human",
                },
            ),
        )

    # -- worktree / state --------------------------------------------------

    def _paths(self) -> PipelinePaths:
        assert self.paths is not None
        return self.paths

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
        ensure_checkpoint_matches(state, worktree)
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
        )
        # Scoped lookup only: a brand-new task must not trigger a full-stream replay.
        events = await replay_task_events(self.js, self.task_id, include_legacy=False)
        if not _has_type(events, SUBJECTS["factory.task.created"]):
            await self._publish_task_created(worktree)
        if self.repair_reason and not _has_type(events, SUBJECTS["factory.repair.started"]):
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
            "--max-turns",
            str(self.max_turns),
        ]

    # -- stage helpers -----------------------------------------------------

    async def _echo(self, output: str) -> None:
        if output.strip():
            print(output, end="" if output.endswith("\n") else "\n")

    @property
    def worktree_path(self) -> Path:
        """The open worktree; assigned before any stage handler runs."""
        assert self.worktree is not None
        return self.worktree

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
            print(f"could not store {role} output: {exc}", file=sys.stderr)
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

    # -- stages ------------------------------------------------------------

    async def _research(self) -> bool:
        if not self.researcher:
            return True
        cmd = _command(self.researcher) + self.common + [
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().research),
        ]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "researcher")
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
            "--ticket",
            str(self.ticket),
            "--output",
            str(self._paths().plan),
        ]
        if self.researcher:
            cmd += ["--research", str(self._paths().research)]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "planner")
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
        return True

    async def _test(self) -> bool:
        contract = self.contract
        cmd = (
            _command(self.tester)
            + self.common
            + tester_cli_flags(contract)
            + test_command_flags(contract)
            + [
                "--ticket",
                str(self.ticket),
                "--plan",
                str(self._paths().plan),
            ]
        )
        if self.researcher:
            cmd += ["--research", str(self._paths().research)]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "tester")
        await self._echo(out)
        await self._record_output("tester", out, code, timed_out)
        if timed_out or code != 0:
            await self._reject(
                "timeout" if timed_out else f"tester exit {code}",
                role="tester",
                status="timeout" if timed_out else "crash",
            )
            return False
        if is_green(
            run_command(self.worktree_path, contract.command, timeout=self.timeout)[0],
            contract.tester_red_exit_codes or contract.green_exit_codes,
        ):
            await self._reject("tester did not leave failing tests")
            return False
        await self._publish_changeset("tester")
        lock = lock_after_tester(
            self.worktree_path,
            contract.write_roots,
            snapshot_changes(self.worktree_path),
        )
        self._paths().lock.write_text(
            json.dumps(lock, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        return True

    async def _build_gate(self) -> bool:
        contract = self.contract
        while True:
            cmd = (
                _command(self.builder)
                + self.common
                + tester_cli_flags(contract)
                + test_command_flags(contract)
                + [
                    "--ticket",
                    str(self.ticket),
                    "--plan",
                    str(self._paths().plan),
                ]
            )
            if self.researcher:
                cmd += ["--research", str(self._paths().research)]
            if self.state.attempt_repair_reason:
                cmd += ["--repair-reason", self.state.attempt_repair_reason]
            code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "builder")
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
                str(self.timeout),
                "--tester-lock",
                str(self._paths().lock),
                "--output-dir",
                str(self._paths().outputs),
            ]
            v_code, v_out, v_timeout = await _run_process(
                v_cmd, self.timeout, self.env, "verifier"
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
            if self.state.builder_attempts > 0 and self.state.repairs < self.max_repairs:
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

    async def _review(self) -> bool:
        if self.state.gate != "passed":
            return True
        cmd = _command(self.reviewer) + self.common + [
            "--output-dir",
            str(self._paths().outputs),
        ]
        code, out, timed_out = await _run_process(cmd, self.timeout, self.env, "reviewer")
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
        review, review_reason = _latest_review(events)
        self.state.review_hash = _latest_review_hash(events)
        self.state.review_mode = _latest_review_mode(events)
        if review in {"passed", "needs_human"} and (
            not self.state.review_hash or self.state.review_hash != gate_approved_hash(events)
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
        self.state.review = review
        return True

    async def _seal_apply(self) -> bool:
        if self.state.gate != "passed" or self.state.review not in {
            "passed",
            "needs_human",
        }:
            return True
        events = await replay_task_events(self.js, self.task_id)
        if not _has_type(events, SUBJECTS["factory.run.sealed"]):
            entries = snapshot_changes(self.worktree_path)
            digest = changeset_hash(entries)
            approved = gate_approved_hash(events)
            if not approved or approved != digest:
                # Not sealed: no receipt, no sealed event. Stop here instead
                # of checkpointing a "sealed" stage that never sealed.
                self.state.apply_error = "worktree changed after gate"
                self.state.reason = self.state.apply_error
                return False
            baseline = json.loads(self._paths().baseline.read_text(encoding="utf-8"))
            receipt = Receipt(
                task_id=self.task_id,
                changeset_hash=digest,
                files=entries,
                baseline=baseline,
                gate_event_id=_latest_event_id(events, SUBJECTS["factory.gate.passed"]),
                review_event_id=_review_event_id(events, self.state.review),
                review_verdict=self.state.review,
                target=str(self.repo),
                review_changeset_hash=self.state.review_hash,
            )
            write_receipt(self._paths().receipt, receipt)
            await publish_event(
                self.js,
                make_event(
                    self.task_id,
                    AGENT_ORCHESTRATOR,
                    SUBJECTS["factory.run.sealed"],
                    {
                        "changesetHash": digest,
                        "gateEventId": receipt.gate_event_id,
                        "reviewEventId": receipt.review_event_id,
                        "reviewVerdict": self.state.review,
                        "reviewChangesetHash": self.state.review_hash,
                        "awaitingHuman": self.state.review == "needs_human",
                        "baselineHash": hashlib.sha256(
                            json.dumps(
                                baseline, sort_keys=True, separators=(",", ":")
                            ).encode()
                        ).hexdigest(),
                    },
                ),
            )
        await self._apply_sealed()
        return True

    async def _apply_sealed(self) -> None:
        """Apply a sealed receipt; safe to call again after a crash."""
        if not self.apply or self.state.review != "passed" or self.state.applied:
            return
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
        self.state.save(self._paths().state)
