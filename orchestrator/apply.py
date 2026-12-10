"""Copy a sealed worktree result back into the source repo directory.

Apply is bound to a receipt: the hashed changeset that Gate and Review
already accepted. This is not a git merge and is not crash-atomic across
many files — staging shrinks the window; a crash during the rename loop
can still leave a partial tree.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from orchestrator.changeset import (
    FileEntry,
    PathError,
    canonical_rel,
    changeset_hash,
    snapshot_changes,
    status_entries,
)


class ApplyError(ValueError):
    """The worktree changes cannot be applied to the target directory."""


@dataclass(frozen=True)
class HumanApproval:
    """A human decision bound to one sealed receipt.

    The monitor publishes ``factory.human.decision`` and passes the same
    binding here. Apply accepts a ``needs_human`` receipt only when the
    approval names its changeset and the reviewer event it decided on.
    """

    decision: str
    event_id: str
    changeset_hash: str
    review_event_id: str


@dataclass(frozen=True)
class Receipt:
    task_id: str
    changeset_hash: str
    files: tuple[FileEntry, ...]
    baseline: dict[str, str]
    gate_event_id: str
    review_event_id: str
    review_verdict: str
    target: str
    review_changeset_hash: str = ""

    def to_dict(self) -> dict:
        return {
            "taskId": self.task_id,
            "changesetHash": self.changeset_hash,
            "files": [
                {"path": item.path, "digest": item.digest, "action": item.action}
                for item in self.files
            ],
            "baseline": self.baseline,
            "gateEventId": self.gate_event_id,
            "reviewEventId": self.review_event_id,
            "reviewVerdict": self.review_verdict,
            "target": self.target,
            "reviewChangesetHash": self.review_changeset_hash,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Receipt:
        files = tuple(
            FileEntry(
                path=str(item["path"]),
                digest=str(item["digest"]),
                action=str(item["action"]),
            )
            for item in data.get("files") or []
            if isinstance(item, dict)
        )
        return cls(
            task_id=str(data.get("taskId") or ""),
            changeset_hash=str(data.get("changesetHash") or ""),
            files=files,
            baseline={str(key): str(value) for key, value in (data.get("baseline") or {}).items()},
            gate_event_id=str(data.get("gateEventId") or ""),
            review_event_id=str(data.get("reviewEventId") or ""),
            review_verdict=str(data.get("reviewVerdict") or ""),
            target=str(data.get("target") or ""),
            review_changeset_hash=str(data.get("reviewChangesetHash") or ""),
        )


def load_receipt(path: Path) -> Receipt:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApplyError(f"cannot read receipt: {exc}") from exc
    if not isinstance(data, dict):
        raise ApplyError("receipt must be a JSON object")
    return Receipt.from_dict(data)


def write_receipt(path: Path, receipt: Receipt) -> None:
    Path(path).write_text(json.dumps(receipt.to_dict(), indent=2) + "\n", encoding="utf-8")


def changed_files(worktree: Path) -> list[tuple[str, str]]:
    """Return ``(path, "write" | "delete")`` for every worktree change."""
    try:
        return status_entries(worktree)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ApplyError(f"cannot read worktree status: {exc}") from exc


def _digest_at(path: Path) -> str:
    if path.is_symlink():
        return "symlink:" + os.readlink(path)
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    raise ApplyError(f"changed path is not a file: {path}")


def verify_worktree(worktree: Path, receipt: Receipt) -> tuple[FileEntry, ...]:
    entries = snapshot_changes(worktree)
    live = changeset_hash(entries)
    if live != receipt.changeset_hash:
        raise ApplyError("changeset hash mismatch; refusing to apply a mutated worktree")
    return entries


def verify_target_conflicts(target: Path, receipt: Receipt) -> None:
    for item in receipt.files:
        dest = target / item.path
        if not dest.exists() and not dest.is_symlink():
            continue
        current = _digest_at(dest)
        expected = receipt.baseline.get(item.path)
        if expected is None or current != expected:
            raise ApplyError(f"target conflict: {item.path}")


def _validate_dest_paths(target: Path, entries: tuple[FileEntry, ...]) -> None:
    for item in entries:
        try:
            canonical_rel(target, item.path)
        except PathError as exc:
            raise ApplyError(f"refusing path outside target: {item.path}") from exc


def _safe_task_id(task_id: str) -> str:
    if (
        not task_id
        or task_id in {".", ".."}
        or "/" in task_id
        or "\\" in task_id
        or "\x00" in task_id
    ):
        raise ApplyError("receipt taskId is not a safe path segment")
    return task_id


def _require_verdict(
    receipt: Receipt, approval: HumanApproval | None
) -> None:
    verdict = receipt.review_verdict
    if verdict not in {"passed", "needs_human"}:
        raise ApplyError(f"review is {verdict or 'missing'}; refusing apply")
    if not receipt.gate_event_id or not receipt.review_event_id:
        raise ApplyError("receipt is missing required gate or review event ids")
    if not receipt.changeset_hash:
        raise ApplyError("receipt is missing changeset hash")
    if changeset_hash(receipt.files) != receipt.changeset_hash:
        raise ApplyError("receipt files do not match changeset hash")
    if not receipt.review_changeset_hash:
        raise ApplyError("receipt is missing the review changeset hash")
    if receipt.review_changeset_hash != receipt.changeset_hash:
        raise ApplyError("review changeset hash does not match the sealed changeset")
    if verdict == "needs_human":
        if approval is None:
            raise ApplyError("review needs a human approval; refusing apply")
        if approval.decision != "approved":
            raise ApplyError(f"human decision is {approval.decision or 'missing'}; refusing apply")
        if not approval.event_id:
            raise ApplyError("human approval has no event id")
        if approval.changeset_hash != receipt.changeset_hash:
            raise ApplyError("human approval does not match the sealed changeset")
        if approval.review_event_id != receipt.review_event_id:
            raise ApplyError("human approval does not match the sealed review event")


def _stage_file(source: Path, staged: Path, action: str) -> None:
    staged.parent.mkdir(parents=True, exist_ok=True)
    if staged.exists() or staged.is_symlink():
        staged.unlink()
    if action == "symlink" or source.is_symlink():
        os.symlink(os.readlink(source), staged)
        return
    if source.is_file():
        shutil.copy2(source, staged)
        return
    raise ApplyError(f"changed path is not a file: {source}")


def apply_changes(
    worktree: Path,
    target: Path,
    receipt: Receipt,
    *,
    dry_run: bool = False,
    human_approval: HumanApproval | None = None,
) -> list[str]:
    """Copy writes and deletions from ``worktree`` into ``target``.

    Existing target files are overwritten only when they still match the
    sealed baseline. Returns the applied paths in receipt order.
    """
    worktree = Path(worktree).resolve()
    target = Path(target).resolve()
    if not target.is_dir():
        raise ApplyError(f"target is not a directory: {target}")
    if worktree == target:
        raise ApplyError("worktree and target are the same directory")
    if worktree.is_relative_to(target) or target.is_relative_to(worktree):
        raise ApplyError("worktree and target must not contain each other")

    _require_verdict(receipt, human_approval)
    entries = verify_worktree(worktree, receipt)
    _validate_dest_paths(target, entries)
    verify_target_conflicts(target, receipt)

    applied = [item.path for item in entries]
    if dry_run:
        for item in entries:
            print(f"{item.action} {item.path}")
        return applied

    staging_root = (target / ".factory-apply-staging" / _safe_task_id(receipt.task_id)).resolve()
    try:
        staging_root.relative_to(target.resolve())
    except ValueError as exc:
        raise ApplyError("apply staging path escapes the target") from exc
    if staging_root.exists():
        shutil.rmtree(staging_root)
    staging_root.mkdir(parents=True, exist_ok=True)
    try:
        for item in entries:
            if item.action == "delete":
                continue
            source = worktree / item.path
            staged = staging_root / item.path
            _stage_file(source, staged, item.action)
        for item in entries:
            dest = target / item.path
            if item.action == "delete":
                if dest.is_symlink() or dest.is_file():
                    dest.unlink()
                elif dest.exists():
                    raise ApplyError(f"cannot delete directory: {item.path}")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_symlink() or dest.is_file():
                dest.unlink()
            os.replace(staging_root / item.path, dest)
        shutil.rmtree(staging_root, ignore_errors=True)
    except OSError as exc:
        raise ApplyError(f"cannot write changes: {exc}") from exc
    return applied


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply a sealed worktree result into the source repo directory"
    )
    parser.add_argument("--worktree", required=True, help="Worktree of a passed run")
    parser.add_argument("--repo", required=True, help="Source repo directory to update")
    parser.add_argument("--task-id", default=None, help="Load _meta/{taskId}/receipt.json")
    parser.add_argument("--receipt", default=None, help="Path to receipt.json")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print actions")
    return parser.parse_args(argv)


def _receipt_path(args: argparse.Namespace) -> Path:
    if args.receipt:
        return Path(args.receipt)
    if args.task_id:
        return Path(args.worktree).resolve().parent / "_meta" / args.task_id / "receipt.json"
    raise ApplyError("receipt required (--receipt or --task-id)")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        receipt = load_receipt(_receipt_path(args))
        applied = apply_changes(
            Path(args.worktree),
            Path(args.repo),
            receipt,
            dry_run=args.dry_run,
        )
    except ApplyError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.dry_run:
        print(f"dry-run {len(applied)} file(s) -> {Path(args.repo).resolve()}")
        return 0
    for rel in applied:
        print(rel)
    print(f"applied {len(applied)} file(s) to {Path(args.repo).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
