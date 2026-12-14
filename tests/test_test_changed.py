"""Selective fast test runner: import graph and fallbacks."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import test_changed as selector


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    _write(root, "agents/__init__.py")
    _write(root, "agents/foo.py", "VALUE = 1\n")
    _write(root, "agents/harness.py", "from agents import foo\n")
    _write(root, "orchestrator/__init__.py")
    _write(root, "orchestrator/other.py", "VALUE = 2\n")
    _write(root, "monitor/__init__.py")
    _write(root, "monitor/routes/__init__.py")
    _write(root, "monitor/routes/tasks.py", "VALUE = 3\n")
    _write(root, "monitor/app.py", "from monitor.routes import tasks\n")
    _write(root, "tests/conftest.py")
    _write(root, "tests/fakes/__init__.py")
    _write(root, "tests/test_a.py", "from agents.harness import foo\n")
    _write(root, "tests/test_importer.py", "from tests.test_a import foo\n")
    _write(root, "tests/test_m.py", "from monitor.app import tasks\n")
    _write(root, "tests/test_other.py", "from orchestrator.other import VALUE\n")
    _write(root, "tests/test_docs_hardening.py")
    _write(root, "tests/test_seed.py")
    _write(root, "tests/test_benchmarks.py")
    _write(root, "tests/test_orchestrator.py")
    return root


def test_module_name_handles_packages_and_inits():
    assert selector.module_name("agents/foo.py") == "agents.foo"
    assert selector.module_name("agents/__init__.py") == "agents"
    assert selector.module_name("README.md") is None


def test_select_tests_follows_transitive_imports(tmp_path: Path):
    root = _project(tmp_path)
    assert selector.select_tests(["agents/foo.py"], root=root) == ["tests/test_a.py"]
    assert selector.select_tests(["agents/harness.py"], root=root) == ["tests/test_a.py"]


def test_select_tests_follows_monitor_route_and_template_changes(tmp_path: Path):
    root = _project(tmp_path)
    assert selector.select_tests(["monitor/routes/tasks.py"], root=root) == ["tests/test_m.py"]
    assert selector.select_tests(["monitor/templates/partials/x.html"], root=root) == [
        "tests/test_m.py"
    ]


def test_select_tests_includes_changed_test_and_importers(tmp_path: Path):
    root = _project(tmp_path)
    assert selector.select_tests(["tests/test_a.py"], root=root) == [
        "tests/test_a.py",
        "tests/test_importer.py",
    ]


def test_select_tests_docs_use_documentation_tests(tmp_path: Path):
    root = _project(tmp_path)
    assert selector.select_tests(["README.md"], root=root) == [
        "tests/test_docs_hardening.py",
        "tests/test_orchestrator.py",
        "tests/test_seed.py",
    ]
    assert selector.select_tests(["docs/MONITOR.md"], root=root) == [
        "tests/test_docs_hardening.py",
        "tests/test_orchestrator.py",
        "tests/test_seed.py",
    ]
    assert selector.select_tests(["plan.md"], root=root) == [
        "tests/test_docs_hardening.py",
        "tests/test_orchestrator.py",
        "tests/test_seed.py",
    ]
    assert selector.select_tests(["benchmarks/lite-v1.json"], root=root) == [
        "tests/test_benchmarks.py"
    ]


def test_select_tests_shared_files_and_unknown_fall_back_to_all(tmp_path: Path):
    root = _project(tmp_path)
    all_tests = sorted(
        path.relative_to(root).as_posix() for path in (root / "tests").glob("test_*.py")
    )
    assert selector.select_tests(["tests/conftest.py"], root=root) == all_tests
    assert selector.select_tests(["tests/fakes/x.py"], root=root) == all_tests
    assert selector.select_tests(["unknown/file.bin"], root=root) == all_tests
    assert selector.select_tests(["agents/foo.py", "unknown/file.bin"], root=root) == all_tests
    assert selector.select_tests([], root=root) == []


def test_select_tests_config_files_force_full_suite(tmp_path: Path):
    root = _project(tmp_path)
    all_tests = sorted(
        path.relative_to(root).as_posix() for path in (root / "tests").glob("test_*.py")
    )
    for name in ("mise.toml", "pyproject.toml", "pytest.ini", "requirements.txt"):
        assert selector.select_tests([name], root=root) == all_tests


def test_git_changed_paths_includes_tracked_and_untracked(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=root, check=True)
    _write(root, "tracked.py", "x = 1\n")
    subprocess.run(["git", "add", "tracked.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    _write(root, "tracked.py", "x = 2\n")
    _write(root, "new.py", "y = 1\n")
    assert selector.git_changed_paths(root) == ["new.py", "tracked.py"]


def test_main_all_list_prints_full_fast_suite(tmp_path: Path, capsys):
    root = _project(tmp_path)
    assert selector.main(["--all", "--list"], root=root) == 0
    out = capsys.readouterr().out
    assert "tests/test_a.py" in out
    assert "tests/test_m.py" in out
