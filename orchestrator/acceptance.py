"""Acceptance v1: only operator-submitted statements, never planner output."""

import hashlib
import json
import re
from pathlib import Path

from events.schema import valid_acceptance
from orchestrator.changeset import (
    FileEntry,
    documentation_scope,
    path_allowed,
    valid_path,
    valid_scope,
)
from orchestrator.strategies import get_strategy


def unique_fields(pairs: list[tuple]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON field")
    return data


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_block(prose: str) -> tuple[str, dict]:
    block = {}
    markers = re.findall(r"(?im)^\s*(?:`{3,}|~{3,})\s*acceptance", prose)
    if markers:
        match = re.fullmatch(
            r"(.*?)^```acceptance-v1\r?\n(.+?)\r?\n```", prose, re.S | re.M
        )
        if not match or len(markers) != 1:
            raise ValueError("invalid acceptance block")
        prose = match[1].strip()
        block = json.loads(match[2], object_pairs_hook=unique_fields)
        if (
            not isinstance(block, dict)
            or set(block) - {"criteria", "paths"}
            or not isinstance(block.get("criteria"), list)
            or not block["criteria"]
        ):
            raise ValueError("missing acceptance criteria")
        json.dumps(block, ensure_ascii=False).encode("utf-8")
    return prose, block


def contract_for(ticket: bytes, strategy: str) -> dict:
    if get_strategy(strategy).terminal != "merge":
        return {}
    prose, block = _parse_block(ticket.decode("utf-8").strip())
    inferred = documentation_scope(prose) if strategy == "docs" else None
    scope = block.get("paths", inferred)
    if inferred and scope != inferred:
        raise ValueError("conflicting path scope")
    if (strategy == "docs" or "paths" in block) and not valid_scope(scope, strategy):
        raise ValueError("ambiguous path scope")
    criteria: list[dict] = [
        dict(id=f"line-{n}", statement=line.strip(), proof="review", required=True)
        for n, line in enumerate(prose.splitlines(), 1)
        if line.strip()
    ]
    criteria.extend(block.get("criteria", []))
    seen: set[str] = set()
    for c in criteria:
        fields = {"id", "statement", "required", "proof"}
        if not isinstance(c, dict) or not fields <= c.keys():
            raise ValueError("incomplete criterion")
        if c["proof"] == "contains":
            fields.update(("path", "literal"))
            if (
                not _text(c.get("literal"))
                or not valid_path(c.get("path"))
                or (scope and not path_allowed(scope, c["path"], strategy))
            ):
                raise ValueError("invalid mechanical criterion")
        elif c["proof"] != "review":
            raise ValueError("invalid proof")
        if (
            set(c) != fields
            or not _text(c["statement"])
            or not isinstance(c["required"], bool)
            or not isinstance(c["id"], str)
            or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", c["id"])
            or c["id"] in seen
        ):
            raise ValueError("ambiguous criterion")
        seen.add(c["id"])
    if (
        not any(c["required"] for c in criteria)
        or len(json.dumps([criteria, scope])) > 48000
    ):
        raise ValueError("missing or oversized criteria")
    return dict(
        version=1,
        strategy=strategy,
        ticketSha256=hashlib.sha256(ticket).hexdigest(),
        criteria=criteria,
        paths=scope,
    )


def contract_hash(contract: dict) -> str:
    return hashlib.sha256(
        json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def verifier_input(contract: dict) -> dict:
    return dict(
        contractHash=contract_hash(contract),
        paths=contract["paths"],
        strategy=contract["strategy"],
        checks=[
            {k: c[k] for k in ("id", "path", "literal", "required")}
            for c in contract["criteria"]
            if c["proof"] == "contains"
        ],
    )


def mechanical_checks(
    worktree: Path, entries: tuple[FileEntry, ...], request: dict
) -> dict:
    writes = {entry.path: entry.digest for entry in entries if entry.action == "write"}
    results = {}
    for check in request["checks"]:
        name = check["path"]
        status = "FAILED"
        if name in writes and valid_path(name):
            path = worktree / name
            if path.resolve() == path and path.is_file():
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != writes[name]:
                    raise ValueError("mechanical proof: changeset drift")
                if check["literal"].encode() in data:
                    status = "VERIFIED"
        results[check["id"]] = status
    return dict(contractHash=request["contractHash"], results=results)


def gate_proof(contract: dict, events: list[dict], digest: str) -> dict:
    for event in reversed(events):
        if event["type"] in (
            "factory.repair.started",
            "factory.changeset",
            "factory.gate.rejected",
        ):
            break
        if event["type"] == "factory.gate.passed":
            payload = event["payload"]
            proof = payload.get("acceptance")
            checks = verifier_input(contract)["checks"]
            if (
                digest
                and payload.get("changesetHash") == digest
                and valid_acceptance(proof)
                and proof["contractHash"] == contract_hash(contract)
                and set(proof["results"]) == {c["id"] for c in checks}
                and all(
                    not c["required"] or proof["results"][c["id"]] == "VERIFIED"
                    for c in checks
                )
            ):
                return proof
            break
    raise ValueError("missing or stale mechanical acceptance evidence")
