"""Canonical paths, worktree snapshots, and tester lock hashes."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from orchestrator.changeset import (
    FileEntry,
    canonical_rel,
    changed_paths,
    changeset_hash,
    freeze_paths,
    ignored_paths,
    lock_after_tester,
    lock_intact,
    snapshot_baseline,
    snapshot_changes,
    status_entries,
)
from orchestrator.worktree import ensure_git_repo


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "wt"
    root.mkdir()
    for rel, content in files.items():
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
    ensure_git_repo(root)
    return root


def test_status_entries_reports_writes_and_deletes(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "old\n", "gone.py": "x\n"})
    (wt / "utils.py").write_text("new\n")
    (wt / "gone.py").unlink()
    (wt / "added.py").write_text("added\n")
    assert set(status_entries(wt)) == {
        ("utils.py", "write"),
        ("gone.py", "delete"),
        ("added.py", "write"),
    }


def test_status_entries_reports_rename_as_delete_plus_write(tmp_path: Path):
    wt = _repo(tmp_path, {"old.py": "x\n"})
    (wt / "old.py").rename(wt / "new.py")
    subprocess.run(
        ["git", "add", "-A"], cwd=wt, check=True, text=True, capture_output=True
    )
    assert set(status_entries(wt)) == {("old.py", "delete"), ("new.py", "write")}


def test_canonical_rel_rejects_absolute_parent_and_nul(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "x\n"})
    with pytest.raises(ValueError):
        canonical_rel(wt, "/etc/passwd")
    with pytest.raises(ValueError):
        canonical_rel(wt, "../escape.py")
    with pytest.raises(ValueError):
        canonical_rel(wt, "a\x00b")
    with pytest.raises(ValueError):
        canonical_rel(wt, "")
    assert canonical_rel(wt, "utils.py") == "utils.py"
    assert canonical_rel(wt, "tests/test_utils.py") == "tests/test_utils.py"


def test_canonical_rel_rejects_symlink_escape(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "x\n"})
    outside = tmp_path / "out.txt"
    outside.write_text("secret\n")
    link = wt / "leak"
    link.symlink_to(outside)
    with pytest.raises(ValueError):
        canonical_rel(wt, "leak")


def test_snapshot_includes_bash_created_file_not_just_git_add(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "old\n"})
    (wt / "utils.py").write_text("new\n")
    (wt / "created_by_bash.txt").write_text("from shell\n")
    entries = snapshot_changes(wt)
    by_path = {e.path: e for e in entries}
    assert by_path["utils.py"].action == "write"
    assert by_path["created_by_bash.txt"].action == "write"
    assert by_path["created_by_bash.txt"].digest != "delete"


def test_snapshot_records_symlink_target_not_referent_bytes(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "payload-bytes\n"})
    link = wt / "alias.py"
    link.symlink_to("utils.py")
    entries = snapshot_changes(wt)
    by_path = {e.path: e for e in entries}
    assert by_path["alias.py"].action == "symlink"
    assert by_path["alias.py"].digest == "symlink:utils.py"
    assert "payload-bytes" not in by_path["alias.py"].digest


def test_changeset_hash_stable_and_order_independent():
    a = FileEntry(path="b.py", digest="aaa", action="write")
    b = FileEntry(path="a.py", digest="bbb", action="write")
    assert changeset_hash((a, b)) == changeset_hash((b, a))
    assert changeset_hash((a, b)) != changeset_hash((a,))


def test_lock_intact_detects_weakened_test_file(tmp_path: Path):
    wt = _repo(tmp_path, {"tests/test_utils.py": "assert add(2, 3) == 5\n"})
    lock = freeze_paths(wt, ("tests",))
    assert lock_intact(wt, lock) is None
    (wt / "tests" / "test_utils.py").write_text("assert True\n")
    violated = lock_intact(wt, lock)
    assert violated == "tests/test_utils.py"


def test_lock_after_tester_dot_roots_use_tester_delta_only(tmp_path: Path):
    wt = _repo(
        tmp_path,
        {"add.go": "package p\n", "add_test.go": "package p\n"},
    )
    (wt / "add.go").write_text("package p\nfunc Add() {}\n")
    (wt / "add_test.go").write_text("package p\nfunc TestAdd() {}\n")
    tester_entries = snapshot_changes(wt)
    # Pretend the tester only touched the test file.
    tester_only = tuple(item for item in tester_entries if item.path.endswith("_test.go"))
    lock = lock_after_tester(wt, (".",), tester_only)
    assert "add_test.go" in lock
    assert "add.go" not in lock
    full = freeze_paths(wt, (".",))
    assert "add.go" in full


def test_lock_after_tester_narrow_roots_covers_mutable_existing(tmp_path: Path):
    wt = _repo(
        tmp_path,
        {
            "tests/test_keep.py": "assert True\n",
            "tests/test_rewrite.py": "assert old_contract()\n",
        },
    )
    (wt / "tests" / "test_rewrite.py").write_text("assert new_contract()\n")
    lock = lock_after_tester(
        wt,
        ("tests",),
        snapshot_changes(wt),
        mutable_existing=("tests/test_rewrite.py",),
    )
    assert lock["tests/test_rewrite.py"] != "assert old_contract()\n"
    assert lock_intact(wt, lock) is None
    (wt / "tests" / "test_rewrite.py").write_text("assert weakened()\n")
    assert lock_intact(wt, lock) == "tests/test_rewrite.py"


def test_lock_after_tester_dot_roots_covers_mutable_existing(tmp_path: Path):
    wt = _repo(
        tmp_path,
        {
            "internal/server/server_test.go": "package server_test\n",
            "internal/game/game.go": "package game\n",
        },
    )
    (wt / "internal" / "server" / "server_test.go").write_text(
        "package server_test\n// new protocol\n"
    )
    tester_only = tuple(
        item
        for item in snapshot_changes(wt)
        if item.path == "internal/server/server_test.go"
    )
    lock = lock_after_tester(
        wt,
        (".",),
        tester_only,
        mutable_existing=("internal/server/server_test.go",),
    )
    assert "internal/server/server_test.go" in lock
    assert "internal/game/game.go" not in lock
    assert lock_intact(wt, lock) is None


def test_snapshot_baseline_hashes_committed_files(tmp_path: Path):
    wt = _repo(tmp_path, {"utils.py": "base\n", "tests/t.py": "t\n"})
    baseline = snapshot_baseline(wt)
    assert "utils.py" in baseline
    assert "tests/t.py" in baseline
    (wt / "utils.py").write_text("changed\n")
    assert snapshot_baseline(wt)["utils.py"] != baseline["utils.py"]


def test_ignored_paths_fail_closed_except_ephemeral_and_allowed(tmp_path: Path):
    wt = _repo(tmp_path, {".gitignore": "*.so\n__pycache__/\ntarget/\n"})
    (wt / "evil.so").write_text("binary\n")
    (wt / "__pycache__").mkdir()
    (wt / "__pycache__" / "x.pyc").write_text("cache\n")
    (wt / "target" / "classes").mkdir(parents=True)
    (wt / "target" / "classes" / "X.class").write_text("compiled\n")

    found = ignored_paths(wt)
    assert "evil.so" in found
    assert "target/" in found
    # Ephemeral caches never block the gate.
    assert "__pycache__/" not in found
    assert found == tuple(sorted(found))

    assert ignored_paths(wt, ("target/",)) == ("evil.so",)


def test_ignored_paths_match_whole_relative_path(tmp_path: Path):
    wt = _repo(tmp_path, {".gitignore": "build/\n"})
    (wt / "build" / "nested").mkdir(parents=True)
    (wt / "build" / "nested" / "out.bin").write_text("x\n")
    assert ignored_paths(wt) == ("build/",)
    assert ignored_paths(wt, ("build/",)) == ()


def test_ignored_paths_allow_nested_ephemeral_dirs(tmp_path: Path):
    wt = _repo(tmp_path, {".gitignore": "__pycache__/\n.pytest_cache/\n"})
    (wt / "tests" / "__pycache__").mkdir(parents=True)
    (wt / "tests" / "__pycache__" / "x.pyc").write_text("cache\n")
    (wt / ".pytest_cache" / "v").mkdir(parents=True)
    (wt / ".pytest_cache" / "v" / "cache").write_text("cache\n")
    assert ignored_paths(wt) == ()


def test_snapshot_changes_leaves_ignored_files_out(tmp_path: Path):
    wt = _repo(tmp_path, {".gitignore": "*.so\n", "utils.py": "a\n"})
    (wt / "evil.so").write_text("binary\n")
    paths = [entry.path for entry in snapshot_changes(wt)]
    assert "evil.so" not in paths


def test_changed_paths_ignores_ephemeral_and_allow_patterns(tmp_path: Path):
    before = {"a.py": "old", "tests/test_a.py": "same"}
    after = {
        "a.py": "new",
        "tests/test_a.py": "same",
        "tests/__pycache__/x.pyc": "cache",
        "target/out.class": "build",
        "tests/test_new.py": "new",
    }
    assert changed_paths(before, after, allow=("target/",)) == [
        "a.py",
        "tests/test_new.py",
    ]
