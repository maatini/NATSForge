"""Copy a gated worktree result back into the source repo directory.

The orchestrator keeps every run in an isolated git worktree and never
merges. This module is the explicit delivery step: it copies the paths
reported by ``git status`` (writes and deletions) into ``--repo``.
Ignored build output stays behind.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


class ApplyError(ValueError):
    """The worktree changes cannot be applied to the target directory."""


def changed_files(worktree: Path) -> list[tuple[str, str]]:
    """Return ``(path, "write" | "delete")`` for every worktree change."""
    worktree = worktree.resolve()
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            cwd=worktree,
            check=True,
            text=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ApplyError(f"cannot read worktree status: {exc}") from exc

    tokens = proc.stdout.split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        status, path = token[:2], token[3:]
        rename = status[0] in "RC" or status[1] in "RC"
        if rename:
            old = tokens[index]
            index += 1
            entries.append((old, "delete"))
            entries.append((path, "write"))
        elif "D" in status:
            entries.append((path, "delete"))
        else:
            entries.append((path, "write"))
    return entries


def _resolve_inside(root: Path, rel: str) -> Path:
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ApplyError(f"refusing path outside target: {rel}")
    resolved = (root / rel_path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ApplyError(f"refusing path outside target: {rel}") from exc
    return resolved


def apply_changes(worktree: Path, target: Path) -> list[str]:
    """Copy writes and deletions from ``worktree`` into ``target``.

    Existing target files are overwritten for paths the run changed.
    Returns the applied paths in git status order.
    """
    worktree = Path(worktree).resolve()
    target = Path(target).resolve()
    if not target.is_dir():
        raise ApplyError(f"target is not a directory: {target}")
    if worktree == target:
        raise ApplyError("worktree and target are the same directory")
    if worktree.is_relative_to(target) or target.is_relative_to(worktree):
        raise ApplyError("worktree and target must not contain each other")

    applied: list[str] = []
    for rel, action in changed_files(worktree):
        dest = _resolve_inside(target, rel)
        try:
            if action == "delete":
                if dest.is_symlink() or dest.is_file():
                    dest.unlink()
                elif dest.exists():
                    raise ApplyError(f"cannot delete directory: {rel}")
            else:
                source = _resolve_inside(worktree, rel)
                if source.is_symlink():
                    link = os.readlink(source)
                    if dest.is_symlink() or dest.exists():
                        dest.unlink()
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.symlink(link, dest)
                elif source.is_file():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
                else:
                    raise ApplyError(f"changed path is not a file: {rel}")
        except OSError as exc:
            raise ApplyError(f"cannot write {rel}: {exc}") from exc
        applied.append(rel)
    return applied


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply a gated worktree result into the source repo directory"
    )
    parser.add_argument("--worktree", required=True, help="Worktree of a passed run")
    parser.add_argument("--repo", required=True, help="Source repo directory to update")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        applied = apply_changes(Path(args.worktree), Path(args.repo))
    except ApplyError as exc:
        print(exc, file=sys.stderr)
        return 1
    for rel in applied:
        print(rel)
    print(f"applied {len(applied)} file(s) to {Path(args.repo).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
