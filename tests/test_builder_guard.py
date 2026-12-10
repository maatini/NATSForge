"""Builder may only write inside the worktree it was given."""

from pathlib import Path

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


def test_bash_pytest_in_worktree_is_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Bash", {"command": "pytest -q"})
    assert allowed is True
    assert reason == ""


def test_bash_cwd_outside_worktree_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Bash", {"command": "ls", "cwd": str(tmp_path)}
    )
    assert allowed is False
    assert "worktree" in reason.lower()


def test_bash_working_directory_outside_worktree_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Bash", {"command": "ls", "working_directory": str(tmp_path)}
    )
    assert allowed is False
    assert "worktree" in reason.lower()


def test_bash_git_commit_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Bash", {"command": "git commit -am 'x'"})
    assert allowed is False
    assert "commit" in reason.lower()


def test_bash_git_push_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Bash", {"command": "git push origin main"})
    assert allowed is False
    assert "push" in reason.lower()


def test_bash_git_merge_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Bash", {"command": "git merge other"})
    assert allowed is False
    assert "merge" in reason.lower()


def test_builder_write_under_tests_is_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt,
        "Write",
        {"file_path": str(wt / "tests" / "test_utils.py")},
        write_roots=("tests",),
    )
    assert allowed is False
    assert "write_roots" in reason.lower() or "tests" in reason.lower()


def test_builder_write_utils_still_allowed(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Write", {"file_path": str(wt / "utils.py")}, write_roots=("tests",)
    )
    assert allowed is True
    assert reason == ""


def test_write_absolute_path_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(wt, "Write", {"file_path": "/etc/passwd"})
    assert allowed is False


def test_write_via_symlink_escape_denied(tmp_path: Path):
    wt = _worktree(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("nope\n")
    link = wt / "leak.py"
    link.symlink_to(outside)
    allowed, reason = tool_is_allowed(wt, "Write", {"file_path": str(link)})
    assert allowed is False
    assert "worktree" in reason.lower() or "escape" in reason.lower()


def test_bash_absolute_redirect_outside_worktree_denied(tmp_path: Path):
    """The Bash policy now denies redirects escaping the worktree.

    This is still a command-string heuristic, not a sandbox: other
    absolute writes (e.g. via python) remain possible on the host.
    """
    wt = _worktree(tmp_path)
    allowed, reason = tool_is_allowed(
        wt, "Bash", {"command": "echo hi > /tmp/natsforge-escape.txt"}
    )
    assert allowed is False
    assert "redirect" in reason.lower()
