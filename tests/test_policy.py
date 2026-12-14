"""The shared limits live in one place."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from orchestrator.policy import (
    allowed_repo_roots,
    bounded_int,
    is_valid_task_id,
    resolve_inside,
)


@pytest.mark.parametrize("raw", [None, ""])
def test_bounded_int_uses_default_for_empty(raw: object):
    assert bounded_int(raw, field="max turns", default=20, low=1, high=200) == 20


@pytest.mark.parametrize("raw", ["7", 7, " 7 "])
def test_bounded_int_parses_valid_values(raw: object):
    assert bounded_int(raw, field="max turns", default=20, low=1, high=200) == 7


def test_bounded_int_rejects_non_numbers():
    with pytest.raises(ValueError) as excinfo:
        bounded_int("many", field="timeout", default=600, low=10, high=86_400)
    assert str(excinfo.value) == "timeout must be a number"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (0, "max turns must be between 1 and 200"),
        (201, "max turns must be between 1 and 200"),
    ],
)
def test_bounded_int_rejects_out_of_range(raw: object, message: str):
    with pytest.raises(ValueError) as excinfo:
        bounded_int(raw, field="max turns", default=20, low=1, high=200)
    assert str(excinfo.value) == message


def test_bounded_int_accepts_the_bounds():
    assert bounded_int(1, field="max turns", default=20, low=1, high=200) == 1
    assert bounded_int(200, field="max turns", default=20, low=1, high=200) == 200


@pytest.mark.parametrize("value", ["abc", "a" * 64, "task_1-2", "0", "A"])
def test_is_valid_task_id_accepts(value: str):
    assert is_valid_task_id(value) is True


@pytest.mark.parametrize("value", ["", "a" * 65, "with space", "slash/no", "dot.dot", "ümlaut"])
def test_is_valid_task_id_rejects(value: str):
    assert is_valid_task_id(value) is False


def test_is_valid_task_id_rejects_non_strings():
    # Fail closed: None/True/numbers must not become the ids "None"/"True"/"123".
    assert is_valid_task_id(123) is False
    assert is_valid_task_id(None) is False
    assert is_valid_task_id(True) is False
    assert is_valid_task_id(Path("x/y")) is False


def test_resolve_inside_accepts_child(tmp_path: Path):
    root = tmp_path / "root"
    child = root / "a" / "b"
    child.mkdir(parents=True)
    assert resolve_inside(child, root) is True


def test_resolve_inside_accepts_the_root_itself(tmp_path: Path):
    assert resolve_inside(tmp_path, tmp_path) is True


def test_resolve_inside_rejects_outside(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    assert resolve_inside(other / "file.md", root) is False


def test_resolve_inside_rejects_dot_dot(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "escape.md").write_text("x", encoding="utf-8")
    assert resolve_inside(root / ".." / "escape.md", root) is False


def test_allowed_repo_roots_lists_targets_and_extra(tmp_path: Path):
    factory = tmp_path / "factory"
    (factory / "targets" / "target-b").mkdir(parents=True)
    (factory / "targets" / "target-a").mkdir()
    (factory / "targets" / ".hidden").mkdir()
    (factory / "targets" / "README.md").write_text("not a repo", encoding="utf-8")
    (factory / "examples" / "old").mkdir(parents=True)
    extra = tmp_path / "extra"
    extra.mkdir()
    missing = tmp_path / "missing"

    roots = allowed_repo_roots(factory, os.pathsep.join([str(extra), str(missing)]))

    assert roots == [
        (factory / "targets" / "target-a").resolve(),
        (factory / "targets" / "target-b").resolve(),
        extra.resolve(),
    ]
    assert (factory / "examples" / "old").resolve() not in roots


def test_allowed_repo_roots_without_examples_or_extra(tmp_path: Path):
    assert allowed_repo_roots(tmp_path / "factory", None) == []


def test_allowed_repo_roots_ignores_files_and_expands_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    home = tmp_path / "home"
    (home / "repos" / "one").mkdir(parents=True)
    (home / "repos" / "file.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))

    roots = allowed_repo_roots(tmp_path / "factory", "~/repos")

    assert roots == [(home / "repos").resolve()]
