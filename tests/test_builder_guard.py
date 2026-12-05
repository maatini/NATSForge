"""Builder may only write inside the worktree it was given."""

from pathlib import Path

import pytest

from agents.builder import tool_is_allowed
from orchestrator.worktree import create_worktree, ensure_git_repo


def _worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.py").write_text("")
    ensure_git_repo(repo)
    return create_worktree(repo, "task-1", tmp_path / "wt")


def test_write_inside_worktree_is_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Write", {"file_path": str(wt / "utils.py")})
    assert allowed is True
    assert reason == ""


def test_write_outside_worktree_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(tmp_path / "escape.py")}
    )
    assert allowed is False
    assert "worktree" in reason.lower()


def test_read_outside_worktree_is_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, _reason = tool_is_allowed(
        wt, "Read", {"file_path": str(tmp_path / "notes.md")}
    )
    assert allowed is True
