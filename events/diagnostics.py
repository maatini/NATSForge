"""Closed, optional gate diagnostics. Never authorisation to retry."""

import re
from typing import Any


def valid_detail(code: str, data: Any) -> bool:
    if (
        not isinstance(data, dict)
        or set(data) != {"scope", "ids"}
        or not isinstance(data["scope"], str)
        or not re.fullmatch("[a-f0-9]{64}", data["scope"])
    ):
        return False
    ids = data["ids"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 64:
        return False
    for name in ids:
        if not isinstance(name, str) or len(name) > 160:
            return False
        if code == "tests":
            if not re.fullmatch(
                r"(?:[\w-]+/)*[\w-]+\.py(?:::\w+)+(?:\[#[a-f0-9]{16}\])?",
                name,
                re.ASCII,
            ):
                return False
        elif code != "criterion" or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            return False
    return ids == sorted(set(ids))


def validate_diagnostics(event: dict) -> None:
    payload = event["payload"]
    if "failureDetail" in payload and not valid_detail(
        payload.get("failureCode", ""), payload["failureDetail"]
    ):
        raise ValueError("invalid failure detail")
    if "handoff" in payload and (
        event["type"] != "factory.task.completed"
        or event["agentId"] != "orchestrator"
        or not isinstance(payload["handoff"], str)
        or not 1 <= len(payload["handoff"]) <= 8192
        or not all(c.isprintable() or c == "\n" for c in payload["handoff"])
    ):
        raise ValueError("invalid completion handoff")
