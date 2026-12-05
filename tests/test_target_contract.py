"""Target test contract: factory.toml parsing, command run, write roots."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from orchestrator.target_contract import (
    ContractError,
    TargetContract,
    gate_cli_flags,
    is_green,
    load_contract,
    run_command,
    tester_cli_flags as write_root_flags,
    write_allowed,
)


def test_absent_file_is_python_default(tmp_path: Path):
    contract = load_contract(tmp_path)
    assert contract.command[1:] == ("-m", "pytest", "-q")
    assert "python" in Path(contract.command[0]).name
    assert contract.green_exit_codes == (0, 5)
    assert contract.write_roots == ("tests",)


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


def test_write_allowed_prefix_and_dot():
    assert write_allowed("tests/test_utils.py", ("tests",)) is True
    assert write_allowed("utils.py", ("tests",)) is False
    assert write_allowed("add_test.go", (".",)) is True
    assert write_allowed("add_test.go", ("internal",)) is False
    assert write_allowed("internal/x_test.go", ("internal",)) is True


def test_run_command_missing_binary_is_127(tmp_path: Path):
    code, output = run_command(tmp_path, ["natsforge-no-such-bin"])
    assert code == 127
    assert "command not found: natsforge-no-such-bin" in output


def test_run_command_and_is_green_with_script(tmp_path: Path):
    script = tmp_path / "c.py"
    script.write_text("import sys; raise SystemExit(int(sys.argv[1]))\n")
    code0, _ = run_command(tmp_path, [sys.executable, str(script), "0"])
    code1, _ = run_command(tmp_path, [sys.executable, str(script), "1"])
    assert is_green(code0, (0,)) is True
    assert is_green(code1, (0,)) is False
    assert is_green(5, (0, 5)) is True
    assert is_green(5, (0,)) is False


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
    contract = TargetContract((sys.executable, "-m", "pytest", "-q"), (0, 5), ("tests",))
    flags = gate_cli_flags(contract)
    assert "--test-command=-m" in flags
    assert "--test-command=-q" in flags
    assert flags[-4:] == ["--green-exit", "0", "--green-exit", "5"]


def test_example_target_go_contract():
    contract = load_contract(Path("examples/target-go"))
    assert contract.command == ("go", "test", "./...")
    assert contract.green_exit_codes == (0,)
    assert contract.write_roots == (".",)
