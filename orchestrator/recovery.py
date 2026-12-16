"""Bounded recovery for new orders. Never infer permission from diagnostics."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from orchestrator.changeset import FileEntry, changeset_hash, path_allowed, valid_path
from orchestrator.classification import resolve_max_repairs, resolve_timeout
from orchestrator.diagnosis import Finding, repair_context, signature, validate_history
from orchestrator.ownership import exclusive_owner
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.strategies import STAGES, get_strategy
from orchestrator.target_contract import write_allowed
from orchestrator.test_contract import failure_key


class RecoveryExpired(StateError):
    """No new work may start after the bound deadline."""


@contextmanager
def task_owner(root: Path, task: str) -> Iterator[None]:
    """Lock a stable sibling, not the replaceable checkpoint or removable sidecar."""
    if (
        not task
        or Path(task).name != task
        or task in (".", "..", "_meta", "_sources", "_owners")
    ):
        raise StateError("invalid task owner name")
    directory = root.resolve() / "_owners"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (task + ".lock")
    with exclusive_owner(path, StateError):
        yield


def policy(timeout: int | None, repairs: int | None) -> dict:
    profiles = {}
    for level in ("lean", "standard", "thorough"):
        seconds = resolve_timeout(level, timeout)
        maximum = resolve_max_repairs(level, repairs)
        if seconds <= 0 or maximum < 0:
            raise StateError("invalid recovery limits")
        profiles[level] = dict(
            timeout=seconds,
            repairs=maximum,
            seconds=(timeout or 600) + (5 + 3 * (maximum + 1)) * seconds,
        )
    return dict(
        version=2,
        stagnationLimit=2,
        profiles=profiles,
        plannerRetries=1,
        triageRetries=1,
        testerRetries=0,
        providerFallbacks=1,
    )


def initial() -> dict:
    return dict(
        started=int(time.time()),
        counts={},
        active=None,
        failures=[],
        rounds=[],
        history=[],
        stop="",
        milestone="created",
        gateRef="",
        reviewRef="",
    )


def _profile(state: PipelineState) -> dict:
    profiles = state.order["recovery"]["profiles"]
    return profiles[state.effort_class or "thorough"]


def remaining(state: PipelineState, timeout: int) -> int:
    if not state.recovery:
        return timeout
    start = state.recovery["started"]
    now = int(time.time())
    seconds = start + _profile(state)["seconds"] - now
    if now < start or seconds <= 0:
        raise RecoveryExpired("recovery deadline exceeded or clock moved backwards")
    return min(timeout, seconds)


def _limits(state: PipelineState) -> dict[str, int]:
    stages = get_strategy(state.strategy_id).stages
    builds = 1 + _profile(state)["repairs"] if "build_gate" in stages else 0
    return dict(
        triage=1,
        researcher=1,
        planner=1,
        tester=int("test" in stages),
        builder=builds,
        verifier=builds,
        reviewer=builds,
    )


def check_recovery(state: PipelineState) -> None:
    record = state.recovery
    if not isinstance(record, dict) or set(record) != set(initial()):
        raise StateError("invalid recovery checkpoint")
    validate_history(record["history"], state.builder_attempts)
    if (
        record["stop"]
        not in (
            "",
            "cycle",
            "stagnation",
            "budget",
            "test-conflict",
            "test-unavailable",
            "protection",
            "baseline",
            "rejected",
            "red",
            "builder",
            "verifier",
            "review",
            "deadline",
        )
        or record["milestone"] not in STAGES
        or not all(
            isinstance(record[k], str) and len(record[k]) <= 64
            for k in ("gateRef", "reviewRef")
        )
    ):
        raise StateError("invalid recovery termination")
    counts = record["counts"]
    limits = _limits(state)
    if (
        type(record["started"]) is not int
        or record["started"] <= 0
        or not isinstance(counts, dict)
        or any(
            type(n) is not int or not 1 <= n <= limits.get(role, 0)
            for role, n in counts.items()
        )
        or not 0 <= state.repairs <= _profile(state)["repairs"]
        or state.builder_attempts != counts.get("builder", 0)
        or state.repairs != max(0, state.builder_attempts - 1)
        or counts.get("verifier", 0) > state.builder_attempts
        or counts.get("reviewer", 0) > counts.get("verifier", 0)
    ):
        raise StateError("invalid recovery counters")
    for key in ("failures", "rounds"):
        items = record[key]
        if (
            not isinstance(items, list)
            or not all(isinstance(s, str) and s for s in items)
            or len(set(items)) != len(items)
            or len(items) > state.builder_attempts
        ):
            raise StateError("invalid recovery history")
    keys = [finding_key(row) for row in record["history"]]
    if list(dict.fromkeys(keys)) != record["failures"]:
        raise StateError("diagnosis history differs from cycle history")
    if state.effort_class and (
        state.effective_max_repairs != _profile(state)["repairs"]
        or state.effective_timeout != _profile(state)["timeout"]
    ):
        raise StateError("effective recovery limits differ from order")
    if record["active"] is not None and not (state.completion and not state.delivered):
        raise StateError("unresolved recovery reservation; new task required")


def reserve(state: PipelineState, role: str, digest: str) -> None:
    record = state.recovery
    counts = record["counts"]
    n = counts.get(role, 0) + 1
    if n > _limits(state).get(role, 0):
        raise StateError(f"{role} recovery budget exhausted")
    if role == "builder":
        if state.repairs != n - 1:
            raise StateError("unreserved builder repair")
        state.builder_attempts = n
    counts[role] = n
    record["active"] = dict(
        role=role,
        number=n,
        digest=digest,
        boundary=len(state.evidence),
        deadline=record["started"] + _profile(state)["seconds"],
    )


def finding_key(item: dict) -> str:
    source = "review" if item["code"] == "review" else "gate"
    return failure_key(item["digest"], source + ":" + signature(item))


def allow_repair(
    state: PipelineState,
    *,
    budget: int,
    record: dict,
    finding: Finding | None,
    entries: tuple[FileEntry, ...],
    roots: tuple[str, ...],
    hint: str,
) -> bool:
    """Consume only a bound gate/review finding; never accept model prose as evidence."""
    if (
        not get_strategy(state.strategy_id).allow_repair
        or not state.builder_attempts
        or state.applied
        or state.applying
        or state.apply_error is not None
        or state.stage in ("review", "sealed", "done")
    ):
        return False
    if state.recovery and (finding is None or record is not state.recovery):
        return False
    history = record["history"]
    seen = record["failures"]
    digest = changeset_hash(entries)
    stop = ""
    key = failure_key(digest, state.reason)
    if finding:
        item = finding.record(digest, entries, roots, state.reason)
        comparable = item["detail"] is not None
        key = finding_key(item)
        history.append(item)
        limit = state.order.get("recovery", {}).get("stagnationLimit", 2)
        if (
            comparable
            and len(history) > limit
            and all(
                signature(past) == signature(item) for past in history[-limit - 1 : -1]
            )
        ):
            stop = "stagnation"
    if key in seen:
        stop = "cycle"
    else:
        seen.append(key)
    if stop or state.repairs >= budget:
        if state.recovery:
            state.recovery["stop"] = stop or "budget"
        if stop:
            state.reason = f"repair stopped: no progress ({stop}). " + state.reason
        return False
    state.attempt_repair_reason = (
        repair_context(hint, history, budget - state.repairs) if finding else hint
    )
    return True


def product_finding(
    pair: dict,
    contract: dict,
    tree: Path,
    entries: tuple[FileEntry, ...],
    roots: tuple[str, ...],
) -> str:
    """Only inspect a pair already bound by checked_review. Return no model text."""
    code, acceptance = pair["reviews"]
    finding = acceptance.get("finding")
    if (
        not finding
        or code["verdict"] != "passed"
        or acceptance["verdict"] != "rejected"
    ):
        return ""
    criterion = finding["criterion"]
    if not any(
        c["id"] == criterion and c["required"] and c["proof"] == "review"
        for c in contract["criteria"]
    ):
        return ""
    if any(
        value != ("FAILED" if key == criterion else "VERIFIED")
        for key, value in acceptance["results"].items()
    ):
        return ""
    name = finding["path"]
    path = tree / name
    if (
        not valid_path(name)
        or not roots
        or write_allowed(name, roots)
        or path.suffix != ".py"
        or path.name.startswith("test_")
        or path.name.endswith("_test.py")
        or path.name == "conftest.py"
        or {"test", "tests"}.intersection(Path(name).parts)
        or (
            contract["paths"] and not path_allowed(contract["paths"], name, "implement")
        )
        or not any(e.path == name and e.action == "write" for e in entries)
        or path.resolve() != path
        or path.stat().st_size > 1_000_000
    ):
        return ""
    number = finding["line"]
    lines = path.read_text(encoding="utf-8").splitlines()
    if number > len(lines) or lines[number - 1] != finding["text"]:
        return ""
    return f"Failed required criterion {criterion} at {name}:{number}"
