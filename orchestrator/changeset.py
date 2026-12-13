"""Canonical worktree paths, content hashes, and tester locks.

This is process-level evidence, not an OS sandbox. Snapshots come from
the filesystem (git status + lstat), so Bash-created files are visible
the same way Write-tool files are.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class PathError(ValueError):
    """A path is empty, absolute, traverses, or escapes the worktree."""


# Ignored paths that never matter for the gate: caches, build byproducts of
# the tooling itself, and OS metadata.
EPHEMERAL_IGNORES: tuple[str, ...] = (
    "__pycache__/",
    "*.py[cod]",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
    ".tox/",
    ".nox/",
    ".venv/",
    "venv/",
    ".coverage",
    ".coverage.*",
    "htmlcov/",
    ".DS_Store",
)


@dataclass(frozen=True)
class FileEntry:
    path: str
    digest: str
    action: str  # write | delete | symlink


def canonical_rel(worktree: Path, raw: str) -> str:
    """Return a posix path relative to ``worktree``, or raise PathError."""
    if raw is None or raw == "" or "\x00" in raw:
        raise PathError("path is empty or contains NUL")
    rel = Path(raw)
    if rel.is_absolute() or ".." in rel.parts:
        raise PathError(f"path escapes worktree: {raw}")
    root = worktree.resolve()
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            target = current.resolve()
            try:
                target.relative_to(root)
            except ValueError as exc:
                raise PathError(f"path escapes worktree: {raw}") from exc
        elif current.exists():
            resolved = current.resolve()
            try:
                resolved.relative_to(root)
            except ValueError as exc:
                raise PathError(f"path escapes worktree: {raw}") from exc
        else:
            try:
                current.resolve().relative_to(root)
            except ValueError as exc:
                raise PathError(f"path escapes worktree: {raw}") from exc
    return Path(*rel.parts).as_posix()


def _file_digest(path: Path) -> tuple[str, str]:
    if path.is_symlink():
        return "symlink", "symlink:" + os.readlink(path)
    if path.is_file():
        data = path.read_bytes()
        return "write", hashlib.sha256(data).hexdigest()
    raise PathError(f"changed path is not a file: {path}")


def status_entries(worktree: Path) -> list[tuple[str, str]]:
    """Return ``(path, "write" | "delete")`` for every worktree change.

    Reads git's ``--porcelain=v1 -z`` output, so paths are never quoted or
    escaped and a rename appears as a delete of the old path plus a write of
    the new one. Duplicate entries are possible for a path renamed twice.
    """
    worktree = Path(worktree).resolve()
    proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=worktree,
        check=True,
        text=True,
        capture_output=True,
    )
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


def _ignore_matches(path: str, pattern: str) -> bool:
    """Match one ignored path against one allow pattern.

    A trailing ``/`` marks a directory: it matches that directory itself
    and everything below it. Bare directory names (``__pycache__/``) are
    matched at any depth, like gitignore does; longer patterns are
    rooted at the worktree.
    """
    bare = path[:-1] if path.endswith("/") else path
    if pattern.endswith("/"):
        base = pattern[:-1]
        if "/" in base:
            return bare == base or bare.startswith(base + "/")
        return base in bare.split("/")
    if fnmatch.fnmatchcase(path, pattern):
        return True
    return fnmatch.fnmatchcase(bare.rsplit("/", 1)[-1], pattern)


def ignored_paths(worktree: Path, allow: Sequence[str] = ()) -> tuple[str, ...]:
    """Return ignored worktree paths that no allow pattern covers.

    The gate is fail-closed: everything git ignores (and that is not an
    ephemeral cache path or explicitly allowed by the target contract)
    is reported here. Ignored files stay out of the changeset.
    """
    worktree = Path(worktree).resolve()
    proc = subprocess.run(
        [
            "git",
            "status",
            "--porcelain=v1",
            "-z",
            "--ignored=matching",
            "--untracked-files=all",
        ],
        cwd=worktree,
        check=True,
        text=True,
        capture_output=True,
    )
    patterns = tuple(EPHEMERAL_IGNORES) + tuple(allow)
    blocked: list[str] = []
    for token in proc.stdout.split("\0"):
        if not token.startswith("!! "):
            continue
        path = token[3:]
        if not path:
            continue
        if any(_ignore_matches(path, pattern) for pattern in patterns):
            continue
        blocked.append(path)
    return tuple(sorted(blocked))


def snapshot_changes(worktree: Path) -> tuple[FileEntry, ...]:
    """Return the worktree delta as canonical hashed entries."""
    worktree = worktree.resolve()
    collected: list[FileEntry] = []
    for rel, action in status_entries(worktree):
        path = canonical_rel(worktree, rel)
        if action == "delete":
            collected.append(FileEntry(path=path, digest="delete", action="delete"))
            continue
        full = worktree / path
        kind, digest = _file_digest(full)
        collected.append(FileEntry(path=path, digest=digest, action=kind))
    collected.sort(key=lambda item: item.path)
    return tuple(collected)


def _documentation_path(path: str) -> bool:
    parts = path.split("/")
    return path == "README.md" or (
        parts[0] == "docs" and path.endswith(".md") and "\\" not in path
        and all(part not in ("", ".", "..") for part in parts)
    )


def documentation_scope(ticket: str) -> str:
    """Narrow the docs policy for a literal Markdown path or README request.

    '*' denotes the default documentation set, '' requires clarification.
    Never treat a free-text filename as permission to leave that set.
    """
    names = re.findall(r"(?<![\w/.-])(?:[\w./-]+\.md|README)\b", ticket, re.I)
    paths = {"README.md" if n.lower() in ("readme", "readme.md") else n for n in names}
    if len(paths) == 1:
        path = paths.pop()
        return path if _documentation_path(path) else ""
    if paths or re.search(r"\b(only|exclusively|nur|ausschließlich|ausschliesslich)\b", ticket, re.I):
        return ""
    return "*"


def documentation_violation(entries: Sequence[FileEntry], scope: str | None) -> str:
    if not scope or (scope != "*" and not _documentation_path(scope)):
        return "missing or invalid documentation scope"
    for entry in entries:
        if (entry.action not in ("write", "delete") or not _documentation_path(entry.path)
                or (scope != "*" and entry.path != scope)):
            return f"outside documentation scope: {entry.path}"
    return ""


def changeset_hash(entries: Sequence[FileEntry]) -> str:
    payload = [
        {"path": item.path, "digest": item.digest, "action": item.action}
        for item in sorted(entries, key=lambda item: item.path)
    ]
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _iter_files(worktree: Path, roots: Sequence[str]) -> list[Path]:
    worktree = worktree.resolve()
    found: list[Path] = []
    if "." in roots:
        scan = [worktree]
    else:
        scan = [worktree / root for root in roots]
    for base in scan:
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [name for name in dirnames if name != ".git"]
            for name in filenames:
                found.append(Path(dirpath) / name)
    return found


def freeze_paths(worktree: Path, roots: Sequence[str]) -> dict[str, str]:
    """Hash existing files under tester write_roots."""
    worktree = worktree.resolve()
    lock: dict[str, str] = {}
    for full in _iter_files(worktree, roots):
        try:
            rel = canonical_rel(worktree, str(full.relative_to(worktree)))
        except PathError:
            continue
        if full.is_symlink():
            lock[rel] = "symlink:" + os.readlink(full)
        elif full.is_file():
            lock[rel] = hashlib.sha256(full.read_bytes()).hexdigest()
    return lock


def lock_after_tester(
    worktree: Path,
    roots: Sequence[str],
    tester_entries: Sequence[FileEntry],
    mutable_existing: Sequence[str] = (),
) -> dict[str, str]:
    """Freeze tester-written files.

    Narrow roots (``tests/``, ``src/test``) hash every file under those
    directories. ``write_roots="."`` (Go and similar) only locks the
    tester changeset, so product source stays editable.

    Files listed in ``mutable_existing`` may exist before the tester runs
    and be rewritten by it (declared protocol-changing test files). Their
    post-tester digest joins the lock on both paths, so the builder
    cannot weaken them afterwards either.
    """
    mutable = frozenset(mutable_existing)
    if any(Path(root).as_posix() == "." for root in roots):
        lock = {
            item.path: item.digest
            for item in tester_entries
            if item.action != "delete"
        }
    else:
        lock = freeze_paths(worktree, roots)
    if mutable:
        current = freeze_paths(worktree, (".",))
        for rel in mutable:
            if rel in current:
                lock[rel] = current[rel]
    return lock


def lock_intact(worktree: Path, lock: dict[str, str]) -> str | None:
    """Return the first lock path whose content no longer matches."""
    current = freeze_paths(worktree, ("." ,))
    for path in sorted(lock):
        if current.get(path) != lock[path]:
            return path
    return None


def snapshot_baseline(worktree: Path) -> dict[str, str]:
    """Hash tracked files currently in the worktree (HEAD content on disk)."""
    worktree = worktree.resolve()
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=worktree,
        check=True,
        text=True,
        capture_output=True,
    )
    baseline: dict[str, str] = {}
    for rel in [part for part in proc.stdout.split("\0") if part]:
        path = canonical_rel(worktree, rel)
        full = worktree / path
        if not full.exists() and not full.is_symlink():
            continue
        kind, digest = _file_digest(full)
        if kind == "symlink":
            baseline[path] = digest
        else:
            baseline[path] = digest
    return baseline
