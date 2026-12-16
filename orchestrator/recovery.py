"""Bounded recovery for new orders. Never infer permission from diagnostics."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from orchestrator.changeset import FileEntry, path_allowed, valid_path
from orchestrator.classification import resolve_max_repairs, resolve_timeout
from orchestrator.ownership import exclusive_owner
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.strategies import get_strategy
from orchestrator.target_contract import write_allowed
from orchestrator.test_contract import failure_key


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
        version=1,
        profiles=profiles,
        plannerRetries=1,
        triageRetries=1,
        testerRetries=0,
        providerFallbacks=1,
    )


def initial() -> dict:
    return dict(
        started=int(time.time()), counts={}, active=None, failures=[], rounds=[]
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
        raise StateError("recovery deadline exceeded or clock moved backwards")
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


def allow_repair(
    state: PipelineState,
    source: str,
    digest: str,
    diagnosis: str,
    budget: int,
    seen: list[str],
) -> bool:
    if (
        not get_strategy(state.strategy_id).allow_repair
        or not state.builder_attempts
        or state.applied
        or state.applying
        or state.apply_error is not None
        or state.stage in ("review", "sealed", "done")
    ):
        return False
    key = failure_key(digest, source + ":" + diagnosis)
    if key in seen:
        state.reason = (
            "repair stopped: no progress on the same failing changeset. " + state.reason
        )
        return False
    seen.append(key)
    return state.repairs < budget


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
