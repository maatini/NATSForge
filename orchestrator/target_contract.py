"""Target test contract read from the source repo's factory.toml.

The contract is frozen once per run from the source `--repo`, never from
the worktree. Without a factory.toml the Python pytest default applies.
"""

from __future__ import annotations

import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

CONTRACT_FILE = "factory.toml"

# Windows drive prefix ("C:") and UNC paths ("\\server") never name
# worktree-relative POSIX write roots.
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class TargetContract:
    command: tuple[str, ...]
    green_exit_codes: tuple[int, ...]
    write_roots: tuple[str, ...]
    tester_red_exit_codes: tuple[int, ...] = ()
    ignored_allow: tuple[str, ...] = ()


class ContractError(ValueError):
    """factory.toml is present but invalid."""


def _invalid(detail: str) -> ContractError:
    return ContractError(f"invalid factory.toml: {detail}")


def _python_default() -> TargetContract:
    return TargetContract(
        command=(sys.executable, "-m", "pytest", "-q"),
        green_exit_codes=(0,),
        write_roots=("tests",),
        tester_red_exit_codes=(0, 5),
    )


def _command_list(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _invalid("[gate].command must be a list of strings")
    if not value:
        raise _invalid("[gate].command must not be empty")
    parts: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise _invalid("[gate].command must be a list of non-empty strings")
        parts.append(item)
    return tuple(parts)


def _green_codes(value: object) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise _invalid("[gate].green_exit_codes must be a list of integers")
    if not value:
        raise _invalid("[gate].green_exit_codes must not be empty")
    codes: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            raise _invalid("[gate].green_exit_codes must be a list of integers")
        codes.append(item)
    return tuple(codes)


def _normalize_write_root(raw: str) -> str:
    value = raw.strip()
    if not value:
        raise _invalid("[tester].write_roots must not contain empty paths")
    if "\x00" in value:
        raise _invalid(f"[tester].write_roots must not contain NUL: {raw!r}")
    # Backslash values (``..\evil``, ``a\b``) are Windows separators, and
    # UNC paths (``\\server\share``) are anchored shares, never relative
    # POSIX roots. Reject them before PurePosixPath can read them as names.
    if "\\" in value:
        raise _invalid(
            f"[tester].write_roots must be a POSIX path without backslash: {raw!r}"
        )
    if _DRIVE_PREFIX.match(value):
        raise _invalid(f"[tester].write_roots must be relative: {raw}")
    if value != "." and value.endswith("/"):
        value = value[:-1]
    path = PurePosixPath(value)
    if path.is_absolute():
        raise _invalid(f"[tester].write_roots must be relative: {raw}")
    if ".." in path.parts:
        raise _invalid(f"[tester].write_roots must not contain '..': {raw}")
    parts = [part for part in path.parts if part != "."]
    if not parts:
        return "."
    return PurePosixPath(*parts).as_posix()


def _write_roots(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _invalid("[tester].write_roots must be a list of strings")
    if not value:
        raise _invalid("[tester].write_roots must not be empty")
    roots: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _invalid("[tester].write_roots must be a list of strings")
        roots.append(_normalize_write_root(item))
    return tuple(roots)


def _ignored_allow(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _invalid("[gate].ignored_allow must be a list of strings")
    patterns: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _invalid("[gate].ignored_allow must be a list of strings")
        pattern = item.strip()
        if not pattern:
            raise _invalid("[gate].ignored_allow must not contain empty patterns")
        if "\x00" in pattern:
            raise _invalid(f"[gate].ignored_allow must not contain NUL: {item!r}")
        if pattern.startswith("/"):
            raise _invalid(f"[gate].ignored_allow must be relative: {item}")
        bare = pattern[:-1] if pattern.endswith("/") else pattern
        if ".." in PurePosixPath(bare).parts:
            raise _invalid(f"[gate].ignored_allow must not contain '..': {item}")
        patterns.append(pattern)
    return tuple(patterns)


def load_contract(repo: Path) -> TargetContract:
    path = Path(repo) / CONTRACT_FILE
    if not path.is_file():
        return _python_default()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise _invalid(str(exc)) from exc
    gate = data.get("gate")
    if not isinstance(gate, dict):
        raise _invalid("[gate] section is required")
    tester = data.get("tester")
    if not isinstance(tester, dict):
        raise _invalid("[tester] section is required")
    greens = _green_codes(gate.get("green_exit_codes", [0]))
    if "tester_red_exit_codes" in tester:
        reds = _green_codes(tester.get("tester_red_exit_codes"))
    elif "tester_red_exit_codes" in gate:
        reds = _green_codes(gate.get("tester_red_exit_codes"))
    else:
        reds = greens
    return TargetContract(
        command=_command_list(gate.get("command")),
        green_exit_codes=greens,
        write_roots=_write_roots(tester.get("write_roots")),
        tester_red_exit_codes=reds,
        ignored_allow=_ignored_allow(gate.get("ignored_allow", [])),
    )


def run_command(
    worktree: Path,
    command: Sequence[str],
    timeout: int | None = None,
    sandbox_mode: str | None = None,
) -> tuple[int, str]:
    from orchestrator.sandbox import run_command as _sandboxed

    return _sandboxed(worktree, command, timeout=timeout, sandbox_mode=sandbox_mode)


def is_green(exit_code: int, green_exit_codes: Sequence[int]) -> bool:
    return exit_code in green_exit_codes


def write_allowed(rel_posix: str, write_roots: Sequence[str]) -> bool:
    if "." in write_roots:
        return True
    for root in write_roots:
        if rel_posix == root or rel_posix.startswith(root + "/"):
            return True
    return False


def gate_cli_flags(contract: TargetContract) -> list[str]:
    flags: list[str] = []
    for part in contract.command:
        if part.startswith("-"):
            flags.append(f"--test-command={part}")
        else:
            flags.extend(["--test-command", part])
    for code in contract.green_exit_codes:
        flags.extend(["--green-exit", str(code)])
    for pattern in contract.ignored_allow:
        flags.extend(["--ignored-allow", pattern])
    return flags


def tester_cli_flags(contract: TargetContract) -> list[str]:
    flags: list[str] = []
    for root in contract.write_roots:
        flags.extend(["--write-root", root])
    return flags
