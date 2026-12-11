"""Tester policy cases not already covered by the harness policy matrix.

``tool_is_allowed`` in ``agents.tester`` delegates to
``tester_write_policy``; the inside/outside/write_roots/git-commit
matrix lives in ``tests/test_harness.py``. Only the root-shape cases
unique to the tester entry point stay here.
"""

from pathlib import Path

from agents.tester import tool_is_allowed
from orchestrator.worktree import create_worktree, ensure_git_repo


def _worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.py").write_text("")
    tests = repo / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")
    ensure_git_repo(repo)
    return create_worktree(repo, "task-1", tmp_path / "wt")


def test_dot_root_allows_add_test_go(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "add_test.go")}, write_roots=(".",)
    )
    assert allowed is True
    assert reason == ""


def test_internal_root_denies_repo_root_test(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "add_test.go")}, write_roots=("internal",)
    )
    assert allowed is False
    assert "write_roots" in reason.lower()
