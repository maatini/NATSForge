"""Human decisions on a ``needs_human`` review.

The reviewer can only ask for a decision. A human records the answer as
``factory.human.decision``; the event names the review it answers and the
sealed changeset it belongs to. Apply stays receipt-bound: a
``needs_human`` receipt is accepted only together with an approved event
that matches both ids.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from events.schema import SUBJECTS

DECISIONS = ("approved", "rejected")
MAX_REASON_CHARS = 2_000


@dataclass(frozen=True)
class HumanRequest:
    event_id: str
    reason: str
    timestamp: str | None = None


@dataclass(frozen=True)
class HumanDecision:
    decision: str
    reason: str
    event_id: str
    review_event_id: str
    changeset_hash: str
    timestamp: str | None = None


def latest_request(events: list[dict[str, Any]]) -> HumanRequest | None:
    for event in reversed(events):
        if event.get("type") != SUBJECTS["factory.review.needs_human"]:
            continue
        payload = event.get("payload") or {}
        return HumanRequest(
            event_id=str(event.get("eventId") or ""),
            reason=str(payload.get("reason") or ""),
            timestamp=event.get("timestamp"),
        )
    return None


def latest_decision(events: list[dict[str, Any]]) -> HumanDecision | None:
    for event in reversed(events):
        if event.get("type") != SUBJECTS["factory.human.decision"]:
            continue
        payload = event.get("payload") or {}
        decision = str(payload.get("decision") or "")
        return HumanDecision(
            decision=decision if decision in DECISIONS else "rejected",
            reason=str(payload.get("reason") or ""),
            event_id=str(event.get("eventId") or ""),
            review_event_id=str(payload.get("reviewEventId") or ""),
            changeset_hash=str(payload.get("changesetHash") or ""),
            timestamp=event.get("timestamp"),
        )
    return None


def decision_for(
    request: HumanRequest | None, decision: HumanDecision | None
) -> HumanDecision | None:
    """Return the decision only when it answers this exact review request."""
    if request is None or decision is None or not request.event_id:
        return None
    if decision.review_event_id != request.event_id:
        return None
    return decision


def validate_reason(raw: str) -> str:
    reason = str(raw or "").strip()
    if not reason:
        raise ValueError("A reason is required for a human decision.")
    if len(reason) > MAX_REASON_CHARS:
        raise ValueError(f"The reason must be at most {MAX_REASON_CHARS} characters.")
    return reason
