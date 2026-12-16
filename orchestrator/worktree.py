"""Isolated git worktrees for a single factory run.

The builder process receives only this worktree path and must write
inside it. The verifier later inspects the same tree (diff + tests)
in a separate process, so it never sees the builder's memory.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

BRANCH_PREFIX = "factory/"
SOURCE_COPY_DIR = "_sources"
META_DIR = "_meta"


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    )


def ensure_git_repo(path: Path) -> None:
    """Make `path` a git repo with an initial commit if it is not one already.

    Generated targets such as targets/target have no .git directory.
    A worktree requires at least one commit, so the orchestrator calls
    this before create_worktree.
    """
    path = path.resolve()
    git_dir = path / ".git"
    if git_dir.exists():
        return
    _run(["git", "init", "-b", "main"], cwd=path)
    _run(["git", "config", "user.email", "factory@local"], cwd=path)
    _run(["git", "config", "user.name", "factory"], cwd=path)
    _run(["git", "add", "-A"], cwd=path)
    # Allow empty commit so a blank target still gets a worktree.
    _run(["git", "commit", "--allow-empty", "-m", "factory: initial target"], cwd=path)


def worktree_path(worktree_root: Path, task_id: str) -> Path:
    return worktree_root.resolve() / task_id


def meta_dir(worktree_root: Path, task_id: str) -> Path:
    """Sidecar directory for plan/research. Not part of the git worktree."""
    return worktree_root.resolve() / META_DIR / task_id


def branch_name(task_id: str) -> str:
    return f"{BRANCH_PREFIX}{task_id}"


def _is_git_repo(path: Path) -> bool:
    git = path / ".git"
    return git.exists()


def _mise_cache_dirs(repo: Path) -> set[str]:
    """Skip only explicitly ignored root caches, before copytree follows their links."""
    ignore = repo / ".gitignore"
    if not (repo / "mise.toml").is_file() or ignore.is_symlink() or not ignore.is_file():
        return set()
    rules = set(ignore.read_bytes().splitlines())
    # Recognize the simple scaffold rules only; don't guess at re-inclusions.
    if any(line.startswith(b"!") for line in rules):
        return set()
    caches = (".venv", ".pytest_cache", "__pycache__", "node_modules", "target")
    return {
        name for name in caches
        if (f"{name}/".encode() in rules or f"/{name}".encode() in rules)
        and (repo / name).is_dir()
    }


def prepare_source_repo(repo: Path, task_id: str, worktree_root: Path) -> Path:
    """Return a git repo to attach the worktree to.

    A directory that is not yet a git repo is copied under
    `{worktree_root}/_sources/{task_id}` and initialized there. The
    original tree is left untouched so demo targets such as
    generated targets such as targets/target never gain a nested .git.
    """
    repo = repo.resolve()
    if _is_git_repo(repo):
        return repo
    source = worktree_root.resolve() / SOURCE_COPY_DIR / task_id
    if source.exists():
        shutil.rmtree(source)
    caches = _mise_cache_dirs(repo)
    shutil.copytree(
        repo, source, ignore=lambda directory, _: caches if Path(directory) == repo else set()
    )
    ensure_git_repo(source)
    return source


def create_worktree(repo: Path, task_id: str, worktree_root: Path) -> Path:
    worktree_root.mkdir(parents=True, exist_ok=True)
    source = prepare_source_repo(repo, task_id, worktree_root)
    dest = worktree_path(worktree_root, task_id)
    if dest.exists():
        raise FileExistsError(f"worktree already exists: {dest}")
    _run(
        ["git", "worktree", "add", "-b", branch_name(task_id), str(dest), "HEAD"],
        cwd=source,
    )
    return dest


def remove_worktree(repo: Path, worktree: Path, task_id: str) -> None:
    worktree = worktree.resolve()
    source_copy = worktree.parent / SOURCE_COPY_DIR / task_id
    git_cwd = source_copy if source_copy.exists() else repo.resolve()
    if worktree.exists():
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree)],
            cwd=git_cwd,
            check=False,
            text=True,
            capture_output=True,
        )
    subprocess.run(
        ["git", "branch", "-D", branch_name(task_id)],
        cwd=git_cwd,
        check=False,
        text=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "worktree", "prune"],
        cwd=git_cwd,
        check=False,
        text=True,
        capture_output=True,
    )
    if source_copy.exists():
        shutil.rmtree(source_copy, ignore_errors=True)
    sources_root = worktree.parent / SOURCE_COPY_DIR
    if sources_root.is_dir() and not any(sources_root.iterdir()):
        sources_root.rmdir()


def remove_task_metadata(worktree_root: Path, task_id: str) -> None:
    """Explicit discard, separate from removing the git resources."""
    meta = meta_dir(worktree_root, task_id)
    if meta.exists():
        shutil.rmtree(meta, ignore_errors=True)
    meta_root = meta.parent
    if meta_root.is_dir() and not any(meta_root.iterdir()):
        meta_root.rmdir()


def git_diff(worktree: Path, path: str | None = None) -> str:
    """Unstaged + untracked-as-diff view of the builder's changes.

    Unreadable untracked files (bytecode, binaries) are omitted so the
    gate does not demand file.changed coverage for pytest cache.
    """
    worktree = worktree.resolve()
    args = ["git", "diff", "--no-color", "HEAD"]
    if path:
        args.extend(["--", path])
    tracked = subprocess.run(args, cwd=worktree, check=False, text=True, capture_output=True)
    diff = tracked.stdout or ""
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=worktree,
        check=False,
        text=True,
        capture_output=True,
    )
    for rel in [line for line in (untracked.stdout or "").splitlines() if line]:
        if path and rel != path:
            continue
        file_path = worktree / rel
        try:
            content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        diff += f"\ndiff --git a/{rel} b/{rel}\nnew file\n--- /dev/null\n+++ b/{rel}\n"
        for line in content.splitlines():
            diff += f"+{line}\n"
    return diff


def resolve_inside_worktree(worktree: Path, target: str) -> Path:
    """Return the resolved path if it stays inside the worktree, else raise."""
    root = worktree.resolve()
    candidate = Path(target)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"path escapes worktree: {target}") from exc
    return resolved
