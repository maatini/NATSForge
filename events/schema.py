"""Canonical factory events.

NATS JetStream is the only independent evidence source. Every notable
action is a JSON object on a `factory.*` subject. The `type` field of
an event is identical to the NATS subject it is published on, so a
consumer can replay the stream without a second mapping table.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

STREAM_NAME = "FACTORY"
STREAM_SUBJECTS = ["factory.>"]
STREAM_MAX_MSGS = 10_000
STREAM_MAX_AGE_SECONDS = 7 * 24 * 60 * 60  # 7 days; nats.py max_age is seconds

AGENT_ORCHESTRATOR = "orchestrator"
AGENT_BUILDER = "builder"
AGENT_VERIFIER = "verifier"
AGENT_PLANNER = "planner"
AGENT_TESTER = "tester"
AGENT_RESEARCHER = "researcher"
AGENT_REVIEWER = "reviewer"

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
}

REQUIRED_FIELDS = ("taskId", "agentId", "timestamp", "type", "payload")

_SUMMARY_LIMIT = 200


def new_task_id() -> str:
    return str(uuid.uuid4())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_event(
    task_id: str,
    agent_id: str,
    type_: str,
    payload: dict[str, Any] | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    event = {
        "taskId": task_id,
        "agentId": agent_id,
        "timestamp": timestamp or utc_now_iso(),
        "type": type_,
        "payload": payload or {},
    }
    validate_event(event)
    return event


def validate_event(event: dict[str, Any]) -> None:
    missing = [field for field in REQUIRED_FIELDS if field not in event]
    if missing:
        raise ValueError(f"event missing required fields: {', '.join(missing)}")
    if not isinstance(event["payload"], dict):
        raise ValueError("event payload must be an object")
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
