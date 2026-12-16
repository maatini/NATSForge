"""Canonical factory events.

NATS JetStream is the only independent evidence source. Every notable
action is a JSON object on a `factory.*` subject. The `type` field of
an event stays authoritative; the subject is derived from it via
`event_subject()` and usually carries the task id for per-task replay.
Legacy events remain readable on the unscoped `factory.*` subjects.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from events.diagnostics import validate_diagnostics
from events.review_pair import valid_review_pair

STREAM_NAME = "FACTORY"
STREAM_SUBJECTS = ["factory.>"]
STREAM_MAX_MSGS = 500_000
STREAM_MAX_BYTES = 2 * 1024**3
STREAM_MAX_AGE_SECONDS = 30 * 24 * 60 * 60  # 30 days; nats.py max_age is seconds
STREAM_DUPLICATE_WINDOW_SECONDS = 120
SCHEMA_VERSION = 2

AGENT_ORCHESTRATOR = "orchestrator"
AGENT_MONITOR = "monitor"
AGENT_BUILDER = "builder"
AGENT_VERIFIER = "verifier"
AGENT_PLANNER = "planner"
AGENT_TESTER = "tester"
AGENT_RESEARCHER = "researcher"
AGENT_REVIEWER = "reviewer"
AGENT_TRIAGE = "triage"
AGENT_HUMAN = "human"

# Keys equal values so callers can write SUBJECTS["factory.task.created"].
SUBJECTS = {
    "factory.task.created": "factory.task.created",
    "factory.agent.started": "factory.agent.started",
    "factory.agent.finished": "factory.agent.finished",
    "factory.tool.call": "factory.tool.call",
    "factory.file.changed": "factory.file.changed",
    "factory.verifier.started": "factory.verifier.started",
    "factory.gate.passed": "factory.gate.passed",
    "factory.gate.rejected": "factory.gate.rejected",
    "factory.task.completed": "factory.task.completed",
    "factory.research.published": "factory.research.published",
    "factory.plan.published": "factory.plan.published",
    "factory.repair.started": "factory.repair.started",
    "factory.review.passed": "factory.review.passed",
    "factory.review.rejected": "factory.review.rejected",
    "factory.review.unavailable": "factory.review.unavailable",
    "factory.review.needs_human": "factory.review.needs_human",
    "factory.human.decision": "factory.human.decision",
    "factory.changeset": "factory.changeset",
    "factory.run.sealed": "factory.run.sealed",
    "factory.command.requested": "factory.command.requested",
    "factory.command.rejected": "factory.command.rejected",
    "factory.output.published": "factory.output.published",
    "factory.triage.decided": "factory.triage.decided",
    "factory.triage.rejected": "factory.triage.rejected",
    "factory.triage.assessed": "factory.triage.assessed",
    "factory.task.cancelled": "factory.task.cancelled",
    "factory.task.paused": "factory.task.paused",
    "factory.task.resumed": "factory.task.resumed",
}

REQUIRED_FIELDS = ("taskId", "agentId", "timestamp", "type", "payload")

# Task ids become part of NATS subjects, so keep them to a safe token set.
_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_FACTORY_PREFIX = "factory."
_GLOBAL_EVENT_TYPES = frozenset({"factory.command.requested"})

_SUMMARY_LIMIT = 200


def new_task_id() -> str:
    return str(uuid.uuid4())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def plan_publication(path: str, text: str) -> dict[str, Any]:
    """Bind the exact UTF-8 bytes written by a planner to this publication."""
    return {"path": path, "chars": len(text), "planHash": hashlib.sha256(text.encode()).hexdigest()}


def make_event(
    task_id: str,
    agent_id: str,
    type_: str,
    payload: dict[str, Any] | None = None,
    timestamp: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    event = {
        "taskId": task_id,
        "agentId": agent_id,
        "timestamp": timestamp or utc_now_iso(),
        "type": type_,
        "payload": payload or {},
        "eventId": event_id or str(uuid.uuid4()),
        "schemaVersion": SCHEMA_VERSION,
    }
    validate_event(event)
    return event


def event_subject(task_id: str, type_: str) -> str:
    """Return the NATS subject for an event.

    Most events are scoped to their task (``factory.<taskId>.<type>``)
    so consumers can replay one task without scanning the whole stream.
    The ``type`` field in the payload stays authoritative and is never
    rewritten. Global commands keep their historical subject, and an
    invalid or missing task id falls back to the global subject.
    """
    if not isinstance(type_, str) or type_ in _GLOBAL_EVENT_TYPES:
        return type_
    if (
        isinstance(task_id, str)
        and _TASK_ID_RE.fullmatch(task_id)
        and type_.startswith(_FACTORY_PREFIX)
    ):
        return f"factory.{task_id}.{type_[len(_FACTORY_PREFIX):]}"
    return type_


def validate_event(event: dict[str, Any]) -> None:
    missing = [field for field in REQUIRED_FIELDS if field not in event]
    if missing:
        raise ValueError(f"event missing required fields: {', '.join(missing)}")
    if not isinstance(event["payload"], dict):
        raise ValueError("event payload must be an object")
    validate_diagnostics(event)
    if "acceptance" in event["payload"] and (
        event["type"] not in ("factory.gate.passed", "factory.review.passed", "factory.review.rejected", "factory.review.needs_human")
        or not event["payload"].get("changesetHash") or not valid_acceptance(event["payload"]["acceptance"])
    ):
        raise ValueError("invalid acceptance evidence")
    if "planHash" in event["payload"] and (
        event["type"] != "factory.plan.published" or event["agentId"] != AGENT_PLANNER
        or not isinstance(event["payload"]["planHash"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", event["payload"]["planHash"])
    ):
        raise ValueError("invalid plan hash")
    if "failureCode" in event["payload"] and (
        event["type"] != "factory.gate.rejected" or event["agentId"] != AGENT_VERIFIER
        or event["payload"]["failureCode"] not in ("tests", "docs-scope", "criterion")
    ):
        raise ValueError("invalid verifier failure code")
    if "reviewPair" in event["payload"]:
        pair = event["payload"]["reviewPair"]
        if (
            event["type"] not in ("factory.review.passed", "factory.review.rejected", "factory.review.needs_human")
            or not valid_review_pair(pair)
            or pair["taskId"] != event["taskId"]
            or pair["changesetHash"] != event["payload"].get("changesetHash")
        ):
            raise ValueError("invalid review pair evidence")
    if event["type"] not in SUBJECTS:
        raise ValueError(f"unknown event type: {event['type']}")


def parse_event(raw: bytes | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, dict):
        event = raw
    else:
        event = json.loads(raw)
    validate_event(event)
    return event


def event_json(event: dict[str, Any]) -> bytes:
    validate_event(event)
    return json.dumps(event, separators=(",", ":")).encode("utf-8")


def summarize_tool_input(tool_name: str, tool_input: dict[str, Any] | None) -> str:
    """Short, evidence-safe summary. Never dump full file contents onto NATS."""
    data = tool_input or {}
    path = data.get("file_path") or data.get("path") or data.get("notebook_path")
    command = data.get("command")
    parts = [tool_name]
    if path:
        parts.append(str(path))
    if "content" in data:
        parts.append(f"content_chars={len(str(data['content']))}")
    if command:
        cmd = str(command).replace("\n", " ")
        parts.append(cmd[:80] + ("…" if len(cmd) > 80 else ""))
    extra_keys = [k for k in data if k not in {"file_path", "path", "notebook_path", "content", "command"}]
    if extra_keys and not path and not command:
        parts.append(",".join(extra_keys[:6]))
    summary = " ".join(parts)
    if len(summary) > _SUMMARY_LIMIT:
        return summary[: _SUMMARY_LIMIT - 1] + "…"
    return summary


def valid_acceptance(value: Any) -> bool:
    """Closed optional v1 evidence on existing gate/review events."""
    return bool(
        isinstance(value, dict)
        and set(value) == {"contractHash", "results"}
        and isinstance(value["contractHash"], str)
        and re.fullmatch("[0-9a-f]{64}", value["contractHash"])
        and isinstance(value["results"], dict)
        and all(
            isinstance(k, str)
            and re.fullmatch("[a-zA-Z0-9_-]{1,64}", k)
            and v in ("VERIFIED", "NOT_VERIFIED", "FAILED")
            for k, v in value["results"].items()
        )
    )
