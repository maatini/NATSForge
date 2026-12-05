"""Tester may only write under the contract's write_roots inside the worktree."""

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


def test_write_under_tests_is_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "tests" / "test_utils.py")}, write_roots=("tests",)
    )
    assert allowed is True
    assert reason == ""


def test_write_utils_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "utils.py")}, write_roots=("tests",)
    )
    assert allowed is False
    assert "write_roots" in reason.lower()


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


def test_write_still_denied_outside_worktree(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, _ = tool_is_allowed(
        wt, "Write", {"file_path": str(tmp_path / "escape.py")}, write_roots=(".",)
    )
    assert allowed is False


def test_bash_git_commit_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Bash", {"command": "git commit -am 'x'"}, write_roots=("tests",)
    )
    assert allowed is False
    assert "commit" in reason.lower()
