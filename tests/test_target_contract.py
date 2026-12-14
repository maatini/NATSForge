"""Target test contract: factory.toml parsing, command run, write roots."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from orchestrator.sandbox import CommandResult
from orchestrator.target_contract import (
    ContractError,
    TargetContract,
    _normalize_write_root,
    gate_cli_flags,
    gate_is_green,
    is_green,
    load_contract,
    preflight,
    run_command,
    write_allowed,
)
from orchestrator.target_contract import (
    tester_cli_flags as write_root_flags,
)


def test_absent_file_is_python_default(tmp_path: Path):
    contract = load_contract(tmp_path)
    assert contract.command[1:] == ("-m", "pytest", "-q")
    assert "python" in Path(contract.command[0]).name
    assert contract.write_roots == ("tests",)


def test_python_default_gate_greens_are_zero_only(tmp_path: Path):
    assert load_contract(tmp_path).green_exit_codes == (0,)


def test_python_default_tester_red_includes_five(tmp_path: Path):
    contract = load_contract(tmp_path)
    assert contract.tester_red_exit_codes == (0, 5)


def test_valid_toml_go_shape(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["go", "test", "./..."]\n'
        'green_exit_codes = [0]\n\n[tester]\nwrite_roots = ["."]\n'
    )
    contract = load_contract(tmp_path)
    assert contract.command == ("go", "test", "./...")
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == (".",)


def test_missing_green_exit_codes_defaults_to_zero(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    assert load_contract(tmp_path).green_exit_codes == (0,)


def test_trailing_slash_write_root_normalizes(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests/"]\n'
    )
    assert load_contract(tmp_path).write_roots == ("tests",)


def test_invalid_toml_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text("[[[")
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_command_as_string_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = "go test"\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_empty_command_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = []\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_empty_green_exit_codes_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\ngreen_exit_codes = []\n\n'
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_dotdot_write_root_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["../x"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_absolute_write_root_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["/tmp"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


@pytest.mark.parametrize(
    "write_root",
    [r"..\evil", r"C:\tmp", r"C:/tmp", r"\\server\share", r"a\b"],
)
def test_windows_style_write_root_raises(tmp_path: Path, write_root: str):
    (tmp_path / "factory.toml").write_text(
        f"[gate]\ncommand = [\"true\"]\n\n[tester]\nwrite_roots = ['{write_root}']\n"
    )
    with pytest.raises(ContractError, match=r"\[tester\]\.write_roots"):
        load_contract(tmp_path)


def test_nul_write_root_raises():
    with pytest.raises(ContractError, match=r"\[tester\]\.write_roots"):
        _normalize_write_root("tests\x00evil")


@pytest.mark.parametrize(
    ("write_root", "expected"),
    [(".", "."), ("tests", "tests"), ("src/test", "src/test"), ("tests/", "tests")],
)
def test_posix_write_roots_stay_valid(tmp_path: Path, write_root: str, expected: str):
    (tmp_path / "factory.toml").write_text(
        f"[gate]\ncommand = [\"true\"]\n\n[tester]\nwrite_roots = ['{write_root}']\n"
    )
    assert load_contract(tmp_path).write_roots == (expected,)


def test_write_allowed_prefix_and_dot():
    assert write_allowed("tests/test_utils.py", ("tests",)) is True
    assert write_allowed("utils.py", ("tests",)) is False
    assert write_allowed("add_test.go", (".",)) is True
    assert write_allowed("add_test.go", ("internal",)) is False
    assert write_allowed("internal/x_test.go", ("internal",)) is True


def test_run_command_missing_binary_is_127(tmp_path: Path):
    result = run_command(tmp_path, ["natsforge-no-such-bin"], sandbox_mode="process")
    assert result.exit_code == 127
    assert result.execution_error == "command not found: natsforge-no-such-bin"
    assert not result.timed_out


def test_run_command_and_is_green_with_script(tmp_path: Path):
    script = tmp_path / "c.py"
    script.write_text("import sys; raise SystemExit(int(sys.argv[1]))\n")
    green = run_command(tmp_path, [sys.executable, str(script), "0"], sandbox_mode="process")
    red = run_command(tmp_path, [sys.executable, str(script), "1"], sandbox_mode="process")
    assert is_green(green.exit_code, (0,)) is True
    assert is_green(red.exit_code, (0,)) is False
    assert is_green(5, (0, 5)) is True
    assert is_green(5, (0,)) is False


@pytest.mark.parametrize("exit_code", [0, 1, 2, 3, 4, 5, 9, 124, 127])
def test_python_default_needs_current_evidence(tmp_path: Path, exit_code):
    contract = load_contract(tmp_path)
    result = CommandResult(exit_code, "FAILED tests/test_new.py::test_new\nImportError: cannot import name 'add'")
    assert not contract.confirms_red(result)
    assert gate_is_green(contract.command, CommandResult(exit_code), (0, 5)) is (exit_code == 0)


@pytest.mark.parametrize(
    "source,exit_code,red",
    [
        ("def test_ok(): assert True", 0, False),
        ("def test_wrong(): assert 1 == 2", 1, True),
        ("def test_fixture(missing_fixture): pass", 1, False),
        ("import pytest\ndef test_stop(): pytest.exit('stop', returncode=1)", 1, False),
        ("from utils import add\ndef test_new(): assert add(2, 3) == 5", 2, True),
        ("from utils import add\ndef test_new(): pass", 2, False),
        ("import missing_dependency", 2, False),
        ("from missing_dependency import add\ndef test_new(): assert add(1)", 2, False),
        ("from os import add\ndef test_new(): assert add(1)", 2, False),
        ("from broken import add\ndef test_new(): assert add(1)", 2, False),
        ("def test_invalid(:", 2, False),
        ("raise KeyboardInterrupt", 2, False),
        ("", 5, False),
    ],
)
def test_python_default_classifies_real_pytest(tmp_path, source, exit_code, red):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "utils.py").touch()
    (tmp_path / "broken.py").write_text("from utils import add\n")
    (tmp_path / "tests/test_new.py").write_text(source + "\n")
    contract = load_contract(tmp_path)
    result = run_tester_command(tmp_path, contract, sandbox_mode="process")
    assert result.exit_code == exit_code, result.output
    assert contract.confirms_red(result, {"tests/test_new.py"}) is red, result.output
    assert not contract.confirms_red(result, {"tests/test_other.py"})


def test_greenfield_missing_new_module_needs_planned_allowlist(tmp_path):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_new.py").write_text(
        "from pomodoro.timer import PomodoroTimer\n"
        "def test_new(): assert PomodoroTimer()\n"
    )
    contract = load_contract(tmp_path)
    result = run_tester_command(tmp_path, contract, sandbox_mode="process")
    assert result.exit_code == 2, result.output
    new = {"tests/test_new.py"}
    assert not contract.confirms_red(result, new)
    assert not contract.confirms_red(result, new, planned_modules={"pomodoro.app"})
    assert contract.confirms_red(result, new, planned_modules={"pomodoro.timer"})


def test_greenfield_multiple_new_modules_must_all_be_planned(tmp_path):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_timer.py").write_text(
        "from pomodoro.timer import PomodoroTimer\n"
        "def test_timer(): assert PomodoroTimer()\n"
    )
    (tmp_path / "tests/test_app.py").write_text(
        "from pomodoro.app import create_app\n"
        "def test_app(): assert create_app()\n"
    )
    contract = load_contract(tmp_path)
    result = run_tester_command(tmp_path, contract, sandbox_mode="process")
    assert result.exit_code == 2, result.output
    new = {"tests/test_timer.py", "tests/test_app.py"}
    assert contract.confirms_red(
        result, new, planned_modules={"pomodoro.timer", "pomodoro.app"}
    )
    assert not contract.confirms_red(
        result, new, planned_modules={"pomodoro.timer"}
    )


def test_greenfield_mixed_planned_and_unplanned_errors_reject(tmp_path):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_timer.py").write_text(
        "from pomodoro.timer import PomodoroTimer\n"
        "def test_timer(): assert PomodoroTimer()\n"
    )
    (tmp_path / "tests/test_dep.py").write_text(
        "from missing_dependency import add\n"
        "def test_dep(): assert add(1)\n"
    )
    contract = load_contract(tmp_path)
    result = run_tester_command(tmp_path, contract, sandbox_mode="process")
    assert result.exit_code == 2, result.output
    new = {"tests/test_timer.py", "tests/test_dep.py"}
    assert not contract.confirms_red(
        result, new, planned_modules={"pomodoro.timer"}
    )


def test_greenfield_missing_module_must_be_in_new_tests(tmp_path):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_old.py").write_text(
        "from pomodoro.timer import PomodoroTimer\n"
        "def test_old(): assert PomodoroTimer()\n"
    )
    contract = load_contract(tmp_path)
    result = run_tester_command(tmp_path, contract, sandbox_mode="process")
    assert result.exit_code == 2, result.output
    assert not contract.confirms_red(
        result,
        {"tests/test_new.py"},
        planned_modules={"pomodoro.timer"},
    )


def test_mixed_collection_errors_and_previous_reports_do_not_count(tmp_path):
    from orchestrator.target_contract import run_tester_command

    (tmp_path / "tests").mkdir()
    (tmp_path / "utils.py").touch()
    (tmp_path / "tests/test_new.py").write_text("from utils import add\ndef test_new(): assert add(1)")
    contract = load_contract(tmp_path)
    new = {"tests/test_new.py"}
    assert contract.confirms_red(run_tester_command(tmp_path, contract), new)
    (tmp_path / "tests/test_old.py").write_text("import missing_dependency")
    result = run_tester_command(tmp_path, contract)
    assert result.exit_code == 2
    assert not contract.confirms_red(result, new)
    (tmp_path / "conftest.py").write_text("import os; os._exit(2)")
    result = run_tester_command(tmp_path, contract)
    assert result.exit_code == 2
    assert not contract.confirms_red(result, new)


def test_explicit_pytest_command_keeps_its_own_exit_policy(tmp_path):
    (tmp_path / "factory.toml").write_text(_factory_toml(json.dumps(load_contract(tmp_path).command)))
    contract = load_contract(tmp_path)
    assert contract.confirms_red(CommandResult(4))


@pytest.mark.parametrize(("exit_code", "output"), [(124, "timeout"), (127, "command not found")])
def test_custom_contract_uses_completed_exit_and_ignores_output(tmp_path: Path, exit_code, output):
    command = [sys.executable, "-c", f"print({output!r}); raise SystemExit({exit_code})"]
    (tmp_path / "factory.toml").write_text(
        f'[gate]\ncommand = {json.dumps(command)}\ngreen_exit_codes = [0, {exit_code}]\n'
        '[tester]\nwrite_roots = ["tests"]\ntester_red_exit_codes = [0, 7]\n'
    )
    contract = load_contract(tmp_path)
    result = run_command(tmp_path, contract.command, sandbox_mode="process")
    assert result.exit_code == exit_code
    assert result.output.rstrip() == output
    assert result.execution_error is None
    assert not result.timed_out
    assert contract.confirms_red(result)
    assert not contract.confirms_red(CommandResult(7))
    assert gate_is_green(contract.command, result, contract.green_exit_codes)
    failed = CommandResult(exit_code, execution_error=output)
    assert not contract.confirms_red(failed)
    assert not gate_is_green(contract.command, failed, contract.green_exit_codes)


def test_custom_contract_defaults_to_excluding_green_exits(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["tool"]\ngreen_exit_codes = [0, 7]\n'
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    contract = load_contract(tmp_path)
    assert not contract.confirms_red(CommandResult(7))
    assert contract.confirms_red(CommandResult(1))


def test_mutable_existing_parses_and_flags(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["go", "test", "./..."]\n\n[tester]\n'
        'write_roots = ["."]\n'
        'mutable_existing = ["internal/server/server_test.go"]\n'
    )
    contract = load_contract(tmp_path)
    assert contract.mutable_existing == ("internal/server/server_test.go",)
    assert write_root_flags(contract) == [
        "--write-root",
        ".",
        "--mutable-existing",
        "internal/server/server_test.go",
    ]


def test_mutable_existing_defaults_to_empty(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    assert load_contract(tmp_path).mutable_existing == ()


def test_mutable_existing_outside_write_roots_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests"]\n'
        'mutable_existing = ["src/test_utils.py"]\n'
    )
    with pytest.raises(ContractError, match=r"mutable_existing.*not under"):
        load_contract(tmp_path)


@pytest.mark.parametrize(
    "mutable",
    ["../evil.py", "/abs.py", "tests/", r"a\b.py", "C:/evil.py", ""],
)
def test_invalid_mutable_existing_raises(tmp_path: Path, mutable: str):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["."]\n'
        f"mutable_existing = ['{mutable}']\n"
    )
    with pytest.raises(ContractError, match=r"mutable_existing"):
        load_contract(tmp_path)


def test_mutable_existing_as_string_raises(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\n\n[tester]\nwrite_roots = ["tests"]\n'
        'mutable_existing = "tests/test_utils.py"\n'
    )
    with pytest.raises(ContractError, match=r"\[tester\]\.mutable_existing"):
        load_contract(tmp_path)


def test_cli_flag_helpers():
    contract = TargetContract(("go", "test"), (0,), (".",))
    assert gate_cli_flags(contract) == [
        "--test-command",
        "go",
        "--test-command",
        "test",
        "--green-exit",
        "0",
    ]
    assert write_root_flags(contract) == ["--write-root", "."]


def test_gate_flags_keep_dash_leading_parts():
    contract = TargetContract((sys.executable, "-m", "pytest", "-q"), (0,), ("tests",))
    flags = gate_cli_flags(contract)
    assert "--test-command=-m" in flags
    assert "--test-command=-q" in flags
    assert flags[-2:] == ["--green-exit", "0"]


def test_ignored_allow_parses(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\nignored_allow = ["target/", "*.class"]\n\n'
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    assert load_contract(tmp_path).ignored_allow == ("target/", "*.class")


def test_python_default_ignored_allow_is_empty(tmp_path: Path):
    assert load_contract(tmp_path).ignored_allow == ()


@pytest.mark.parametrize("pattern", ["/abs", "../x", "a/../b", "/", "x\x00y"])
def test_ignored_allow_rejects_unsafe_pattern(tmp_path: Path, pattern: str):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["true"]\nignored_allow = ["' + pattern + '"]\n\n'
        '[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


@pytest.mark.parametrize("value", [["ok", 3], "target/", [["target/"]]])
def test_ignored_allow_rejects_non_strings(tmp_path: Path, value: object):
    import json as _json

    (tmp_path / "factory.toml").write_text(
        "[gate]\ncommand = [\"true\"]\nignored_allow = "
        + _json.dumps(value)
        + '\n\n[tester]\nwrite_roots = ["tests"]\n'
    )
    with pytest.raises(ContractError, match="invalid factory.toml"):
        load_contract(tmp_path)


def test_gate_cli_flags_include_ignored_allow():
    contract = TargetContract(("true",), (0,), ("tests",), (), ("target/", "*.class"))
    flags = gate_cli_flags(contract)
    assert flags[-4:] == ["--ignored-allow", "target/", "--ignored-allow", "*.class"]


def test_example_invaders_go_contract(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        '[gate]\ncommand = ["go", "test", "./..."]\ngreen_exit_codes = [0]\n\n'
        '[tester]\nwrite_roots = ["."]\n'
    )
    contract = load_contract(tmp_path)
    assert contract.command == ("go", "test", "./...")
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == (".",)


def _factory_toml(command_toml: str) -> str:
    return f'[gate]\ncommand = {command_toml}\n\n[tester]\nwrite_roots = ["."]\n'


def test_preflight_go_marker_without_factory_toml_is_error(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/x\n")
    errors, warnings = preflight(tmp_path)
    assert errors
    assert "factory.toml" in errors[0]
    assert "go.mod" in errors[0]
    assert warnings == ()


def test_preflight_maven_marker_without_factory_toml_is_error(tmp_path: Path):
    (tmp_path / "pom.xml").write_text("<project/>\n")
    errors, _warnings = preflight(tmp_path)
    assert errors
    assert "pom.xml" in errors[0]


def test_preflight_invalid_factory_toml_is_error(tmp_path: Path):
    (tmp_path / "factory.toml").write_text("[[[")
    errors, warnings = preflight(tmp_path)
    assert errors
    assert "factory.toml" in errors[0]
    assert warnings == ()


def test_preflight_missing_gate_binary_is_error(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(
        _factory_toml('["definitely-missing-gate-binary-xyz", "test"]')
    )
    errors, _warnings = preflight(tmp_path)
    assert errors
    assert "definitely-missing-gate-binary-xyz" in errors[0]


def test_preflight_missing_repo_is_error(tmp_path: Path):
    errors, _warnings = preflight(tmp_path / "nope")
    assert errors
    assert "does not exist" in errors[0]


def test_preflight_empty_repo_without_factory_toml_warns(tmp_path: Path):
    errors, warnings = preflight(tmp_path)
    assert errors == ()
    assert warnings
    assert "empty" in warnings[0]


def test_preflight_go_ticket_without_factory_toml_warns(tmp_path: Path):
    (tmp_path / "README.md").write_text("demo\n")
    errors, warnings = preflight(
        tmp_path, "# Space Invaders\nImplementierung mit Go + HTMX\n"
    )
    assert errors == ()
    assert any("Go" in warning for warning in warnings)


def test_preflight_python_repo_without_factory_toml_is_clean(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    errors, warnings = preflight(tmp_path, "# Python ticket\n")
    assert errors == ()
    assert warnings == ()


def test_preflight_marker_with_valid_factory_toml_is_clean(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/x\n")
    (tmp_path / "factory.toml").write_text(
        _factory_toml(f'["{sys.executable}", "-m", "pytest", "-q"]')
    )
    errors, warnings = preflight(tmp_path, "# Go ticket\n")
    assert errors == ()
    assert warnings == ()


def test_preflight_relative_gate_command_checks_repo_file(tmp_path: Path):
    (tmp_path / "factory.toml").write_text(_factory_toml('["./mvnw", "test"]'))
    errors, _warnings = preflight(tmp_path)
    assert errors
    (tmp_path / "mvnw").write_text("#!/bin/sh\n")
    errors, warnings = preflight(tmp_path)
    assert errors == ()
    assert warnings == ()


@pytest.mark.parametrize("aborted", [CommandResult(-15), CommandResult(124, timed_out=True)])
def test_aborted_result_cannot_count_as_red_or_green(tmp_path, aborted):
    contract = load_contract(tmp_path)
    assert not contract.confirms_red(aborted)
    assert not gate_is_green(contract.command, aborted, (aborted.exit_code,))
