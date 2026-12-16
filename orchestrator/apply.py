"""Copy a sealed worktree result back into the source repo directory.

Apply is bound to a receipt: the hashed changeset that Gate and Review
already accepted. This is not a git merge and not a transaction: a
multi-file apply cannot be atomic, so it is journaled with backups and
can be rolled back with ``--recover`` (see ``apply_changes``).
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
from orchestrator.ownership import exclusive_owner
from orchestrator.review_pair import PROTOCOL, bound_pair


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
    review_protocol: str = ""
    review_pair: dict | None = None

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
            **({"reviewProtocol": self.review_protocol, "reviewPair": self.review_pair}
               if self.review_protocol or self.review_pair is not None else {}),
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
            review_protocol=str(data.get("reviewProtocol") or ""),
            review_pair=data.get("reviewPair"),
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
    if receipt.review_protocol == PROTOCOL:
        try:
            base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=worktree, text=True).strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ApplyError("cannot verify reviewed baseline") from exc
        if not isinstance(receipt.review_pair, dict) or base != receipt.review_pair.get("baseCommit"):
            raise ApplyError("reviewed baseline changed; refusing apply")
    entries = snapshot_changes(worktree)
    live = changeset_hash(entries)
    if live != receipt.changeset_hash:
        raise ApplyError("changeset hash mismatch; refusing to apply a mutated worktree")
    return entries


def confirmed_target(target: Path, receipt: Receipt) -> tuple[str, ...]:
    """Resolve an interrupted apply only if every sealed path is already installed."""
    _validate_dest_paths(target, receipt.files)
    if receipt.task_id in incomplete_apply_tasks(target):
        raise ApplyError("unfinished apply journal")
    for item in receipt.files:
        dest = target / item.path
        present = dest.exists() or dest.is_symlink()
        if item.action == "delete":
            matches = not present
        else:
            matches = present and _digest_at(dest) == item.digest
        if not matches:
            raise ApplyError(f"unconfirmed target: {item.path}")
    return tuple(item.path for item in receipt.files)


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
    if receipt.review_protocol or receipt.review_pair is not None:
        if receipt.review_protocol != PROTOCOL or not bound_pair(
            receipt.review_pair, task=receipt.task_id, gate=receipt.gate_event_id,
            digest=receipt.changeset_hash, verdict=verdict,
        ):
            raise ApplyError("invalid or missing split review evidence; refusing apply")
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


def _fsync_dir(path: Path) -> None:
    """Best-effort directory fsync (a no-op where unsupported, e.g. Windows)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _journal_path(staging_root: Path) -> Path:
    return staging_root / "journal.json"


def _write_journal(staging_root: Path, journal: dict) -> None:
    tmp = staging_root / "journal.json.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(journal, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, _journal_path(staging_root))
    _fsync_dir(staging_root)


def _read_journal(staging_root: Path) -> dict | None:
    path = _journal_path(staging_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _staging_root_for(target: Path, task_id: str) -> Path:
    staging_root = (target / ".factory-apply-staging" / _safe_task_id(task_id)).resolve()
    try:
        staging_root.relative_to(target.resolve())
    except ValueError as exc:
        raise ApplyError("apply staging path escapes the target") from exc
    return staging_root


def _valid_journal(root: Path, journal: dict | None) -> bool:
    if not journal or journal.get("taskId") != root.name:
        return False
    if journal.get("phase") not in ("prepare", "commit", "done", "rolled_back"):
        return False
    entries = journal.get("entries")
    dirs = journal.get("createdDirs", [])
    if not isinstance(entries, list) or not isinstance(dirs, list):
        return False
    paths = list(dirs)
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("action") not in ("write", "delete", "symlink"):
            return False
        if entry.get("state") not in (
            "pending", "backed_up", "installing", "applied", "restoring", "restored"
        ):
            return False
        paths.append(entry.get("path"))
    return all(isinstance(rel, str) and Path(rel).parts and not Path(rel).anchor
               and ".." not in Path(rel).parts for rel in paths)


def _rollback_staging(target: Path, staging_root: Path, journal: dict) -> None:
    """Record the rollback intent before consuming a backup, including for v1 journals."""
    for entry in reversed(journal["entries"]):
        rel = entry["path"]
        dest = target / rel
        backup = staging_root / "backup" / rel
        staged = staging_root / "staged" / rel
        state = entry["state"]
        if state == "restored":
            continue
        if backup.exists() or backup.is_symlink():
            if entry.get("digest") and (dest.exists() or dest.is_symlink()):
                if entry["action"] == "delete" or entry["digest"] != _digest_at(dest):
                    raise ApplyError(f"file changed since apply: {rel}")
            entry["state"] = "restoring"
            _write_journal(staging_root, journal)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(backup, dest)
        elif state == "restoring":
            # The rename completed but the progress write did not.
            if not (dest.is_file() or dest.is_symlink()):
                raise ApplyError(f"missing restored file: {rel}")
        elif entry.get("original"):
            if state != "pending":
                raise ApplyError(f"missing original backup: {rel}")
        elif entry["action"] != "delete" and (
            state == "applied" or (
                state == "installing" and not (staged.exists() or staged.is_symlink())
            )
        ):
            if dest.is_symlink() or dest.is_file():
                if entry.get("digest") and entry["digest"] != _digest_at(dest):
                    raise ApplyError(f"file changed since apply: {rel}")
                dest.unlink()
        entry["state"] = "restored"
        _write_journal(staging_root, journal)
    for rel in reversed(journal.get("createdDirs", [])):
        try:
            (target / rel).rmdir()
        except FileNotFoundError:
            pass
    journal["phase"] = "rolled_back"
    _write_journal(staging_root, journal)


def target_owner(target: Path):
    resolved = target.resolve()
    return exclusive_owner(resolved.with_name(f".{resolved.name}.factory-apply.lock"), ApplyError)


def recover_apply(target: Path, task_id: str | None = None) -> list[str]:
    with target_owner(target):
        return _recover_owned(target, task_id)


def _recover_owned(target: Path, task_id: str | None) -> list[str]:
    """Roll back (or finish cleaning up) journaled incomplete applies.

    Returns the task ids whose staging area was recovered. Journals in
    phase ``done`` only need cleanup; earlier phases are rolled back to
    the pre-apply tree from the recorded backups.
    """
    target = Path(target).resolve()
    base = target / ".factory-apply-staging"
    if not base.is_dir():
        return []
    recovered: list[str] = []
    for staging_root in sorted(p for p in base.iterdir() if p.is_dir()):
        if task_id is not None and staging_root.name != _safe_task_id(task_id):
            continue
        journal = _read_journal(staging_root)
        if journal is None or not _valid_journal(staging_root, journal):
            raise ApplyError(f"missing or invalid apply journal; preserved {staging_root}")
        if journal["phase"] not in ("done", "rolled_back"):
            _rollback_staging(target, staging_root, journal)
        shutil.rmtree(staging_root)
        recovered.append(str(journal.get("taskId") or staging_root.name))
    return recovered


def incomplete_apply_tasks(target: Path) -> list[str]:
    """Task ids with an unfinished apply journal under ``target``."""
    target = Path(target).resolve()
    base = target / ".factory-apply-staging"
    if not base.is_dir():
        return []
    tasks: list[str] = []
    for staging_root in sorted(p for p in base.iterdir() if p.is_dir()):
        journal = _read_journal(staging_root)
        if not _valid_journal(staging_root, journal) or (journal and journal["phase"] != "done"):
            tasks.append(staging_root.name)
    return tasks


def done_apply_journals(target: Path) -> list[tuple[str, Path]]:
    """(taskId, staging dir) for journals already in phase ``done``."""
    target = Path(target).resolve()
    base = target / ".factory-apply-staging"
    if not base.is_dir():
        return []
    done: list[tuple[str, Path]] = []
    for staging_root in sorted(p for p in base.iterdir() if p.is_dir()):
        journal = _read_journal(staging_root)
        if journal and _valid_journal(staging_root, journal) and journal["phase"] == "done":
            done.append((str(journal.get("taskId") or staging_root.name), staging_root))
    return done


def _prepare_install(target: Path, dest: Path, entry: dict, root: Path, journal: dict) -> None:
    missing = []
    cursor = dest.parent
    while cursor != target and not cursor.exists():
        missing.append(cursor.relative_to(target).as_posix())
        cursor = cursor.parent
    journal["createdDirs"].extend(reversed(missing))
    entry["state"] = "installing"
    _write_journal(root, journal)
    dest.parent.mkdir(parents=True, exist_ok=True)


def apply_changes(
    worktree: Path,
    target: Path,
    receipt: Receipt,
    *,
    dry_run: bool = False,
    human_approval: HumanApproval | None = None,
) -> list[str]:
    """Serialize real apply and journal recovery for the same destination."""
    if dry_run:
        return _apply_owned(worktree, target, receipt, human_approval=human_approval, dry_run=True)
    if not target.is_dir():
        raise ApplyError(f"target directory not found: {target}")
    with target_owner(target):
        return _apply_owned(worktree, target, receipt, human_approval=human_approval)


def _apply_owned(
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

    Crash safety: multi-file apply cannot be atomic, so it is journaled.
    Originals are moved to backups (never unlinked) before the commit
    loop replaces them from staging; a crash leaves a journal that
    :func:`recover_apply` rolls back to the pre-apply tree.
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
    staging_root = _staging_root_for(target, receipt.task_id)
    if staging_root.exists() and not dry_run:
        _recover_owned(target, receipt.task_id)
    verify_target_conflicts(target, receipt)

    applied = [item.path for item in entries]
    if dry_run:
        for item in entries:
            print(f"{item.action} {item.path}")
        return applied

    staging_root.mkdir(parents=True)
    staged_root = staging_root / "staged"
    backup_root = staging_root / "backup"
    staged_root.mkdir(exist_ok=True)
    backup_root.mkdir(exist_ok=True)
    journal: dict = {
        "taskId": receipt.task_id,
        "phase": "prepare",
        "createdDirs": [],
        "entries": [
            {
                "path": item.path, "action": item.action, "state": "pending",
                "original": (target / item.path).exists() or (target / item.path).is_symlink(),
                "digest": item.digest,
            }
            for item in entries
        ],
    }
    try:
        if os.stat(target).st_dev != os.stat(staging_root).st_dev:
            raise ApplyError("apply staging is on a different filesystem than the target")
        _write_journal(staging_root, journal)
        for item in entries:
            if item.action == "delete":
                continue
            _stage_file(worktree / item.path, staged_root / item.path, item.action)
        # Back up every affected original by moving it aside. Nothing
        # the operator had is unlinked in the apply path any more.
        for entry, item in zip(journal["entries"], entries, strict=True):
            dest = target / item.path
            if dest.is_symlink() or dest.is_file():
                backup = backup_root / item.path
                backup.parent.mkdir(parents=True, exist_ok=True)
                os.replace(dest, backup)
                entry["state"] = "backed_up"
                _write_journal(staging_root, journal)
            elif dest.exists():
                raise ApplyError(f"cannot replace directory: {item.path}")
        journal["phase"] = "commit"
        _write_journal(staging_root, journal)
        for entry, item in zip(journal["entries"], entries, strict=True):
            if item.action == "delete":
                entry["state"] = "applied"
                _write_journal(staging_root, journal)
                continue
            dest = target / item.path
            _prepare_install(target, dest, entry, staging_root, journal)
            os.replace(staged_root / item.path, dest)
            entry["state"] = "applied"
            _write_journal(staging_root, journal)
        journal["phase"] = "done"
        _write_journal(staging_root, journal)
    except ApplyError:
        raise
    except OSError as exc:
        raise ApplyError(
            f"cannot write changes: {exc}; incomplete apply is journaled "
            f"at {staging_root} — recover with: python -m orchestrator.apply "
            f"--recover {receipt.task_id} --repo {target}"
        ) from exc
    shutil.rmtree(staging_root, ignore_errors=True)
    return applied


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply a sealed worktree result into the source repo directory"
    )
    parser.add_argument("--worktree", required=False, default=None, help="Worktree of a passed run")
    parser.add_argument("--repo", required=True, help="Source repo directory to update")
    parser.add_argument("--task-id", default=None, help="Load _meta/{taskId}/receipt.json")
    parser.add_argument("--receipt", default=None, help="Path to receipt.json")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print actions")
    parser.add_argument("--recover", default=None, metavar="TASK_ID", help="Roll back an incomplete journaled apply for this task")
    return parser.parse_args(argv)


def _receipt_path(args: argparse.Namespace) -> Path:
    if args.receipt:
        return Path(args.receipt)
    if args.task_id:
        return Path(args.worktree).resolve().parent / "_meta" / args.task_id / "receipt.json"
    raise ApplyError("receipt required (--receipt or --task-id)")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.recover:
        try:
            recovered = recover_apply(Path(args.repo), args.recover)
        except (ApplyError, OSError) as exc:
            print(exc, file=sys.stderr)
            return 1
        for task_id in recovered:
            print(f"recovered {task_id}")
        print(f"recovered {len(recovered)} incomplete apply(ies) in {Path(args.repo).resolve()}")
        return 0
    if not args.worktree:
        print("error: --worktree is required unless --recover is given", file=sys.stderr)
        return 2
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
