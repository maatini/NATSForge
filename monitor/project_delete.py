"""Plan an explicit local target deletion; never use labels or filters as ownership."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from monitor.index import EventIndex
from monitor.runs import RunManager, RunRequestError
from monitor.scaffolding import validate_repo_name
from orchestrator.apply import incomplete_apply_tasks
from orchestrator.cleanup import SETTLED_STATES
from orchestrator.command_ledger import CommandLedger
from orchestrator.policy import is_valid_task_id
from orchestrator.run_register import read_register


@dataclass(frozen=True)
class ProjectDeletion:
    target: Path
    task_ids: tuple[str, ...]
    revision: str
    tickets: tuple[Path, ...]


def local_target(runs: RunManager, name: str) -> Path | None:
    """Only real, direct children of the factory's own targets directory."""
    try:
        if validate_repo_name(name) != name:
            return None
    except RunRequestError:
        return None
    base = runs.factory_root / "targets"
    target = base / name
    root = runs.worktree_root
    if (
        base.is_symlink()
        or target.is_symlink()
        or not target.is_dir()
        or target.is_mount()
        or target.resolve() != target
        or target.is_relative_to(root)
        or root.is_relative_to(target)
    ):
        return None
    return target


def _check_roots(root: Path) -> None:
    for filename in ("commands.json", "commands.lock"):
        if (root / "_worker" / filename).is_symlink():
            raise RunRequestError("Unsafe worker ledger path.")
    for name in ("_meta", "_sources", "_runs", "_tickets", "_worker"):
        path = root / name
        if path.is_symlink() or path.is_mount():
            raise RunRequestError("Unsafe artifact directory. Check the worktree root.")


def _checkpoint(root: Path, key: str) -> dict:
    meta = root / "_meta" / key
    path = meta / "state.json"
    if meta.is_symlink() or path.is_symlink():
        raise RunRequestError("Unsafe checkpoint path.")
    if not path.exists():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(state, dict)
        or state.get("taskId", key) != key
        or not isinstance(state.get("order", {}), dict)
    ):
        raise RunRequestError("Invalid checkpoint. Verify run ownership first.")
    return state


def plan_deletion(runs: RunManager, index: EventIndex, target: Path) -> ProjectDeletion:
    root = runs.worktree_root
    _check_roots(root)
    if incomplete_apply_tasks(target):
        raise RunRequestError(
            "Recover the incomplete apply before deleting this project."
        )
    summaries = {task.task_id: task for task in index.tasks()}
    known = set(summaries) | runs.registered_ids()
    known.update(p.stem for p in (root / "_runs").glob("*.json"))
    known.update(p.name for p in (root / "_meta").glob("*") if p.is_dir())
    selected = []
    for key in sorted(known):
        if not is_valid_task_id(key):
            raise RunRequestError("Invalid task ID. Verify ownership before deleting.")
        register = runs.register_path(key)
        if register.is_symlink():
            raise RunRequestError("Unsafe run register path.")
        data = read_register(root, key)
        if register.exists() and (not data or data.get("taskId") != key):
            raise RunRequestError("Invalid run register. Verify run ownership first.")
        state = _checkpoint(root, key)
        summary = summaries.get(key)
        handle = runs.get(key)
        repos = {
            str(repo)
            for repo in (
                summary.repo if summary else None,
                handle.repo if handle else None,
                (data or {}).get("repo"),
                state.get("order", {}).get("repo"),
            )
            if repo
        }
        if str(target) not in repos:
            continue
        if len(repos) != 1 or key.startswith("_") or key == "command":
            raise RunRequestError("Unsafe task ID or conflicting project ownership.")
        if (
            (handle and (handle.active or handle.state not in SETTLED_STATES))
            or (data and data.get("state") not in SETTLED_STATES)
            or (
                state
                and (
                    state.get("applying")
                    or (not data and not summary and state.get("stage") != "done")
                )
            )
            or (
                summary
                and not (summary.completed or summary.cancelled)
                and not (handle or data)
            )
        ):
            raise RunRequestError(
                "Stop all active or queued runs before deleting this project."
            )
        for path in (root / key, root / "_sources" / key, root / "_meta" / key):
            if path.is_symlink() or path.is_mount():
                raise RunRequestError("Unsafe run artifact path.")
        selected.append(key)
    # Match the longest known id: deleting "run" must not erase "run-2" tickets.
    tickets = []
    for path in sorted((root / "_tickets").glob("*.md")):
        owner = max(
            (
                key
                for key in known
                if path.stem == key or path.name.startswith(key + "-")
            ),
            key=len,
            default="",
        )
        if owner in selected:
            tickets.append(path)
    stat = target.stat()
    identity = (str(target), stat.st_dev, stat.st_ino, stat.st_ctime_ns, selected)
    revision = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return ProjectDeletion(target, tuple(selected), revision, tuple(tickets))


def erase_local(runs: RunManager, index: EventIndex, plan: ProjectDeletion) -> None:
    """Remove only factory-owned paths. Never follow paths supplied by a register."""
    root = runs.worktree_root
    _check_roots(root)
    CommandLedger(root).discard_tasks(set(plan.task_ids))
    for path in plan.tickets:
        path.unlink(missing_ok=True)
    for key in plan.task_ids:
        for path in (root / key, root / "_sources" / key, root / "_meta" / key):
            if path.exists():
                shutil.rmtree(path)
        for path in (root / "_runs").glob(f"{key}.*"):
            path.unlink(missing_ok=True)
        runs.discard_handle(key)
        index.drop(key)
    shutil.rmtree(plan.target)
