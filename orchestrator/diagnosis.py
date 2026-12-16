"""Bounded, typed comparisons and untrusted data for an already eligible repair."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Sequence

from events.diagnostics import valid_detail
from orchestrator.changeset import FileEntry
from orchestrator.pipeline_state import StateError
from orchestrator.target_contract import write_allowed
from orchestrator.test_contract import failure_key


@dataclass(frozen=True)
class Finding:
    code: str
    event_id: str
    detail: dict | None = None

    def record(
        self,
        digest: str,
        entries: Sequence[FileEntry],
        roots: Sequence[str],
        reason: str,
    ) -> dict:
        paths = sorted(
            e.path
            for e in entries
            if not write_allowed(e.path, roots) and safe_path(e.path)
        )
        fallback = None
        if self.detail is None:
            # Keep v1's fallback identity without persisting or forwarding raw output.
            stable = re.sub(r"/tmp/[^/\s]+/", "/tmp/<run>/", reason)
            fallback = failure_key(digest, stable)
        return dict(
            code=self.code,
            event=self.event_id,
            detail=self.detail,
            fallback=fallback,
            digest=digest,
            paths=paths[:4],
        )


def safe_path(name: str) -> bool:
    return bool(
        len(name) <= 120
        and re.fullmatch(r"(?:[\w-]+/)*[\w-]+(?:\.[\w-]+)+", name, re.ASCII)
    )


def safe_ref(event: dict) -> str:
    value = event.get("eventId")
    return (
        value
        if isinstance(value, str) and re.fullmatch("[a-zA-Z0-9_-]{1,64}", value)
        else "unknown"
    )


def validate_history(history: list, attempts: int) -> None:
    if not isinstance(history, list) or len(history) > attempts:
        raise StateError("invalid diagnosis history")
    for item in history:
        if (
            not isinstance(item, dict)
            or set(item) != {"event", "code", "detail", "digest", "paths", "fallback"}
            or item["code"] not in ("tests", "docs-scope", "criterion", "review")
            or not isinstance(item["digest"], str)
            or not re.fullmatch("[a-f0-9]{64}", item["digest"])
            or item["event"] != safe_ref({"eventId": item["event"]})
            or not isinstance(item["paths"], list)
            or len(item["paths"]) > 4
            or not all(isinstance(p, str) and safe_path(p) for p in item["paths"])
        ):
            raise StateError("invalid diagnosis record")
        code = "criterion" if item["code"] == "review" else item["code"]
        if item["detail"] is None:
            if not isinstance(item["fallback"], str) or not re.fullmatch(
                "[a-f0-9]{64}", item["fallback"]
            ):
                raise StateError("invalid diagnosis fingerprint")
        elif item["fallback"] is not None or not valid_detail(code, item["detail"]):
            raise StateError("invalid diagnosis detail")


def signature(item: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            [item["code"], item["detail"], item["fallback"]], sort_keys=True
        ).encode()
    ).hexdigest()


def comparison(history: list[dict]) -> str:
    if len(history) < 2:
        return "first finding"
    prior, last = history[-2:]
    before, after = prior["detail"], last["detail"]
    if (
        not before
        or not after
        or prior["code"] != last["code"]
        or before["scope"] != after["scope"]
    ):
        return "not comparable"
    if before == after:
        return "unchanged"
    if set(after["ids"]) < set(before["ids"]):
        return "fewer failures"
    return "changed, not proven better"


def describe(row: dict) -> str:
    ids = (row["detail"] or {}).get("ids", [])
    label = row["code"]
    if ids:
        label += f" ({len(ids)}): " + ", ".join(ids[:3])
    return label


def repair_context(hint: str, history: list[dict], remaining: int) -> str:
    current = history[-1]
    prior = describe(history[-2]) if len(history) > 1 else "none"
    return (
        f"{hint}. Current: {describe(current)}. Previous: {prior}. "
        f"Comparison: {comparison(history)}. Product paths in diff: "
        f"{', '.join(current['paths']) or 'unknown'}. Repairs remaining including this: {remaining}. "
        + (
            "Investigate a different cause; do not repeat the same patch."
            if len(history) > 1
            else "Reproduce and make the smallest product correction."
        )
    )
