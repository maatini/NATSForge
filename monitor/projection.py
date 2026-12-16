"""Shared, stream-ordered verdicts for the task summary and flow history."""

from dataclasses import dataclass
from typing import Any

from monitor.strategies import strategy_output_terminal
from orchestrator.evidence import verified_seal
from orchestrator.outcome import Outcome, decide_outcome
from orchestrator.strategies import CATALOG

GATE_EVENTS = {"factory.gate.passed": "passed", "factory.gate.rejected": "rejected"}
REVIEW_EVENTS = {
    "factory.review.passed": "passed",
    "factory.review.rejected": "rejected",
    "factory.review.needs_human": "needs_human",
    "factory.review.unavailable": "unavailable",
}


def role_of(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    role = str(payload.get("role") or event.get("agentId") or "")
    return "gate" if role == "verifier" else role


def logical_events(events: list[dict]) -> list[dict]:
    """Keep stream positions physical in the cache, collapse duplicate deliveries in views."""
    seen: dict[str, dict] = {}
    rows = []
    for event in events:
        key = event.get("eventId")
        if event.get("type") == "factory.task.completed" and isinstance(key, str) and key:
            if key in seen and seen[key] == event:
                continue
            seen[key] = event
        rows.append(event)
    return rows


@dataclass
class Verdicts:
    gate: str = "pending"
    review: str = "missing"
    human: str = "missing"
    review_id: str = ""
    sealed_hash: str = ""
    reason: str = ""
    artifacts: tuple[dict, ...] = ()
    apply_error: str | None = None
    retryable: bool = False

    def consume(self, event: dict[str, Any]) -> None:
        kind = event.get("type", "")
        payload = event.get("payload") or {}
        if kind == "factory.repair.started" and not payload.get("manual"):
            if self.gate == "passed":
                self.gate = "pending"
            self.review = self.human = "missing"
            self.sealed_hash = self.review_id = ""
        elif kind in GATE_EVENTS:
            self.gate = GATE_EVENTS[kind]
        elif kind == "factory.agent.started" and role_of(event) == "reviewer":
            self.review = "pending"
        elif kind in REVIEW_EVENTS:
            self.review = REVIEW_EVENTS[kind]
            self.human = "missing"
            self.review_id = str(event.get("eventId") or "")
        elif kind == "factory.run.sealed":
            self.sealed_hash = str(payload.get("changesetHash") or "")
        elif kind == "factory.human.decision":
            self.human = self._decision(payload)
        elif kind == "factory.task.cancelled":
            self.reason = str(payload.get("reason") or "run cancelled")
        elif kind == "factory.task.completed":
            self.apply_error = str(payload["applyError"]) if payload.get("applyError") else None
            self.retryable = payload.get("retryable") is True
            self.reason = self.apply_error or str(payload.get("reason") or "")
            raw = payload.get("outputArtifacts")
            self.artifacts = tuple(raw) if isinstance(raw, list) else ()
            # Older histories may report the gate only at completion. Never
            # promote a rejection or substitute completion for a review event.
            if (
                self.gate == "pending"
                and self.review == "passed"
                and payload.get("gate") == payload.get("review") == "passed"
            ):
                self.gate = "passed"
            if payload.get("gate") == "rejected":
                self.gate = "rejected"
            if payload.get("review") in ("rejected", "unavailable"):
                self.review = str(payload["review"])

    def _decision(self, payload: dict[str, Any]) -> str:
        if (
            self.review != "needs_human"
            or not self.review_id
            or payload.get("reviewEventId") != self.review_id
            or not self.sealed_hash
            or payload.get("changesetHash") != self.sealed_hash
        ):
            return "invalid"
        return "approved" if payload.get("decision") == "approved" else "rejected"

    def outcome(
        self, events: list[dict], *, strategy_id: str, triage_outcome: str,
        completed: bool, cancelled: bool, role_state: dict[str, str],
    ) -> Outcome:
        ids = [e["eventId"] for e in events if e.get("type") == "factory.task.completed"
               and isinstance(e.get("eventId"), str) and e["eventId"]]
        if len(set(ids)) != len(ids):
            self.reason = "Conflicting completion evidence"
            return Outcome()
        if strategy_id not in CATALOG or self.retryable:
            return Outcome()
        seal = verified_seal(events) if self.sealed_hash else None
        # A failed gate attempt may be repaired on a merge workflow. Output
        # workflows have no gate stage, so an explicit rejection is terminal.
        output_failed = strategy_output_terminal(strategy_id) and any(
            state in {"failed", "running"} for state in role_state.values()
        )
        return decide_outcome(
            strategy_id=strategy_id, completed=completed, gate=self.gate, review=self.review,
            sealed=seal is not None, triage_outcome=triage_outcome, artifacts=self.artifacts,
            reason=self.reason, aborted=cancelled or output_failed or self.human in {"rejected", "invalid"},
            human_approved=self.human == "approved", apply_error=self.apply_error,
        )
