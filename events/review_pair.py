"""Closed embedded evidence for two conducted reviews; no new event or agent role."""

import hashlib
import json
import re
from typing import Any

PROTOCOL = "split-v1"
PERSPECTIVES = ("code", "acceptance")
CONTEXT_FIELDS = {
    "protocol",
    "taskId",
    "roundId",
    "gateEventId",
    "baseCommit",
    "changesetHash",
    "contractHash",
    "criteria",
}
PART_FIELDS = {
    "perspective",
    "binding",
    "verdict",
    "reason",
    "changesetHash",
    "results",
}


def proof_hash(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def part_binding(context: dict, perspective: str) -> str:
    return proof_hash(
        {"context": {k: context[k] for k in CONTEXT_FIELDS}, "perspective": perspective}
    )


def _hex(value: Any, length: int) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(f"[0-9a-f]{{{length}}}", value) is not None
    )


def _finding(part: dict) -> bool:
    finding = part.get("finding")
    return bool(
        part.get("perspective") == "acceptance" and part.get("verdict") == "rejected"
        and isinstance(finding, dict) and set(finding) == {"criterion", "path", "line", "text"}
        and type(finding["line"]) is int and 1 <= finding["line"] <= 100_000
        and all(isinstance(finding[key], str) and 0 < len(finding[key]) <= 240
                and finding[key].isprintable() and finding[key].strip()
                for key in ("criterion", "path", "text"))
    )


def valid_review_pair(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != CONTEXT_FIELDS | {"reviews"}:
        return False
    if (
        value["protocol"] != PROTOCOL
        or any(
            not isinstance(value[k], str) or not value[k].strip()
            for k in ("taskId", "roundId", "gateEventId")
        )
        or not _hex(value["baseCommit"], 40)
        or any(not _hex(value[k], 64) for k in ("changesetHash", "contractHash"))
        or not isinstance(value["criteria"], list)
        or not value["criteria"]
        or not isinstance(value["reviews"], list)
        or len(value["reviews"]) != 2
    ):
        return False
    ids = set()
    for criterion in value["criteria"]:
        if (
            not isinstance(criterion, dict)
            or set(criterion) != {"id", "required"}
            or not isinstance(criterion["id"], str)
            or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", criterion["id"])
            or criterion["id"] in ids
            or type(criterion["required"]) is not bool
        ):
            return False
        ids.add(criterion["id"])
    for perspective, part in zip(PERSPECTIVES, value["reviews"], strict=True):
        if (
            not isinstance(part, dict)
            or (set(part) != PART_FIELDS and not (
                set(part) == PART_FIELDS | {"finding"} and _finding(part)
            ))
            or part["perspective"] != perspective
            or part["binding"] != part_binding(value, perspective)
            or part["changesetHash"] != value["changesetHash"]
            or part["verdict"] not in ("passed", "rejected", "needs_human")
            or not isinstance(part["reason"], str)
            or not part["reason"].strip()
            or not isinstance(part["results"], dict)
            or any(
                not isinstance(k, str)
                or v not in ("VERIFIED", "FAILED", "NOT_VERIFIED")
                for k, v in part["results"].items()
            )
            or (perspective == "code" and part["results"])
        ):
            return False
    return True
