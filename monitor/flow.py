"""Derived run history from a task's FACTORY events.

The flow is a *reading* of the event chain, not a second evidence store.
It groups the flat event list into stage runs (planner, tester, builder,
gate, reviewer, repair) so the monitor can show what each stage received,
what it did, and why it ended the way it did.

Rules:

* Stream order decides, never the timestamp. Timestamps only label.
* A stage opens on `agent.started` (gate on `verifier.started`) and closes
  on `agent.finished`, `gate.*`, or `review.*`.
* `agent.finished` may be published twice (agent + orchestrator fallback).
  The second one is attached as a note, not as a second stage.
* The reviewer publishes no `agent.finished`; its review event closes it.
* Missing fields stay missing. Nothing is inferred.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from events.schema import SUBJECTS

ROLE_ORDER = ("triage", "researcher", "planner", "tester", "builder", "gate", "reviewer")


@dataclass(frozen=True)
class StageInput:
    """One input the stage was given. `reason` is text, not a path."""

    kind: str
    path: str | None = None
    chars: int | None = None
    reason: str | None = None
    event_index: int | None = None


@dataclass(frozen=True)
class ToolCall:
    timestamp: str | None
    tool: str
    summary: str
    tool_use_id: str | None
    event_index: int


@dataclass(frozen=True)
class OutputFile:
    """A hashed full-text artifact published by a stage."""

    role: str
    kind: str
    path: str
    chars: int | None
    sha256: str | None
    exit_code: int | None = None
    timed_out: bool = False
    event_index: int | None = None


@dataclass(frozen=True)
class FileChange:
    timestamp: str | None
    path: str
    diff_size: int | None
    diff_hash: str | None
    event_index: int


@dataclass
class StageRun:
    role: str
    attempt: int
    source: str = "agent"  # agent | orchestrator
    status: str = "running"
    started_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None
    inputs: list[StageInput] = field(default_factory=list)
    outputs: list[StageInput] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    file_changes: list[FileChange] = field(default_factory=list)
    output_files: list[OutputFile] = field(default_factory=list)
    result: str = ""
    result_detail: str = ""
    replayed_events: int | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class RunContext:
    ticket_path: str | None = None
    ticket_name: str | None = None
    repo: str | None = None
    worktree: str | None = None
    sidecar_dir: str | None = None
    test_command: tuple[str, ...] = ()
    # Strategy triage (spec §6/§9): legacy events without strategyId
    # project as "implement"; the triage fields stay None until a
    # task.created/triage.* event names them.
    strategy_id: str | None = "implement"
    strategy_hint: str | None = None
    triage_outcome: str | None = None
    triage_reason_code: str | None = None
    # Catalog-v3 classification summary (triage agent): a flat dict of the
    # scalar classification keys, read defensively from the event payloads.
    # None until a triage.assessed/decided/completed event carries one.
    classification: dict[str, Any] | None = None


@dataclass(frozen=True)
class Outcome:
    gate: str = "pending"
    review: str = "missing"
    reason: str = ""
    merge_allowed: bool = False
    completed: bool = False
    cancelled: bool = False
    human: str = "missing"
    # Strategy triage projection (spec §6): mirrored from the terminal
    # event so the flow view needs no second pass over the event chain.
    strategy_id: str | None = None
    triage_outcome: str | None = None
    triage_reason_code: str | None = None
    # Same classification summary as RunContext, mirrored from the terminal
    # event when it carries one.
    classification: dict[str, Any] | None = None


@dataclass
class Flow:
    context: RunContext
    runs: list[StageRun]
    outcome: Outcome
    orphans: list[dict[str, Any]] = field(default_factory=list)
    event_count: int = 0
    created_at: str | None = None
    finished_at: str | None = None
    duration_s: float | None = None


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 1:
        return f"{seconds:.1f}s"
    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {rest}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def format_clock(value: str | None) -> str:
    parsed = parse_timestamp(value)
    if parsed is None:
        return ""
    try:
        local = parsed.astimezone()
    except (OverflowError, OSError, ValueError):
        return ""
    return local.strftime("%H:%M:%S")


def format_bytes(size: int | None) -> str:
    if size is None:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def format_count(size: int | None) -> str:
    if size is None:
        return ""
    return f"{int(size):,}"


def format_relative(value: str | None, *, now: datetime | None = None) -> str:
    """Short age label ("just now", "3m ago"); "" when unknowable."""
    parsed = parse_timestamp(value)
    if parsed is None:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    seconds = (current - parsed).total_seconds()
    if seconds < 0:
        return "just now"
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


def first_line(value: str | None) -> str:
    if not value:
        return ""
    for line in str(value).splitlines():
        if line.strip():
            return line.strip()
    return ""


def path_scope(path: str | None, *, worktree: str | None, sidecar_dir: str | None) -> str:
    """Return worktree | sidecar | outside for a path, best effort."""
    if not path:
        return ""
    if not Path(path).is_absolute():
        # A relative path carries no usable scope; do not resolve it against
        # the monitor's own cwd.
        return ""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return ""
    # The sidecar dir lives inside the worktree, so it has to win.
    for name, root in (("sidecar", sidecar_dir), ("worktree", worktree)):
        if not root:
            continue
        try:
            resolved.relative_to(Path(root).resolve())
            return name
        except (OSError, ValueError):
            continue
    return "outside"


def shorten_path(
    path: str | None,
    *,
    worktree: str | None = None,
    sidecar_dir: str | None = None,
    max_len: int = 54,
) -> str:
    if not path:
        return ""
    if not Path(path).is_absolute():
        return path
    try:
        resolved = Path(path).resolve()
    except OSError:
        return str(path)
    label = str(path)
    # The sidecar dir lives inside the worktree, so it has to win.
    for name, root in (("sidecar", sidecar_dir), ("worktree", worktree)):
        if not root:
            continue
        try:
            rel = resolved.relative_to(Path(root).resolve())
        except (OSError, ValueError):
            continue
        if rel == Path("."):
            # The path *is* the root: a relative label would read "…/.".
            label = Path(resolved).name
            break
        prefix = "…/" if name == "worktree" else "_meta/…/"
        label = prefix + rel.as_posix()
        break
    else:
        parts = resolved.parts
        if len(parts) > 3:
            label = "…/" + "/".join(parts[-3:])
        else:
            label = str(resolved)
    if len(label) > max_len:
        keep = max(8, max_len - 12)
        label = label[:keep] + "…" + label[-(max_len - keep - 1) :]
    return label


def shrink_in_text(value: str, *, worktree: str | None, sidecar_dir: str | None) -> str:
    """Replace known absolute roots inside a free-text summary."""
    text = value
    # Longest root first so the sidecar path does not turn into "…/_meta/…".
    for root, replacement in ((sidecar_dir, "_meta/…"), (worktree, "…")):
        if not root:
            continue
        text = text.replace(str(root), replacement)
    return text


def _role_of(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    role = str(payload.get("role") or event.get("agentId") or "")
    return "gate" if role == "verifier" else role


def _duration(started: str | None, finished: str | None) -> float | None:
    start = parse_timestamp(started)
    end = parse_timestamp(finished)
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    return delta if delta >= 0 else None


def _finish_status(payload: dict[str, Any]) -> str:
    status = str(payload.get("status") or "").lower()
    if status == "ok":
        return "ok"
    if status == "timeout":
        return "timeout"
    if status in {"crash", "error"}:
        return "failed"
    return "failed" if status else "ok"


def _finish_result(payload: dict[str, Any]) -> str:
    status = str(payload.get("status") or "").lower()
    exit_code = payload.get("exitCode")
    if status == "timeout":
        return "timeout"
    if status in {"crash", "error"}:
        return f"crash (exit {exit_code})" if exit_code is not None else "crash"
    if status:
        return status
    return "finished"


def build_flow(events: list[dict[str, Any]], *, worktree_root: Path | None = None) -> Flow:
    task_id = str(events[0].get("taskId") or "") if events else ""
    ticket_path: str | None = None
    repo: str | None = None
    worktree: str | None = None
    test_command: tuple[str, ...] = ()
    created_at: str | None = None
    finished_at: str | None = None
    latest_plan: tuple[str, int | None] | None = None
    latest_research: tuple[str, int | None] | None = None
    repair_reason: str | None = None
    repair_attempt = 0
    gate_state = "pending"
    review_state = "missing"
    human_state = "missing"
    review_request_id = ""
    sealed_hash = ""
    outcome_reason = ""
    cancelled = False
    strategy_id: str | None = None
    strategy_hint: str | None = None
    triage_outcome: str | None = None
    triage_reason_code: str | None = None
    outcome_strategy_id: str | None = None
    outcome_triage_outcome: str | None = None
    outcome_triage_reason_code: str | None = None
    classification: dict[str, Any] | None = None
    outcome_classification: dict[str, Any] | None = None

    runs: list[StageRun] = []
    open_runs: dict[str, StageRun] = {}
    last_runs: dict[str, StageRun] = {}
    attempts: dict[str, int] = {}
    orphans: list[dict[str, Any]] = []

    sidecar_dir = (
        str(Path(worktree_root) / "_meta" / task_id)
        if worktree_root is not None and task_id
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
        ticket = StageInput(kind="ticket", path=ticket_path)
        plan = (
            StageInput(kind="plan", path=latest_plan[0], chars=latest_plan[1])
            if latest_plan
            else None
        )
        research = (
            StageInput(kind="research", path=latest_research[0], chars=latest_research[1])
            if latest_research
            else None
        )
        evidence = (
            [StageInput(kind="evidence", path=worktree)]
            if worktree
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
        previous = open_runs.get(role)
        if previous is not None and previous.status == "running":
            finish(previous, "incomplete", event.get("timestamp"))
        attempts[role] = attempts.get(role, 0) + 1
        run = StageRun(
            role=role,
            attempt=attempts[role],
            source=source,
            started_at=started_at if started_at is not None else event.get("timestamp"),
            inputs=list(inputs if inputs is not None else inputs_for(role, repair=repair_reason)),
        )
        run.events.append(event)
        runs.append(run)
        open_runs[role] = run
        last_runs[role] = run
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
        if open_runs.get(run.role) is run:
            open_runs.pop(run.role, None)

    for index, event in enumerate(events):
        event_type = str(event.get("type") or "")
        payload = event.get("payload") or {}
        timestamp = event.get("timestamp")
        role = _role_of(event)

        if event_type == SUBJECTS["factory.task.created"]:
            created_at = timestamp
            ticket_path = str(payload.get("ticketPath") or "") or None
            repo = str(payload.get("repo") or "") or None
            worktree = str(payload.get("worktree") or "") or None
            raw_command = payload.get("testCommand")
            if isinstance(raw_command, list):
                test_command = tuple(str(part) for part in raw_command)
            strategy_id = str(payload.get("strategyId") or "") or None
            strategy_hint = str(payload.get("strategyHint") or "") or None
            triage_outcome = str(payload.get("triageOutcome") or "") or None
            triage_reason_code = str(payload.get("triageReasonCode") or "") or None

        elif event_type == SUBJECTS["factory.triage.rejected"]:
            # Deterministic reject chain (spec §6): created -> rejected ->
            # completed. The event becomes its own triage stage card so the
            # flow shows it; the run context picks up strategy/outcome.
            strategy_id = str(payload.get("strategyId") or "") or strategy_id
            triage_outcome = "reject"
            triage_reason_code = (
                str(payload.get("reasonCode") or "") or triage_reason_code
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
            runs.append(run)
            last_runs["triage"] = run

        elif event_type == SUBJECTS["factory.triage.assessed"]:
            # Catalog v3: the triage agent published its classification.
            # The assembled summary lands on the context; the event joins
            # the triage card an agent.started opened, or opens one when
            # the agent published no started event.
            assessed = classification_of(payload)
            if assessed:
                classification = assessed
            run_lookup = open_runs.get("triage") or last_runs.get("triage")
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
                runs.append(run)
                open_runs["triage"] = run
                last_runs["triage"] = run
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
                strategy_id = decided_strategy
            if decided_outcome:
                triage_outcome = decided_outcome
            if decided_reason_code:
                triage_reason_code = decided_reason_code
            decided_classification = classification_of(payload)
            if decided_classification:
                classification = decided_classification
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
                runs.append(run)
                last_runs["triage"] = run

        elif event_type == SUBJECTS["factory.agent.started"]:
            if role == "gate":
                run = new_run("gate", event, inputs=inputs_for("gate", repair=None))
            else:
                run = new_run(role, event, inputs=inputs_for(role, repair=repair_reason))
                if role == "builder":
                    repair_reason = None
            if payload.get("worktree") and not worktree:
                worktree = str(payload["worktree"])
            if run is None:  # pragma: no cover - defensive
                orphans.append(event)

        elif event_type == SUBJECTS["factory.verifier.started"]:
            worktree = str(payload.get("worktree") or "") or worktree
            new_run("gate", event, inputs=inputs_for("gate", repair=None))

        elif event_type in {SUBJECTS["factory.gate.passed"], SUBJECTS["factory.gate.rejected"]}:
            gate_state = "passed" if event_type == SUBJECTS["factory.gate.passed"] else "rejected"
            reason = str(payload.get("reason") or "")
            run_lookup = open_runs.get("gate") or last_runs.get("gate")
            if run_lookup is None:
                run = new_run("gate", event, source="orchestrator", started_at=None)
                run.started_at = None
            else:
                run = run_lookup
                run.events.append(event)
            replayed = payload.get("eventCount")
            finish(
                run,
                gate_state,
                timestamp,
                result=reason or gate_state,
                detail=reason,
                replayed=int(replayed) if isinstance(replayed, int) else None,
            )

        elif event_type in {
            SUBJECTS["factory.review.passed"],
            SUBJECTS["factory.review.rejected"],
            SUBJECTS["factory.review.needs_human"],
        }:
            if event_type == SUBJECTS["factory.review.passed"]:
                review_state = "passed"
            elif event_type == SUBJECTS["factory.review.rejected"]:
                review_state = "rejected"
            else:
                review_state = "needs_human"
                review_request_id = str(event.get("eventId") or "")
            reason = str(payload.get("reason") or "")
            run_lookup = open_runs.get("reviewer") or last_runs.get("reviewer")
            if run_lookup is None:
                run = new_run("reviewer", event, source="orchestrator", started_at=None)
                run.started_at = None
            else:
                run = run_lookup
                run.events.append(event)
            replayed = payload.get("eventCount")
            finish(
                run,
                review_state,
                timestamp,
                result=reason or review_state,
                detail=reason,
                replayed=int(replayed) if isinstance(replayed, int) else None,
            )

        elif event_type == SUBJECTS["factory.run.sealed"]:
            sealed_hash = str(payload.get("changesetHash") or "")

        elif event_type == SUBJECTS["factory.human.decision"]:
            decision = str(payload.get("decision") or "")
            decision = decision if decision in {"approved", "rejected"} else "rejected"
            bound = bool(review_request_id) and (
                str(payload.get("reviewEventId") or "") == review_request_id
            )
            changeset = str(payload.get("changesetHash") or "")
            if bound and sealed_hash and changeset and changeset != sealed_hash:
                bound = False
            human_state = decision if bound else "invalid"
            reason = str(payload.get("reason") or "")
            run = StageRun(
                role="human",
                attempt=1,
                source="human",
                status=human_state,
                started_at=timestamp,
                finished_at=timestamp,
                duration_s=0.0,
                inputs=[StageInput(kind="reason", reason=reason)],
                result=reason or human_state,
                result_detail=reason,
            )
            run.events.append(event)
            runs.append(run)
            last_runs["human"] = run

        elif event_type == SUBJECTS["factory.agent.finished"]:
            status = _finish_status(payload)
            run_lookup = open_runs.get(role) or last_runs.get(role)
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
            run_lookup = open_runs.get(role) or last_runs.get(role)
            if run_lookup is None:
                orphans.append(event)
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
            run_lookup = open_runs.get(role) or last_runs.get(role)
            if run_lookup is None:
                orphans.append(event)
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
            run_lookup = open_runs.get(role) or last_runs.get(role)
            if run_lookup is None:
                orphans.append(event)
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
                latest_plan = (path, chars)
            run_lookup = open_runs.get("planner") or last_runs.get("planner")
            if run_lookup is None:
                orphans.append(event)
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
                latest_research = (path, chars)
            run_lookup = open_runs.get("researcher") or last_runs.get("researcher")
            if run_lookup is None:
                orphans.append(event)
            else:
                run = run_lookup
                run.events.append(event)
                run.outputs.append(
                    StageInput(kind="research", path=path, chars=chars, event_index=index)
                )

        elif event_type == SUBJECTS["factory.repair.started"]:
            raw_attempt = payload.get("attempt")
            repair_attempt = int(raw_attempt) if isinstance(raw_attempt, int) else repair_attempt + 1
            reason = str(payload.get("reason") or "")
            repair_reason = reason or repair_reason
            run = StageRun(
                role="repair",
                attempt=repair_attempt,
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
            runs.append(run)
            last_runs["repair"] = run

        elif event_type == SUBJECTS["factory.task.completed"]:
            finished_at = timestamp
            gate_state = str(payload.get("gate") or gate_state)
            review_state = str(payload.get("review") or review_state)
            outcome_reason = str(payload.get("reason") or outcome_reason)
            outcome_strategy_id = str(payload.get("strategyId") or "") or None
            outcome_triage_outcome = str(payload.get("triageOutcome") or "") or None
            outcome_triage_reason_code = str(payload.get("reasonCode") or "") or None
            completed_classification = classification_of(payload)
            if completed_classification:
                outcome_classification = completed_classification
            elif payload.get("effortClass") or payload.get("architectureShape"):
                outcome_classification = {
                    key: payload[key]
                    for key in ("effortClass", "architectureShape")
                    if payload.get(key) is not None
                }
            for run in list(open_runs.values()):
                finish(run, "incomplete", timestamp)

        elif event_type == SUBJECTS["factory.task.cancelled"]:
            finished_at = timestamp
            cancelled = True
            outcome_reason = str(payload.get("reason") or "run cancelled")
            for run in list(open_runs.values()):
                finish(run, "cancelled", timestamp)

    merge_allowed = gate_state == "passed" and (
        review_state == "passed"
        or (review_state == "needs_human" and human_state == "approved")
    )
    # Terminal event wins for the outcome fields; the context keeps the
    # resolved strategy (a planner adoption after plan still counts).
    final_strategy_id = outcome_strategy_id or strategy_id or "implement"
    outcome = Outcome(
        gate=gate_state,
        review=review_state,
        reason=outcome_reason,
        merge_allowed=merge_allowed,
        completed=finished_at is not None,
        cancelled=cancelled,
        human=human_state,
        strategy_id=outcome_strategy_id,
        triage_outcome=outcome_triage_outcome or triage_outcome,
        triage_reason_code=outcome_triage_reason_code or triage_reason_code,
        classification=outcome_classification or classification,
    )
    context = RunContext(
        ticket_path=ticket_path,
        ticket_name=Path(ticket_path).name if ticket_path else None,
        repo=repo,
        worktree=worktree,
        sidecar_dir=sidecar_dir,
        test_command=test_command,
        strategy_id=final_strategy_id,
        strategy_hint=strategy_hint,
        triage_outcome=triage_outcome,
        triage_reason_code=triage_reason_code,
        classification=classification,
    )
    return Flow(
        context=context,
        runs=runs,
        outcome=outcome,
        orphans=orphans,
        event_count=len(events),
        created_at=created_at,
        finished_at=finished_at,
        duration_s=_duration(created_at, finished_at),
    )
