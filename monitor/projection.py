"""Shared, stream-ordered verdicts for the task summary and flow history."""

from dataclasses import dataclass
from typing import Any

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


def merge_allowed(gate: str, review: str, human: str) -> bool:
    return gate == "passed" and (
        review == "passed" or (review == "needs_human" and human == "approved")
    )


@dataclass
class Verdicts:
    gate: str = "pending"
    review: str = "missing"
    human: str = "missing"
    review_request_id: str = ""
    sealed_hash: str = ""

    def consume(self, event: dict[str, Any]) -> None:
        kind = event.get("type", "")
        payload = event.get("payload") or {}
        if kind in GATE_EVENTS:
            self.gate = GATE_EVENTS[kind]
        elif kind == "factory.agent.started" and role_of(event) == "reviewer":
            self.review = "pending"
        elif kind in REVIEW_EVENTS:
            self.review = REVIEW_EVENTS[kind]
            self.human = "missing"
            self.review_request_id = ""
            if self.review == "needs_human":
                self.review_request_id = str(event.get("eventId") or "")
        elif kind == "factory.run.sealed":
            self.sealed_hash = str(payload.get("changesetHash") or "")
        elif kind == "factory.human.decision":
            self.human = self._decision(payload)
        elif kind == "factory.task.completed":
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
            not self.review_request_id
            or payload.get("reviewEventId") != self.review_request_id
        ):
            return "invalid"
        changeset = str(payload.get("changesetHash") or "")
        if self.sealed_hash and changeset and changeset != self.sealed_hash:
            return "invalid"
        return "approved" if payload.get("decision") == "approved" else "rejected"
