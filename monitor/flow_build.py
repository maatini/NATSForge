"""Flow aggregation builder (extracted from monitor.flow.build_flow).

The builder holds the mutable accumulation state that used to be
closure variables inside build_flow; monitor.flow.build_flow is a
thin wrapper.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from events.schema import SUBJECTS
from monitor.flow import (  # noqa: F401  (builder inputs)
    FileChange,
    Flow,
    Outcome,
    OutputFile,
    RunContext,
    StageInput,
    StageRun,
    ToolCall,
    _duration,
    _finish_result,
    _finish_status,
    _role_of,
)

ROLE_ORDER = ("triage", "researcher", "planner", "tester", "builder", "gate", "reviewer")


class _FlowBuilder:
    def __init__(self, worktree_root: Path | None = None) -> None:
        self.worktree_root = worktree_root

    def build(self, events: list[dict[str, Any]]) -> Flow:  # noqa: C901 -- extracted loop; dispatch split is follow-up
        self.task_id = str(events[0].get("taskId") or "") if events else ""
        self.ticket_path: str | None = None
        self.repo: str | None = None
        self.worktree: str | None = None
        self.test_command: tuple[str, ...] = ()
        self.created_at: str | None = None
        self.finished_at: str | None = None
        self.latest_plan: tuple[str, int | None] | None = None
        self.latest_research: tuple[str, int | None] | None = None
        self.repair_reason: str | None = None
        self.repair_attempt = 0
        self.gate_state = "pending"
        self.review_state = "missing"
        self.human_state = "missing"
        self.review_request_id = ""
        self.sealed_hash = ""
        self.outcome_reason = ""
        self.cancelled = False
        self.strategy_id: str | None = None
        self.strategy_hint: str | None = None
        self.triage_outcome: str | None = None
        self.triage_reason_code: str | None = None
        self.outcome_strategy_id: str | None = None
        self.outcome_triage_outcome: str | None = None
        self.outcome_triage_reason_code: str | None = None
        self.classification: dict[str, Any] | None = None
        self.outcome_classification: dict[str, Any] | None = None

        self.runs: list[StageRun] = []
        self.open_runs: dict[str, StageRun] = {}
        self.last_runs: dict[str, StageRun] = {}
        self.attempts: dict[str, int] = {}
        self.orphans: list[dict[str, Any]] = []

        self.sidecar_dir = (
            str(Path(self.worktree_root) / "_meta" / self.task_id)
            if self.worktree_root is not None and self.task_id
            else None
        )

        def classification_of(payload: dict[str, Any]) -> dict[str, Any] | None:
            """Flat classification projection of one payload, or None.

            ``triage.decided``/``task.completed`` carry a nested
            ``classification`` dict; ``triage.assessed`` carries the same keys
            flat. Only values the payload actually carries are copied —
            running statuses stay unknown instead of guessed.
            """
            raw = payload.get("classification")
            source = raw if isinstance(raw, dict) else payload
            keys = (
                "workIntent",
                "artifactType",
                "scope",
                "risk",
                "confidence",
                "effortClass",
                "needsResearch",
                "architectureShape",
                "architectureLayout",
                "architectureOrganization",
            )
            projected = {key: source[key] for key in keys if source.get(key) is not None}
            if not projected and isinstance(raw, dict):
                return {str(key): value for key, value in raw.items() if value is not None}
            return projected or None

        def inputs_for(role: str, *, repair: str | None) -> list[StageInput]:
            ticket = StageInput(kind="ticket", path=self.ticket_path)
            plan = (
                StageInput(kind="plan", path=self.latest_plan[0], chars=self.latest_plan[1])
                if self.latest_plan
                else None
            )
            research = (
                StageInput(kind="research", path=self.latest_research[0], chars=self.latest_research[1])
                if self.latest_research
                else None
            )
            evidence = (
                [StageInput(kind="evidence", path=self.worktree)]
                if self.worktree
                else [StageInput(kind="evidence")]
            )
            if role == "triage":
                return [ticket]
            if role == "researcher":
                return [ticket]
            if role == "planner":
                return [ticket] + ([research] if research else [])
            if role == "tester":
                return [ticket] + ([plan] if plan else []) + ([research] if research else [])
            if role == "builder":
                items = [ticket] + ([plan] if plan else []) + ([research] if research else [])
                if repair:
                    items.append(StageInput(kind="repair", reason=repair))
                return items
            if role in {"gate", "reviewer"}:
                # Isolation: the gate and reviewer never receive the ticket or plan.
                return evidence
            return []

        def new_run(
            role: str,
            event: dict[str, Any],
            *,
            source: str = "agent",
            started_at: str | None = None,
            inputs: list[StageInput] | None = None,
        ) -> StageRun:
            previous = self.open_runs.get(role)
            if previous is not None and previous.status == "running":
                finish(previous, "incomplete", event.get("timestamp"))
            self.attempts[role] = self.attempts.get(role, 0) + 1
            run = StageRun(
                role=role,
                attempt=self.attempts[role],
                source=source,
                started_at=started_at if started_at is not None else event.get("timestamp"),
                inputs=list(inputs if inputs is not None else inputs_for(role, repair=self.repair_reason)),
            )
            run.events.append(event)
            self.runs.append(run)
            self.open_runs[role] = run
            self.last_runs[role] = run
            return run

        def finish(
            run: StageRun,
            status: str,
            timestamp: str | None,
            *,
            result: str | None = None,
            detail: str | None = None,
            replayed: int | None = None,
        ) -> None:
            run.status = status
            run.finished_at = timestamp
            run.duration_s = _duration(run.started_at, timestamp)
            if result is not None:
                run.result = result
            if detail is not None:
                run.result_detail = detail
            if replayed is not None:
                run.replayed_events = replayed
            if self.open_runs.get(run.role) is run:
                self.open_runs.pop(run.role, None)

        for index, event in enumerate(events):
            event_type = str(event.get("type") or "")
            payload = event.get("payload") or {}
            timestamp = event.get("timestamp")
            role = _role_of(event)

            if event_type == SUBJECTS["factory.task.created"]:
                self.created_at = timestamp
                self.ticket_path = str(payload.get("ticketPath") or "") or None
                self.repo = str(payload.get("repo") or "") or None
                self.worktree = str(payload.get("worktree") or "") or None
                raw_command = payload.get("testCommand")
                if isinstance(raw_command, list):
                    self.test_command = tuple(str(part) for part in raw_command)
                self.strategy_id = str(payload.get("strategyId") or "") or None
                self.strategy_hint = str(payload.get("strategyHint") or "") or None
                self.triage_outcome = str(payload.get("triageOutcome") or "") or None
                self.triage_reason_code = str(payload.get("triageReasonCode") or "") or None

            elif event_type == SUBJECTS["factory.triage.rejected"]:
                # Deterministic reject chain (spec §6): created -> rejected ->
                # completed. The event becomes its own triage stage card so the
                # flow shows it; the run context picks up strategy/outcome.
                self.strategy_id = str(payload.get("strategyId") or "") or self.strategy_id
                self.triage_outcome = "reject"
                self.triage_reason_code = (
                    str(payload.get("reasonCode") or "") or self.triage_reason_code
                )
                run = StageRun(
                    role="triage",
                    attempt=1,
                    source="orchestrator",
                    status="rejected",
                    started_at=timestamp,
                    finished_at=timestamp,
                    duration_s=0.0,
                    inputs=[StageInput(kind="reason", reason=str(payload.get("reason") or ""))],
                    result=str(payload.get("reason") or "") or "reject",
                    result_detail=str(payload.get("reason") or ""),
                )
                run.events.append(event)
                self.runs.append(run)
                self.last_runs["triage"] = run

            elif event_type == SUBJECTS["factory.triage.assessed"]:
                # Catalog v3: the triage agent published its classification.
                # The assembled summary lands on the context; the event joins
                # the triage card an agent.started opened, or opens one when
                # the agent published no started event.
                assessed = classification_of(payload)
                if assessed:
                    self.classification = assessed
                run_lookup = self.open_runs.get("triage") or self.last_runs.get("triage")
                if run_lookup is None:
                    run = StageRun(
                        role="triage",
                        attempt=1,
                        source="agent",
                        status="ok",
                        started_at=timestamp,
                        finished_at=timestamp,
                        duration_s=0.0,
                        inputs=inputs_for("triage", repair=None),
                    )
                    self.runs.append(run)
                    self.open_runs["triage"] = run
                    self.last_runs["triage"] = run
                else:
                    run = run_lookup
                run.events.append(event)
                if payload.get("path"):
                    chars = payload.get("chars")
                    run.outputs.append(
                        StageInput(
                            kind="classification",
                            path=str(payload["path"]) or None,
                            chars=int(chars) if isinstance(chars, int) else None,
                            event_index=index,
                        )
                    )

            elif event_type == SUBJECTS["factory.triage.decided"]:
                # Planner adoption / escalation (spec §5). Only terminal
                # outcomes (reject/needs_human) get a stage card; a plain
                # "run" adoption stays visible as context + outcome fields.
                decided_strategy = str(payload.get("strategyId") or "") or None
                decided_outcome = str(payload.get("outcome") or "") or None
                decided_reason_code = str(payload.get("reasonCode") or "") or None
                if decided_strategy:
                    self.strategy_id = decided_strategy
                if decided_outcome:
                    self.triage_outcome = decided_outcome
                if decided_reason_code:
                    self.triage_reason_code = decided_reason_code
                decided_classification = classification_of(payload)
                if decided_classification:
                    self.classification = decided_classification
                if decided_outcome in {"reject", "needs_human"}:
                    status = "rejected" if decided_outcome == "reject" else "needs_human"
                    run = StageRun(
                        role="triage",
                        attempt=1,
                        source="orchestrator",
                        status=status,
                        started_at=timestamp,
                        finished_at=timestamp,
                        duration_s=0.0,
                        inputs=[StageInput(kind="reason", reason=str(payload.get("reason") or ""))],
                        result=str(payload.get("reason") or "") or status,
                        result_detail=str(payload.get("reason") or ""),
                    )
                    run.events.append(event)
                    self.runs.append(run)
                    self.last_runs["triage"] = run

            elif event_type == SUBJECTS["factory.agent.started"]:
                if role == "gate":
                    run = new_run("gate", event, inputs=inputs_for("gate", repair=None))
                else:
                    run = new_run(role, event, inputs=inputs_for(role, repair=self.repair_reason))
                    if role == "builder":
                        self.repair_reason = None
                run.model = str(payload.get("model") or "") or None
                run.provider = str(payload.get("provider") or "") or None
                run.effort = str(payload.get("effort") or "") or None
                if payload.get("worktree") and not self.worktree:
                    self.worktree = str(payload["worktree"])
                if run is None:  # pragma: no cover - defensive
                    self.orphans.append(event)

            elif event_type == SUBJECTS["factory.verifier.started"]:
                self.worktree = str(payload.get("worktree") or "") or self.worktree
                new_run("gate", event, inputs=inputs_for("gate", repair=None))

            elif event_type in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]}:
                self.gate_state = "passed" if event_type == SUBJECTS["factory.gate.passed"] else "rejected"
                reason = str(payload.get("reason") or "")
                run_lookup = self.open_runs.get("gate") or self.last_runs.get("gate")
                if run_lookup is None:
                    run = new_run("gate", event, source="orchestrator", started_at=None)
                    run.started_at = None
                else:
                    run = run_lookup
                    run.events.append(event)
                replayed = payload.get("eventCount")
                finish(
                    run,
                    self.gate_state,
                    timestamp,
                    result=reason or self.gate_state,
                    detail=reason,
                    replayed=int(replayed) if isinstance(replayed, int) else None,
                )

            elif event_type in {
                SUBJECTS["factory.review.passed"],
                SUBJECTS["factory.review.rejected"],
                SUBJECTS["factory.review.needs_human"],
            }:
                if event_type == SUBJECTS["factory.review.passed"]:
                    self.review_state = "passed"
                elif event_type == SUBJECTS["factory.review.rejected"]:
                    self.review_state = "rejected"
                else:
                    self.review_state = "needs_human"
                    self.review_request_id = str(event.get("eventId") or "")
                reason = str(payload.get("reason") or "")
                run_lookup = self.open_runs.get("reviewer") or self.last_runs.get("reviewer")
                if run_lookup is None:
                    run = new_run("reviewer", event, source="orchestrator", started_at=None)
                    run.started_at = None
                else:
                    run = run_lookup
                    run.events.append(event)
                replayed = payload.get("eventCount")
                finish(
                    run,
                    self.review_state,
                    timestamp,
                    result=reason or self.review_state,
                    detail=reason,
                    replayed=int(replayed) if isinstance(replayed, int) else None,
                )

            elif event_type == SUBJECTS["factory.run.sealed"]:
                self.sealed_hash = str(payload.get("changesetHash") or "")

            elif event_type == SUBJECTS["factory.human.decision"]:
                decision = str(payload.get("decision") or "")
                decision = decision if decision in {"approved", "rejected"} else "rejected"
                bound = bool(self.review_request_id) and (
                    str(payload.get("reviewEventId") or "") == self.review_request_id
                )
                changeset = str(payload.get("changesetHash") or "")
                if bound and self.sealed_hash and changeset and changeset != self.sealed_hash:
                    bound = False
                self.human_state = decision if bound else "invalid"
                reason = str(payload.get("reason") or "")
                run = StageRun(
                    role="human",
                    attempt=1,
                    source="human",
                    status=self.human_state,
                    started_at=timestamp,
                    finished_at=timestamp,
                    duration_s=0.0,
                    inputs=[StageInput(kind="reason", reason=reason)],
                    result=reason or self.human_state,
                    result_detail=reason,
                )
                run.events.append(event)
                self.runs.append(run)
                self.last_runs["human"] = run

            elif event_type == SUBJECTS["factory.agent.finished"]:
                status = _finish_status(payload)
                run_lookup = self.open_runs.get(role) or self.last_runs.get(role)
                if run_lookup is None:
                    run = new_run(role, event, source="orchestrator", started_at=None)
                    run.started_at = None
                else:
                    run = run_lookup
                    run.events.append(event)
                detail = str(payload.get("output") or payload.get("error") or "")
                if run.status == "running":
                    finish(run, status, timestamp, result=_finish_result(payload), detail=detail)
                else:
                    # Duplicate end event (agent + orchestrator): keep it as a note.
                    note = _finish_result(payload)
                    if note and note not in run.result_detail:
                        run.result_detail = (run.result_detail + "\n" + note).strip()

            elif event_type == SUBJECTS["factory.tool.call"]:
                run_lookup = self.open_runs.get(role) or self.last_runs.get(role)
                if run_lookup is None:
                    self.orphans.append(event)
                else:
                    run = run_lookup
                    run.events.append(event)
                    run.tool_calls.append(
                        ToolCall(
                            timestamp=timestamp,
                            tool=str(payload.get("tool") or "unknown"),
                            summary=str(payload.get("summary") or ""),
                            tool_use_id=str(payload.get("toolUseId") or "") or None,
                            event_index=index,
                        )
                    )

            elif event_type == SUBJECTS["factory.file.changed"]:
                run_lookup = self.open_runs.get(role) or self.last_runs.get(role)
                if run_lookup is None:
                    self.orphans.append(event)
                else:
                    run = run_lookup
                    run.events.append(event)
                    diff_size = payload.get("diffSize")
                    run.file_changes.append(
                        FileChange(
                            timestamp=timestamp,
                            path=str(payload.get("path") or ""),
                            diff_size=int(diff_size) if isinstance(diff_size, int) else None,
                            diff_hash=str(payload.get("diffHash") or "") or None,
                            event_index=index,
                        )
                    )

            elif event_type == SUBJECTS["factory.output.published"]:
                run_lookup = self.open_runs.get(role) or self.last_runs.get(role)
                if run_lookup is None:
                    self.orphans.append(event)
                else:
                    run = run_lookup
                    run.events.append(event)
                    chars = payload.get("chars")
                    exit_code = payload.get("exitCode")
                    run.output_files.append(
                        OutputFile(
                            role=role,
                            kind=str(payload.get("kind") or "output"),
                            path=str(payload.get("path") or ""),
                            chars=int(chars) if isinstance(chars, int) else None,
                            sha256=str(payload.get("sha256") or "") or None,
                            exit_code=int(exit_code) if isinstance(exit_code, int) else None,
                            timed_out=bool(payload.get("timedOut")),
                            event_index=index,
                        )
                    )

            elif event_type == SUBJECTS["factory.plan.published"]:
                path = str(payload.get("path") or "") or None
                chars = payload.get("chars")
                chars = int(chars) if isinstance(chars, int) else None
                if path:
                    self.latest_plan = (path, chars)
                run_lookup = self.open_runs.get("planner") or self.last_runs.get("planner")
                if run_lookup is None:
                    self.orphans.append(event)
                else:
                    run = run_lookup
                    run.events.append(event)
                    run.outputs.append(
                        StageInput(kind="plan", path=path, chars=chars, event_index=index)
                    )

            elif event_type == SUBJECTS["factory.research.published"]:
                path = str(payload.get("path") or "") or None
                chars = payload.get("chars")
                chars = int(chars) if isinstance(chars, int) else None
                if path:
                    self.latest_research = (path, chars)
                run_lookup = self.open_runs.get("researcher") or self.last_runs.get("researcher")
                if run_lookup is None:
                    self.orphans.append(event)
                else:
                    run = run_lookup
                    run.events.append(event)
                    run.outputs.append(
                        StageInput(kind="research", path=path, chars=chars, event_index=index)
                    )

            elif event_type == SUBJECTS["factory.repair.started"]:
                raw_attempt = payload.get("attempt")
                self.repair_attempt = int(raw_attempt) if isinstance(raw_attempt, int) else self.repair_attempt + 1
                reason = str(payload.get("reason") or "")
                self.repair_reason = reason or self.repair_reason
                run = StageRun(
                    role="repair",
                    attempt=self.repair_attempt,
                    source="orchestrator",
                    status="repair",
                    started_at=timestamp,
                    finished_at=timestamp,
                    duration_s=0.0,
                    inputs=[StageInput(kind="reason", reason=reason)],
                    result=reason or "repair requested",
                    result_detail=reason,
                )
                run.events.append(event)
                self.runs.append(run)
                self.last_runs["repair"] = run

            elif event_type == SUBJECTS["factory.task.completed"]:
                self.finished_at = timestamp
                self.gate_state = str(payload.get("gate") or self.gate_state)
                self.review_state = str(payload.get("review") or self.review_state)
                self.outcome_reason = str(payload.get("reason") or self.outcome_reason)
                self.outcome_strategy_id = str(payload.get("strategyId") or "") or None
                self.outcome_triage_outcome = str(payload.get("triageOutcome") or "") or None
                self.outcome_triage_reason_code = str(payload.get("reasonCode") or "") or None
                completed_classification = classification_of(payload)
                if completed_classification:
                    self.outcome_classification = completed_classification
                elif payload.get("effortClass") or payload.get("architectureShape"):
                    self.outcome_classification = {
                        key: payload[key]
                        for key in ("effortClass", "architectureShape")
                        if payload.get(key) is not None
                    }
                for run in list(self.open_runs.values()):
                    finish(run, "incomplete", timestamp)

            elif event_type == SUBJECTS["factory.task.cancelled"]:
                self.finished_at = timestamp
                self.cancelled = True
                self.outcome_reason = str(payload.get("reason") or "run cancelled")
                for run in list(self.open_runs.values()):
                    finish(run, "cancelled", timestamp)

        self.merge_allowed = self.gate_state == "passed" and (
            self.review_state == "passed"
            or (self.review_state == "needs_human" and self.human_state == "approved")
        )
        # Terminal event wins for the outcome fields; the context keeps the
        # resolved strategy (a planner adoption after plan still counts).
        self.final_strategy_id = self.outcome_strategy_id or self.strategy_id or "implement"
        self.outcome = Outcome(
            gate=self.gate_state,
            review=self.review_state,
            reason=self.outcome_reason,
            merge_allowed=self.merge_allowed,
            completed=self.finished_at is not None,
            cancelled=self.cancelled,
            human=self.human_state,
            strategy_id=self.outcome_strategy_id,
            triage_outcome=self.outcome_triage_outcome or self.triage_outcome,
            triage_reason_code=self.outcome_triage_reason_code or self.triage_reason_code,
            classification=self.outcome_classification or self.classification,
        )
        self.context = RunContext(
            ticket_path=self.ticket_path,
            ticket_name=Path(self.ticket_path).name if self.ticket_path else None,
            repo=self.repo,
            worktree=self.worktree,
            sidecar_dir=self.sidecar_dir,
            test_command=self.test_command,
            strategy_id=self.final_strategy_id,
            strategy_hint=self.strategy_hint,
            triage_outcome=self.triage_outcome,
            triage_reason_code=self.triage_reason_code,
            classification=self.classification,
        )
        return Flow(
            context=self.context,
            runs=self.runs,
            outcome=self.outcome,
            orphans=self.orphans,
            event_count=len(events),
            created_at=self.created_at,
            finished_at=self.finished_at,
            duration_s=_duration(self.created_at, self.finished_at),
        )
