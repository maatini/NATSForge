"""Offline checks for the optional New project environment."""

import json
import shlex
import tomllib
from pathlib import Path

import pytest

from monitor.run_types import RunRequestError
from monitor.scaffolding import TARGET_STACKS, scaffold_target_repo
from orchestrator.target_contract import load_contract


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("stack", TARGET_STACKS)
def test_none_preserves_existing_scaffold(tmp_path: Path, stack: str):
    default = scaffold_target_repo(tmp_path / "old", "sample", stack)
    explicit = scaffold_target_repo(
        tmp_path / "new", "sample", stack, environment="none"
    )
    assert _files(explicit) == _files(default)
    assert not {"mise.toml", "DEVELOPMENT.md"} & _files(default).keys()


@pytest.mark.parametrize(
    ("stack", "tools"),
    [
        ("python", {"python", "uv"}),
        ("go", {"go"}),
        ("node", {"node"}),
        ("java", {"java", "maven"}),
        ("rust", {"rust"}),
    ],
)
def test_mise_tasks_follow_target_contract(tmp_path: Path, stack: str, tools: set[str]):
    target = scaffold_target_repo(tmp_path, "sample", stack, environment="mise")
    config = tomllib.loads((target / "mise.toml").read_text())
    assert set(config) == {"tools", "tasks", "min_version"}
    assert config["tools"].keys() == tools
    assert all(v and v != "latest" for v in config["tools"].values())
    contract = load_contract(target)
    command = shlex.split(config["tasks"]["test"]["run"])
    if stack == "python":
        assert contract.builtin_pytest and not (target / "factory.toml").exists()
        assert command[:2] == ["uv", "run"]
        assert {"--isolated", "--no-project"} <= set(command)
        assert any(p.startswith("pytest==") for p in command)
        assert command[-4:] == ["python", *contract.command[1:]]
    else:
        assert tuple(command) == contract.command
    if stack == "node":
        # Node 24 no longer accepts `node --test tests/`.
        scripts = json.loads((target / "package.json").read_text())["scripts"]
        assert "tests/**/" in scripts["test"]
    guide = (target / "DEVELOPMENT.md").read_text()
    for text in (
        "MISE_CEILING_PATHS",
        "mise trust mise.toml",
        "mise install",
        "mise run test",
    ):
        assert text in guide
    assert str(tmp_path) not in guide
    assert not (target / ".venv").exists()


@pytest.mark.parametrize("value", ["devbox", "", "mise; echo bad", "../mise"])
def test_reject_environment_before_creating_directory(tmp_path: Path, value: str):
    with pytest.raises(RunRequestError, match="environment"):
        scaffold_target_repo(tmp_path, "sample", environment=value)
    assert not (tmp_path / "targets").exists()


def test_mise_does_not_extend_existing_target(tmp_path: Path):
    target = tmp_path / "targets/sample"
    target.mkdir(parents=True)
    outside = tmp_path / "outside"
    (target / "mise.toml").symlink_to(outside)
    with pytest.raises(RunRequestError, match="already exists"):
        scaffold_target_repo(tmp_path, "sample", environment="mise")
    assert not outside.exists()
    assert list(target.iterdir()) == [target / "mise.toml"]
