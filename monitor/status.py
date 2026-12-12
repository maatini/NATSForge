"""Pure TaskSummary derivation from a task's FACTORY events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from monitor.activity import Activity, activity_view, derive_activity
from monitor.flow import format_duration, format_relative, parse_timestamp
from monitor.strategies import (
    strategy_includes_researcher,
    strategy_output_terminal,
    strategy_roles,
)

_ROLE_ORDER = ("planner", "tester", "builder", "gate", "reviewer")


# No event for this long while a stage owns the run: the agent is probably
# still thinking between tool calls, or it is stuck. Either way the UI must
# say so instead of looking frozen.
STALE_AFTER_S = 120.0


@dataclass(frozen=True)
class RoleState:
    name: str
    state: str


@dataclass(frozen=True)
class TaskSummary:
    task_id: str
    created_at: str | None
    ticket_path: str | None
    repo: str | None
    worktree: str | None
    stage: str
    gate: str
    review: str
    repairs: int
    event_count: int
    completed: bool
    roles: tuple[RoleState, ...]
    ticket_name: str | None = None
    attempt: int = 0
    duration_s: float | None = None
    cancelled: bool = False
    paused: bool = False
    human: str = "missing"
    last_event_at: str | None = None
    stage_started_at: str | None = None
    # Strategy triage projection (spec §6/§9): legacy events without a
    # strategyId project as "implement" with empty triage fields.
    strategy_id: str = "implement"
    triage_outcome: str = ""
    triage_reason_code: str = ""
    activity: Activity | None = None

    @property
    def progress(self) -> dict[str, Any]:
        """Progress-bar view against the wall clock (see progress_view)."""
        return progress_view(self)

    @property
    def merge_allowed(self) -> bool:
        if self.gate != "passed":
            return False
        if self.review == "passed":
            return True
        return self.review == "needs_human" and self.human == "approved"

    @property
    def awaiting_human(self) -> bool:
        return self.review == "needs_human" and self.human == "missing"

    @property
    def triage_rejected(self) -> bool:
        return self.triage_outcome == "reject"

    @property
    def output_terminal(self) -> bool:
        """Output terminal reached (no merge promise): completed run whose
        strategy ends in ``output`` and which was never triaged away."""
        return (
            strategy_output_terminal(self.strategy_id)
            and self.completed
            and not self.triage_outcome
        )


def _canon(role: str) -> str:
    if role == "verifier":
        return "gate"
    return role


def _pop_role(open_roles: list[str], role: str) -> None:
    for index in range(len(open_roles) - 1, -1, -1):
        if open_roles[index] == role:
            open_roles.pop(index)
            return


def summarize(task_id: str, events: list[dict[str, Any]]) -> TaskSummary:  # noqa: C901 -- baseline; ratchet plan Phase 0
    created_at: str | None = None
    ticket_path: str | None = None
    repo: str | None = None
    worktree: str | None = None
    strategy_id = "implement"
    triage_outcome = ""
    triage_reason_code = ""
    gate = "pending"
    review = "missing"
    repairs = 0
    completed = False
    cancelled = False
    paused = False
    human = "missing"
    review_request_id = ""
    sealed_hash = ""
    has_researcher = False
    open_roles: list[str] = []
    role_state: dict[str, str] = {name: "pending" for name in _ROLE_ORDER}
    starts: dict[str, int] = {}
    last_event_at: str | None = None
    stage_started_at: str | None = None

    for event in events:
        if event.get("timestamp"):
            last_event_at = str(event["timestamp"])
        payload = event.get("payload") or {}
        agent_id = str(event.get("agentId") or "")
        event_type = event.get("type")
        if agent_id == "researcher" or payload.get("role") == "researcher":
            has_researcher = True
            role_state.setdefault("researcher", "pending")

        if event_type == "factory.task.created":
            created_at = event.get("timestamp")
            ticket_path = payload.get("ticketPath")
            repo = payload.get("repo")
            worktree = payload.get("worktree")
            strategy_id = str(payload.get("strategyId") or "") or strategy_id
            triage_outcome = str(payload.get("triageOutcome") or "") or triage_outcome
            triage_reason_code = (
                str(payload.get("triageReasonCode") or "") or triage_reason_code
            )
        elif event_type == "factory.triage.rejected":
            strategy_id = str(payload.get("strategyId") or "") or strategy_id
            triage_outcome = "reject"
            triage_reason_code = (
                str(payload.get("reasonCode") or "") or triage_reason_code
            )
        elif event_type == "factory.triage.decided":
            decided_strategy = str(payload.get("strategyId") or "")
            if decided_strategy:
                strategy_id = decided_strategy
            decided_outcome = str(payload.get("outcome") or "")
            if decided_outcome:
                triage_outcome = decided_outcome
            decided_reason_code = str(payload.get("reasonCode") or "")
            if decided_reason_code:
                triage_reason_code = decided_reason_code
        elif event_type == "factory.agent.started":
            role = _canon(str(payload.get("role") or agent_id))
            starts[role] = starts.get(role, 0) + 1
            open_roles.append(role)
            role_state[role] = "running"
            stage_started_at = last_event_at
            if role == "reviewer" and review == "missing":
                review = "pending"
        elif event_type == "factory.agent.finished":
            role = _canon(str(payload.get("role") or agent_id))
            _pop_role(open_roles, role)
            role_state[role] = "ok" if payload.get("status") == "ok" else "failed"
        elif event_type == "factory.verifier.started":
            starts["gate"] = starts.get("gate", 0) + 1
            open_roles.append("gate")
            role_state["gate"] = "running"
            stage_started_at = last_event_at
        elif event_type == "factory.gate.passed":
            gate = "passed"
            role_state["gate"] = "ok"
            _pop_role(open_roles, "gate")
        elif event_type == "factory.gate.rejected":
            gate = "rejected"
            role_state["gate"] = "failed"
            _pop_role(open_roles, "gate")
        elif event_type == "factory.review.passed":
            review = "passed"
            role_state["reviewer"] = "ok"
            _pop_role(open_roles, "reviewer")
        elif event_type == "factory.review.rejected":
            review = "rejected"
            role_state["reviewer"] = "failed"
            _pop_role(open_roles, "reviewer")
        elif event_type == "factory.review.needs_human":
            review = "needs_human"
            review_request_id = str(event.get("eventId") or "")
            role_state["reviewer"] = "waiting"
            role_state.setdefault("human", "pending")
            stage_started_at = last_event_at
            _pop_role(open_roles, "reviewer")
            if human == "missing":
                open_roles.append("human")
        elif event_type == "factory.run.sealed":
            sealed_hash = str(payload.get("changesetHash") or "")
        elif event_type == "factory.human.decision":
            decision = str(payload.get("decision") or "")
            decision = decision if decision in {"approved", "rejected"} else "rejected"
            bound = bool(review_request_id) and (
                str(payload.get("reviewEventId") or "") == review_request_id
            )
            changeset = str(payload.get("changesetHash") or "")
            if bound and sealed_hash and changeset and changeset != sealed_hash:
                bound = False
            human = decision if bound else "invalid"
            role_state["human"] = "ok" if human == "approved" else "failed"
            _pop_role(open_roles, "human")
        elif event_type == "factory.repair.started":
            if payload.get("manual"):
                # A manual repair seeds the first builder attempt of a *new*
                # run; it is not an in-run repair attempt.
                continue
            repairs += 1
            if "builder" not in open_roles:
                open_roles.append("builder")
            role_state["builder"] = "running"
            stage_started_at = last_event_at
        elif event_type == "factory.task.completed":
            completed = True
            strategy_id = str(payload.get("strategyId") or "") or strategy_id
            triage_outcome = str(payload.get("triageOutcome") or "") or triage_outcome
            triage_reason_code = (
                str(payload.get("reasonCode") or "") or triage_reason_code
            )
        elif event_type == "factory.task.cancelled":
            # A cancelled run has ended, even without a task.completed event.
            completed = True
            cancelled = True
        elif event_type == "factory.task.paused":
            paused = True
        elif event_type == "factory.task.resumed":
            paused = False

    if cancelled:
        stage = "cancelled"
    elif review == "needs_human" and human == "missing":
        stage = "human"
    elif completed:
        stage = "done"
    elif open_roles:
        stage = open_roles[-1]
    else:
        stage = "queued"

    # Strategy-derived role list (spec §9): research-only shows only
    # Researcher + Planner, docs/refactor drop the Tester, test-only ends
    # after the Tester, reject shows no role steps (the stepper renders a
    # single Triage step instead). Legacy runs keep the
    # researcher-only-when-present behaviour.
    catalog_roles = strategy_roles(strategy_id)
    if catalog_roles is not None and strategy_id != "implement":
        names = catalog_roles
        if "researcher" not in names and has_researcher and strategy_includes_researcher(strategy_id):
            names = ("researcher",) + names
    else:
        names = (("researcher",) if has_researcher else ()) + _ROLE_ORDER
    if triage_outcome == "reject" or strategy_id == "reject":
        names = ()
    if "human" in role_state and names:
        names = names + ("human",)
    roles = tuple(RoleState(name=name, state=role_state.get(name, "pending")) for name in names)
    if stage in {"researcher", *_ROLE_ORDER}:
        # The builder attempt follows the repair counter; gate attempts follow starts.
        attempt = repairs + 1 if stage == "builder" else max(1, starts.get(stage, 1))
    else:
        attempt = 0
    start = parse_timestamp(created_at)
    end = parse_timestamp(events[-1].get("timestamp")) if events else None
    duration = None
    if start is not None and end is not None:
        delta = (end - start).total_seconds()
        duration = delta if delta >= 0 else None
    return TaskSummary(
        task_id=task_id,
        created_at=created_at,
        ticket_path=ticket_path,
        repo=repo,
        worktree=worktree,
        stage=stage,
        gate=gate,
        review=review,
        repairs=repairs,
        event_count=len(events),
        completed=completed,
        roles=roles,
        ticket_name=Path(ticket_path).name if ticket_path else None,
        attempt=attempt,
        duration_s=duration,
        cancelled=cancelled,
        paused=paused,
        human=human,
        last_event_at=last_event_at,
        stage_started_at=stage_started_at,
        strategy_id=strategy_id,
        triage_outcome=triage_outcome,
        triage_reason_code=triage_reason_code,
        activity=derive_activity(events, stage=stage, worktree=worktree),
    )


_STAGE_LABEL = {
    "triage": "Triage",
    "researcher": "Researcher",
    "planner": "Planner",
    "tester": "Tester",
    "builder": "Builder",
    "gate": "Gate",
    "reviewer": "Reviewer",
    "human": "Human decision",
}


def progress_view(
    summary: TaskSummary, *, now: datetime | None = None
) -> dict[str, Any]:
    """Progress-bar derivation for one task (pure; ``now`` is injectable).

    ``percent`` counts roles that reached a terminal state (ok/failed) of
    all roles; a settled run (completed and not waiting for a human) reads
    100. ``active`` keeps the (striped) bar moving while the run can still
    publish events. ``stale`` flags a running stage that has published
    nothing for ``STALE_AFTER_S`` — agent thinking is normal between tool
    calls, silence past the threshold is worth naming. Paused and
    awaiting-human runs are legitimately idle and never stale.
    ``activity`` carries the current/last action of the open stage
    (see ``monitor.activity``); it is suppressed for settled and
    awaiting-human runs so a terminal verdict is never overridden.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    total = len(summary.roles)
    finished = sum(1 for role in summary.roles if role.state in {"ok", "failed"})
    awaiting = summary.awaiting_human
    settled = summary.completed and not awaiting
    if settled:
        percent = 100
    elif total:
        percent = round(100 * finished / total)
    else:
        percent = 0
    active = not settled
    if settled:
        # The bar reads 100%; the step count must not contradict it.
        finished = total

    if summary.cancelled:
        current_label = "Cancelled"
        tone = "fail"
    elif awaiting:
        current_label = "Human decision"
        tone = "run"
    elif summary.output_terminal:
        # Output-terminal success (research-only, test-only): output
        # published, no merge.
        current_label = "Done"
        tone = "ok"
    elif settled:
        current_label = "Done" if summary.merge_allowed else "Finished"
        tone = "ok" if summary.merge_allowed else "fail"
    elif summary.paused:
        current_label = "Paused"
        tone = "run"
    elif summary.stage in _STAGE_LABEL:
        current_label = _STAGE_LABEL[summary.stage]
        tone = "run"
    else:
        current_label = "Queued"
        tone = "run"

    elapsed_s: float | None = None
    if active and summary.stage not in {"queued", "done", "cancelled"}:
        started = parse_timestamp(summary.stage_started_at)
        if started is not None:
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            delta = (current - started).total_seconds()
            elapsed_s = delta if delta >= 0 else None

    idle_s: float | None = None
    if active:
        last = parse_timestamp(summary.last_event_at)
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            delta = (current - last).total_seconds()
            idle_s = delta if delta >= 0 else None

    stale = bool(
        active
        and not awaiting
        and not summary.paused
        and idle_s is not None
        and idle_s >= STALE_AFTER_S
    )
    return {
        "percent": percent,
        "finished_steps": finished,
        "total_steps": total,
        "active": active,
        "current_label": current_label,
        "stage": summary.stage,
        "tone": tone,
        "elapsed_s": elapsed_s,
        "elapsed": format_duration(elapsed_s),
        "idle_s": idle_s,
        "idle_label": format_relative(summary.last_event_at, now=current)
        if summary.last_event_at
        else "",
        "idle_duration": format_duration(idle_s),
        "stale": stale,
        "last_event_at": summary.last_event_at or "",
        "activity": activity_view(summary.activity)
        if not settled and not awaiting
        else None,
    }
