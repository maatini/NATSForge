"""Pure TaskSummary derivation from a task's FACTORY events."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from monitor.flow import parse_timestamp

_ROLE_ORDER = ("planner", "tester", "builder", "gate", "reviewer")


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


def _canon(role: str) -> str:
    if role == "verifier":
        return "gate"
    return role


def _pop_role(open_roles: list[str], role: str) -> None:
    for index in range(len(open_roles) - 1, -1, -1):
        if open_roles[index] == role:
            open_roles.pop(index)
            return


def summarize(task_id: str, events: list[dict[str, Any]]) -> TaskSummary:
    created_at: str | None = None
    ticket_path: str | None = None
    repo: str | None = None
    worktree: str | None = None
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

    for event in events:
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
        elif event_type == "factory.agent.started":
            role = _canon(str(payload.get("role") or agent_id))
            starts[role] = starts.get(role, 0) + 1
            open_roles.append(role)
            role_state[role] = "running"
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
        elif event_type == "factory.task.completed":
            completed = True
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

    names = (("researcher",) if has_researcher else ()) + _ROLE_ORDER
    if "human" in role_state:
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
    )
