"""Delete settled, old factory run artifacts (worktrees, logs, tickets).

Dry-run by default: nothing is removed unless ``cleanup(...,
execute=True)`` or the CLI ``--execute`` flag is given. Safety rules:

- A task is only touched when its run register (``_runs/<task>.json``)
  or its checkpoint (``_meta/<task>/state.json`` stage ``done``) proves
  it settled. Active or unknown states are never touched.
- Receipts under ``_meta/<task>/`` survive unless ``include_receipts``
  is set explicitly (they are needed for a later apply).
- Sealed results without recorded apply retain their worktree and run
  artifacts too; only --include-receipts opts into discarding them.
- Finished apply journals (phase ``done``) are removed from the target
  repos recorded in settled registers; incomplete journals are left
  for ``orchestrator.apply --recover``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from orchestrator.apply import done_apply_journals, incomplete_apply_tasks
from orchestrator.pipeline_state import PipelineState
from orchestrator.policy import is_valid_task_id
from orchestrator.worktree import remove_worktree

SETTLED_STATES = frozenset({"cancelled", "lost", "exited", "completed", "failed"})
ACTIVE_STATES = frozenset({"starting", "queued", "running", "paused"})
_SKIP_DIRS = frozenset({"_runs", "_tickets", "_meta", "_worker"})


@dataclass(frozen=True)
class CleanupCandidate:
    kind: str  # worktree | run-file | ticket | meta | apply-journal
    path: Path
    task_id: str


def _registers(root: Path) -> dict[str, dict]:
    registers: dict[str, dict] = {}
    runs_dir = root / "_runs"
    if runs_dir.is_dir():
        for path in sorted(runs_dir.glob("*.json")):
            if not is_valid_task_id(path.stem):
                continue
            # A damaged register is an unknown state, not a CLI-only task.
            registers[path.stem] = {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and data.get("taskId", path.stem) == path.stem:
                registers[path.stem] = data
    return registers


def _settled(root: Path, task_id: str, registers: dict[str, dict]) -> bool:
    register = registers.get(task_id)
    if register is not None and register.get("state") not in SETTLED_STATES:
        return False
    state_path = root / "_meta" / task_id / "state.json"
    try:
        repo = (register or {}).get("repo")
        if repo and task_id in incomplete_apply_tasks(Path(repo)):
            return False
        if not state_path.is_file():
            return register is not None
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and ("checksums" in data or data.get("order")):
            state = PipelineState.from_dict(data)
            target = state.order.get("repo")
            if target and target != repo and task_id in incomplete_apply_tasks(Path(target)):
                return False
            return state.stage == "done" and state.delivered and not state.applying
        return register is not None or (isinstance(data, dict) and data.get("stage") == "done")
    except (OSError, ValueError, TypeError):
        return False


def _is_old(path: Path, cutoff: float) -> bool:
    try:
        return path.stat().st_mtime <= cutoff
    except OSError:
        return False


def _pending_apply(root: Path, task_id: str) -> bool:
    """A receipt alone cannot supply the files for a later apply."""
    meta = root / "_meta" / task_id
    if not (meta / "receipt.json").exists():
        return False
    try:
        state = json.loads((meta / "state.json").read_text(encoding="utf-8"))
        receipt = json.loads((meta / "receipt.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if not isinstance(state, dict) or not isinstance(receipt, dict):
        return True
    return not state.get("applied") and (
        state.get("review") in ("passed", "needs_human") or bool(receipt.get("files"))
    )


def find_cleanup_candidates(
    worktree_root: Path,
    older_than_days: float,
    *,
    include_receipts: bool = False,
    now: float | None = None,
) -> list[CleanupCandidate]:
    root = Path(worktree_root)
    if not root.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - older_than_days * 86400
    registers = _registers(root)
    candidates: list[CleanupCandidate] = []

    known = set(registers) | {p.name for p in (root / "_meta").glob("*") if p.is_dir()}
    settled = {task for task in known if _settled(root, task, registers)}
    if not include_receipts:
        settled = {task for task in settled if not _pending_apply(root, task)}
    # _meta-only tasks (CLI runs): the glob above covers them; also
    # consider worktree dirs whose task has no register/meta as unsafe.
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name in _SKIP_DIRS or entry.name.startswith("_"):
            continue
        if entry.name in settled and _is_old(entry, cutoff):
            candidates.append(CleanupCandidate("worktree", entry, entry.name))

    runs_dir = root / "_runs"
    if runs_dir.is_dir():
        for path in sorted(runs_dir.iterdir()):
            task_id = path.name.rsplit(".", 1)[0]
            if task_id in settled and _is_old(path, cutoff):
                candidates.append(CleanupCandidate("run-file", path, task_id))

    tickets_dir = root / "_tickets"
    if tickets_dir.is_dir():
        for path in sorted(tickets_dir.iterdir()):
            # Match the most specific known id *before* checking settlement:
            # an active task-2 must not be mistaken for an older task.
            owner = max(
                (t for t in known if path.name.startswith(f"{t}-") or path.stem == t),
                key=len,
                default="",
            )
            if owner in settled and _is_old(path, cutoff):
                candidates.append(CleanupCandidate("ticket", path, owner))

    if include_receipts:
        for task_id in sorted(settled):
            meta = root / "_meta" / task_id
            if meta.is_dir() and _is_old(meta, cutoff):
                candidates.append(CleanupCandidate("meta", meta, task_id))

    repos = {
        str(registers[t]["repo"]) for t in settled if registers.get(t, {}).get("repo")
    }
    for repo in sorted(repos):
        for done_task, staging in done_apply_journals(Path(repo)):
            if _is_old(staging, cutoff):
                candidates.append(CleanupCandidate("apply-journal", staging, done_task))
    return candidates


def _delete(candidate: CleanupCandidate, registers: dict[str, dict]) -> None:
    path = candidate.path
    if candidate.kind == "worktree":
        repo = str((registers.get(candidate.task_id) or {}).get("repo") or "")
        if repo and Path(repo).is_dir():
            remove_worktree(Path(repo), path, candidate.task_id)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    elif candidate.kind in {"meta", "apply-journal"}:
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def cleanup(
    worktree_root: Path,
    older_than_days: float,
    *,
    execute: bool = False,
    include_receipts: bool = False,
    now: float | None = None,
) -> list[CleanupCandidate]:
    """Return candidates; delete them only when ``execute`` is set."""
    root = Path(worktree_root)
    candidates = find_cleanup_candidates(
        root, older_than_days, include_receipts=include_receipts, now=now
    )
    if execute:
        registers = _registers(root)
        for candidate in candidates:
            _delete(candidate, registers)
    return candidates


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clean settled old factory artifacts")
    parser.add_argument(
        "--worktree-root",
        default=os.environ.get(
            "FACTORY_WORKTREE_ROOT",
            str(Path(__file__).resolve().parents[1] / ".factory-worktrees"),
        ),
    )
    parser.add_argument("--older-than-days", type=float, default=30.0)
    parser.add_argument(
        "--execute", action="store_true", help="Actually delete (default: dry-run list)"
    )
    parser.add_argument(
        "--include-receipts",
        action="store_true",
        help="Also delete _meta/<taskId> (receipts) of settled runs",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    candidates = cleanup(
        Path(args.worktree_root),
        args.older_than_days,
        execute=args.execute,
        include_receipts=args.include_receipts,
    )
    verb = "deleted" if args.execute else "would delete (dry-run; pass --execute)"
    for candidate in candidates:
        print(f"{verb}: {candidate.kind} {candidate.path} (task {candidate.task_id})")
    print(f"{len(candidates)} candidate(s) under {Path(args.worktree_root).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
