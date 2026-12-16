"""Bind workload inputs, effective role settings and sidecars to a checkpoint."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from agents.harness import role_max_turns
from orchestrator.acceptance import contract_for
from orchestrator.classification import (
    EFFORT_FLOOR,
    effort_at_least,
    resolve_role_turns,
)
from orchestrator.models import LLM_ROLES, agent_effort, agent_model, load_model_config
from orchestrator.pipeline_context import PipelineContextBase
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.pipeline_types import PipelinePaths
from orchestrator.recovery import policy
from orchestrator.review_pair import PROTOCOL
from orchestrator.run_spec import RunSpec
from orchestrator.strategies import CATALOG_VERSION, STAGES, get_strategy
from orchestrator.test_contract import TEST_CONTRACT_VERSION

VERSION = 3


def fingerprint(data: Any) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _head(path: Path) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=path, text=True
    ).strip()


def model_settings() -> dict[str, Any]:
    config = load_model_config()
    return {
        "routingHash": fingerprint(asdict(config) if config else None),
        "roles": {
            name: {
                "model": agent_model(name),
                "effort": agent_effort(name),
                "override": bool(os.environ.get(f"FACTORY_MODEL_{name.upper()}")),
            }
            for name in LLM_ROLES
        },
    }


def order_record(
    p: PipelineContextBase,
    worktree: Path,
    *,
    signals: dict[str, bool] | None = None,
    started: int | None = None,
) -> dict[str, Any]:
    ticket = p.ticket_bytes
    if ticket is None and p.triage.outcome == "run":
        raise StateError(f"ticket unreadable: {p.original_ticket}")
    record = {
        "version": VERSION,
        "recovery": dict(policy(p.operator_timeout, p.operator_max_repairs),
                         started=p.state.recovery["started"] if started is None else started),
        "acceptanceVersion": 1,
        "reviewProtocol": PROTOCOL,
        "testContractVersion": TEST_CONTRACT_VERSION,
        "ticketPath": str(p.original_ticket),
        "ticketSha256": hashlib.sha256(ticket).hexdigest()
        if ticket is not None
        else None,
        "repo": str(p.repo),
        "baseCommit": _head(worktree),
        "repoHead": _head(p.repo) if (p.repo / ".git").exists() else None,
        "contract": asdict(p.contract),
        "catalogVersion": CATALOG_VERSION,
        "preflight": asdict(p.triage),
        "signals": signals
        if signals is not None
        else asdict(p._classification_signals()),
        "options": p.spec.order_options(),
        "models": model_settings(),
    }
    # Normalize tuples once, before comparing new and deserialized records.
    return json.loads(json.dumps(record))


def resume_spec(spec: RunSpec, state: PipelineState) -> RunSpec:
    if state.order.get("version") != VERSION:
        raise StateError("unsupported or legacy checkpoint version")
    options = state.order["options"]
    if not isinstance(options, dict) or set(options) != set(spec.order_options()):
        raise StateError("invalid checkpoint options")
    for key, value in spec.order_options().items():
        if spec.supplied(key) and options[key] != value:
            raise StateError(f"resume option {key} differs from checkpoint")
    return replace(spec, **options)


def check_order(p: PipelineContextBase, worktree: Path, state: PipelineState) -> None:
    if not isinstance(state.recovery, dict) or type(state.recovery.get("started")) is not int:
        raise StateError("invalid recovery start")
    current = order_record(p, worktree, signals=state.order["signals"], started=state.recovery["started"])
    if "docsScope" in state.order:
        raise StateError("legacy docsScope checkpoint: new task required")
    for name in current:
        if current[name] != state.order.get(name):
            raise StateError(f"resume {name} differs from checkpoint")
    if state.classification and state.triage_outcome != "needs_human":
        check_acceptance(state, p.ticket_bytes or b"")
    if set(state.roles) != set(LLM_ROLES):
        raise StateError("missing checkpoint role settings")


def resolve_roles(p: PipelineContextBase) -> None:
    state = p.state
    for role, settings in state.order["models"]["roles"].items():
        level = state.effort_class if role != "triage" else ""
        turns = (
            resolve_role_turns(role, level, p.operator_max_turns)
            if level
            else role_max_turns(role, p.max_turns)
        )
        state.roles[role] = {
            "turns": turns,
            "model": settings["model"],
            "effort": effort_at_least(settings["effort"], EFFORT_FLOOR.get(level)),
            "timeout": state.effective_timeout if level else p.timeout,
        }


def read_artifact(path: Path) -> bytes:
    if path.resolve() != path or not path.is_file() or not path.stat().st_mode & 0o444:
        raise StateError(f"missing, unreadable or redirected file: {path}")
    return path.read_bytes()


def text_bytes(path: Path) -> bytes:
    """Canonical text form shared by delivery and checkpoint checks."""
    return (
        read_artifact(path)
        .decode("utf-8")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .encode()
    )


def bind_files(state: PipelineState, paths: PipelinePaths, *names: str) -> None:
    for name in names:
        path = paths.sidecar / name
        content = read_artifact(path) if name == "ticket.md" else text_bytes(path)
        digest = hashlib.sha256(content).hexdigest()
        if state.files.setdefault(name, digest) != digest:
            raise StateError(f"checkpoint file changed: {name}")


def check_files(state: PipelineState, paths: PipelinePaths) -> None:
    if paths.sidecar.resolve() != paths.sidecar:
        raise StateError("redirected checkpoint directory")
    names = {"ticket.md", paths.baseline.name}
    if state.classification:
        names.update((paths.triage.name, paths.architecture.name))
        stage = STAGES.index(state.stage)
        if state.triage_outcome != "needs_human":
            if stage >= STAGES.index("research") and state.research_required:
                names.add(paths.research.name)
            if stage >= STAGES.index("plan"):
                names.add(paths.plan.name)
            strategy = get_strategy(state.strategy_id)
            if stage >= STAGES.index("test") and "test" in strategy.stages:
                names.add(paths.lock.name)
            if (
                stage >= STAGES.index("build_gate")
                and strategy.gate_mode == "baseline"
                and "." not in state.order["contract"]["write_roots"]
            ):
                names.add(paths.baseline_lock.name)
    if missing := names.difference(state.files):
        raise StateError(
            f"missing checkpoint file hashes: {', '.join(sorted(missing))}"
        )
    bind_files(state, paths, *state.files)
    if "research.md" not in state.files and paths.research.exists():
        raise StateError("unbound checkpoint file: research.md")


def check_acceptance(state: PipelineState, ticket: bytes) -> None:
    if state.order and (
        hashlib.sha256(ticket).hexdigest() != state.order["ticketSha256"]
        or contract_for(ticket, state.strategy_id) != state.acceptance
    ):
        raise StateError("acceptance differs from checkpoint")
