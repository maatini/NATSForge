"""Plan-derived allowlist for planned new Python modules."""

from pathlib import Path

from orchestrator.plan_modules import planned_new_modules


def test_extracts_backticked_and_fenced_paths(tmp_path: Path):
    plan = (
        "Create `pomodoro/timer.py` and `./pomodoro/__init__.py`.\n"
        "```text\n"
        "pomodoro/app.py\n"
        "docs/guide.md\n"
        "```\n"
    )
    assert planned_new_modules(plan, tmp_path) == frozenset(
        {"pomodoro.timer", "pomodoro", "pomodoro.app"}
    )


def test_existing_files_and_excluded_roots_are_skipped(tmp_path: Path):
    (tmp_path / "pomodoro").mkdir()
    (tmp_path / "pomodoro/timer.py").write_text("")
    plan = "`pomodoro/timer.py` `pomodoro/app.py` `tests/test_timer.py`"
    assert planned_new_modules(
        plan, tmp_path, excluded_roots=("tests",)
    ) == frozenset({"pomodoro.app"})


def test_unsafe_and_non_python_paths_are_ignored(tmp_path: Path):
    plan = (
        "`../escape.py` `/abs/path.py` `my-pkg/mod.py` "
        "`pomodoro/timer.txt` `pomodoro/timer.py`"
    )
    assert planned_new_modules(plan, tmp_path) == frozenset({"pomodoro.timer"})


def test_duplicate_paths_collapse(tmp_path: Path):
    plan = "`pomodoro/timer.py` `pomodoro/timer.py` `./pomodoro/timer.py`"
    assert planned_new_modules(plan, tmp_path) == frozenset({"pomodoro.timer"})
