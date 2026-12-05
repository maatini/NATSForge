"""Apply a gated worktree result back into the source repo directory."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchestrator.apply import ApplyError, apply_changes, changed_files, main
from orchestrator.worktree import ensure_git_repo


def _worktree_with_changes(tmp_path: Path) -> Path:
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".gitignore").write_text("build/\n")
    (wt / "mod.txt").write_text("old\n")
    (wt / "del.txt").write_text("gone\n")
    (wt / "same.txt").write_text("same\n")
    ensure_git_repo(wt)

    (wt / "mod.txt").write_text("new\n")
    (wt / "del.txt").unlink()
    (wt / "same.txt").write_text("same\n")
    (wt / "new").mkdir()
    (wt / "new" / "nested.txt").write_text("nested\n")
    (wt / "build").mkdir()
    (wt / "build" / "ignored.txt").write_text("ignored\n")
    return wt


def test_changed_files_reports_writes_and_deletes_without_ignored(tmp_path: Path):
    wt = _worktree_with_changes(tmp_path)
    assert set(changed_files(wt)) == {
        ("mod.txt", "write"),
        ("del.txt", "delete"),
        ("new/nested.txt", "write"),
    }


def test_apply_changes_writes_copies_and_deletes(tmp_path: Path):
    wt = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")
    (target / "same.txt").write_text("same\n")

    applied = apply_changes(wt, target)

    assert set(applied) == {"mod.txt", "del.txt", "new/nested.txt"}
    assert (target / "mod.txt").read_text() == "new\n"
    assert not (target / "del.txt").exists()
    assert (target / "new" / "nested.txt").read_text() == "nested\n"
    assert (target / "same.txt").read_text() == "same\n"
    assert not (target / "build").exists()


def test_apply_changes_requires_existing_target(tmp_path: Path):
    wt = _worktree_with_changes(tmp_path)
    with pytest.raises(ApplyError):
        apply_changes(wt, tmp_path / "missing")


def test_apply_changes_refuses_same_path(tmp_path: Path):
    wt = _worktree_with_changes(tmp_path)
    with pytest.raises(ApplyError):
        apply_changes(wt, wt)


def test_apply_changes_refuses_target_inside_worktree(tmp_path: Path):
    wt = _worktree_with_changes(tmp_path)
    with pytest.raises(ApplyError):
        apply_changes(wt, wt / "new")


def test_cli_applies_worktree_into_repo(tmp_path: Path, capsys):
    wt = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    (target / "del.txt").write_text("gone\n")

    code = main(["--worktree", str(wt), "--repo", str(target)])

    assert code == 0
    assert "applied 3 file(s)" in capsys.readouterr().out
    assert (target / "new" / "nested.txt").read_text() == "nested\n"


def test_cli_reports_error_for_missing_worktree(tmp_path: Path, capsys):
    target = tmp_path / "repo"
    target.mkdir()
    code = main(["--worktree", str(tmp_path / "missing"), "--repo", str(target)])
    assert code == 1
    assert "cannot read worktree status" in capsys.readouterr().err
