"""Pure helpers over a task event list (extracted from pipeline.py)."""

from __future__ import annotations

import sys
from pathlib import Path

from events.schema import SUBJECTS
from orchestrator.sandbox import run_process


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
    """Return only a still-current gate approval."""
    for event in reversed(events):
        if event["type"] in ("factory.repair.started", "factory.gate.rejected"):
            return ""
        if event["type"] == SUBJECTS["factory.gate.passed"]:
            return str((event.get("payload") or {}).get("changesetHash") or "")
    return ""




def _command(target: str) -> list[str]:
    if target.endswith(".py"):
        return [sys.executable, str(Path(target))]
    return [sys.executable, "-m", target]


async def _run_process(
    cmd: list[str], timeout: int, env: dict[str, str], role: str
) -> tuple[int, str, bool]:
    return await run_process(cmd, timeout, env, role)  # type: ignore[arg-type]
