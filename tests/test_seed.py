"""Unsolved Python sample target writer (mise run seed)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from monitor.scaffolding import seed_sample_target, write_sample_target

ROOT = Path(__file__).resolve().parents[1]

SAMPLE_GITIGNORE = "__pycache__/\n*.py[cod]\n.pytest_cache/\n"
SAMPLE_PYTEST_INI = "[pytest]\npythonpath = .\ntestpaths = tests\n"
SAMPLE_TESTS_INIT = "# Sample target tests. The builder adds test_utils.py.\n"
SAMPLE_UTILS = (
    '"""Sample target module. The sample ticket asks the builder to add add(a, b)."""\n'
)


def test_write_sample_target_matches_unsolved_starter(tmp_path: Path):
    dest = write_sample_target(tmp_path / "t")
    assert dest == tmp_path / "t"
    assert (dest / ".gitignore").read_text() == SAMPLE_GITIGNORE
    assert (dest / "pytest.ini").read_text() == SAMPLE_PYTEST_INI
    assert (dest / "tests" / "__init__.py").read_text() == SAMPLE_TESTS_INIT
    assert (dest / "utils.py").read_text() == SAMPLE_UTILS
    assert not (dest / "factory.toml").exists()


def test_write_sample_target_does_not_overwrite(tmp_path: Path):
    dest = tmp_path / "t"
    dest.mkdir()
    (dest / "utils.py").write_text("def add(a, b):\n    return a + b\n")
    write_sample_target(dest)
    assert (dest / "utils.py").read_text() == "def add(a, b):\n    return a + b\n"


def test_seed_sample_target_uses_targets_target(tmp_path: Path):
    factory = tmp_path / "factory"
    path = seed_sample_target(factory)
    assert path == factory / "targets" / "target"
    assert (path / "utils.py").is_file()


def test_git_does_not_track_target_trees():
    result = subprocess.run(
        ["git", "ls-files", "--", "examples/"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    files = [line for line in result.stdout.splitlines() if line.strip()]
    assert files, "ticket markdown must stay versioned under examples/"
    nested = [path for path in files if "/" in path.removeprefix("examples/")]
    assert nested == [], f"generated target trees must not be tracked: {nested}"


def test_readme_fake_run_uses_targets_target():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "--repo targets/target" in readme
    assert "--repo examples/target" not in readme
