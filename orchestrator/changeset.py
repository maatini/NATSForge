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
from collections.abc import Mapping, Sequence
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


PathContract = dict[str, list[str]]
_PATH_KEYS = (
    "allowed_paths",
    "allowed_directories",
    "required_changes",
    "referenced_paths",
)


def valid_path(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(re.fullmatch(r"[\w./-]+", value))
        and all(part not in ("", ".", "..", ".git") for part in value.split("/"))
    )


def _documentation_path(path: str) -> bool:
    return path == "README.md" or (
        valid_path(path) and path.startswith("docs/") and path.endswith(".md")
    )


def path_allowed(scope: PathContract, path: str, strategy: str) -> bool:
    return (
        valid_path(path)
        and (strategy != "docs" or _documentation_path(path))
        and path not in scope["referenced_paths"]
        and (
            path in scope["allowed_paths"]
            or any(path.startswith(d + "/") for d in scope["allowed_directories"])
        )
    )


def valid_scope(scope: PathContract | None, strategy: str) -> bool:
    if not isinstance(scope, dict) or set(scope) != set(_PATH_KEYS):
        return False
    if not all(
        isinstance(paths, list)
        and all(valid_path(p) for p in paths)
        and len(paths) == len(set(paths))
        for paths in scope.values()
    ):
        return False
    files, dirs = scope["allowed_paths"], scope["allowed_directories"]
    if strategy == "docs" and (
        not all(map(_documentation_path, files))
        or any(d != "docs" and not d.startswith("docs/") for d in dirs)
    ):
        return False
    return bool(files or dirs) and all(
        path_allowed(scope, p, strategy) for p in files + scope["required_changes"]
    )


def documentation_scope(ticket: str) -> PathContract | None:
    """Recognize a small positive grammar. Never infer all docs from missing filenames."""
    text = ticket.replace("`", "").strip().rstrip(".!")
    # A standalone exclusive target may precede the actual content requirements.
    if head := re.fullmatch(r"(update [\w./-]+\.md only)\.\s+(.+)", text, re.I | re.S):
        if re.search(r"\.md\b|docs/|\b(?:change|update|delete|edit|rename)\b", head[2], re.I):
            return None
        text = head[1]
    paths: list[str] = []
    dirs: list[str] = []
    refs: list[str] = []
    required: list[str] = []
    if re.fullmatch(
        r"(?:update|revise|überarbeite|aktualisiere) (?:the |die )?(?:documentation|dokumentation|docs)",
        text,
        re.I,
    ):
        paths, dirs = ["README.md"], ["docs"]
    elif match := re.fullmatch(
        r"(?:update|revise|edit|überarbeite|aktualisiere|ändere) (?:only |nur )?(?:the |die )?"
        r"(?:markdown(?:-dateien| files) (?:in |under ))?(docs(?:/[\w.-]+)*)/"
        r"(?: only| und lasse den rest unverändert)?",
        text,
        re.I,
    ):
        dirs = [match[1]]
    else:
        name = r"(?:[\w./-]+\.md|README)"
        sequence = rf"{name}(?:\s*(?:,| and | und )\s*{name})*"
        verb = r"(?:update|revise|edit|change|überarbeite|aktualisiere|ändere|ergänze)"
        if link := re.fullmatch(
            rf"(?:ergänze in|füge in|add in|update) ({name}) (?:einen |a |with a )?(?:link|verweis) (?:auf|to) ({name})(?: hinzu)?",
            text,
            re.I,
        ):
            paths, refs = [link[1]], [link[2]]
        elif re.fullmatch(
            rf"(?:{verb} (?:only |nur )?(?:the |die )?{sequence}(?: only)?|(?:ausschließlich|nur) (?:die )?{sequence} ändern)",
            text,
            re.I,
        ):
            paths = re.findall(name, text, re.I)
        else:
            return None
        paths = [
            "README.md" if p.lower() in ("readme", "readme.md") else p for p in paths
        ]
        required = paths.copy()
    scope = dict(
        allowed_paths=paths,
        allowed_directories=dirs,
        required_changes=required,
        referenced_paths=refs,
    )
    return scope if valid_scope(scope, "docs") else None


def path_violation(
    entries: Sequence[FileEntry], strategy: str, scope: PathContract | None
) -> str:
    if scope is None and strategy in ("implement", "refactor"):
        return ""
    if not scope or not valid_scope(scope, strategy):
        return "missing or invalid path scope"
    for item in entries:
        if item.action not in ("write", "delete") or not path_allowed(
            scope, item.path, strategy
        ):
            label = "documentation" if strategy == "docs" else "ticket"
            return f"outside {label} scope: {item.path}"
    writes = {entry.path for entry in entries if entry.action == "write"}
    missing = set(scope["required_changes"]) - writes
    return f"missing required change: {min(missing)}" if missing else ""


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


def changed_paths(
    before: Mapping[str, str],
    after: Mapping[str, str],
    allow: Sequence[str] = (),
) -> list[str]:
    """Paths whose content appeared, disappeared, or changed between snapshots.

    Ephemeral caches and explicit ``allow`` patterns are ignored, matching
    the gate's ignored-file policy.
    """
    changed = [
        path
        for path in sorted(set(before) | set(after))
        if before.get(path) != after.get(path)
    ]
    patterns = tuple(EPHEMERAL_IGNORES) + tuple(allow)
    return [
        path
        for path in changed
        if not any(_ignore_matches(path, pattern) for pattern in patterns)
    ]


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
            item.path: item.digest for item in tester_entries if item.action != "delete"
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
    current = freeze_paths(worktree, (".",))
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
