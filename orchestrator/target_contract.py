"""Target test contract read from the source repo's factory.toml.

The contract is frozen once per run from the source `--repo`, never from
the worktree. Without a factory.toml the Python pytest default applies.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestrator.sandbox import CommandResult, SandboxError
from orchestrator.sandbox import run_command as run_sandboxed

CONTRACT_FILE = "factory.toml"

# Windows drive prefix ("C:") and UNC paths ("\\server") never name
# worktree-relative POSIX write roots.
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class _PytestResult(CommandResult):
    observed_tests: frozenset[str] = frozenset()
    missing_modules: frozenset[str] = frozenset()


@dataclass(frozen=True)
class TargetContract:
    command: tuple[str, ...]
    green_exit_codes: tuple[int, ...]
    write_roots: tuple[str, ...]
    tester_red_exit_codes: tuple[int, ...] = ()
    ignored_allow: tuple[str, ...] = ()
    mutable_existing: tuple[str, ...] = ()
    builtin_pytest: bool = False

    def confirms_red(
        self,
        result: CommandResult,
        new_tests: set[str] | None = None,
        planned_modules: Collection[str] = (),
    ) -> bool:
        return not self.red_rejection(
            result, new_tests, planned_modules=planned_modules
        )

    def red_rejection(
        self,
        result: CommandResult,
        new_tests: set[str] | None = None,
        planned_modules: Collection[str] = (),
    ) -> str:
        if not result.completed:
            detail = result.execution_error or (
                "timeout" if result.timed_out else f"process terminated by signal {-result.exit_code}"
            )
            return f"tester test command failed to execute: {detail}"
        code = result.exit_code
        if not self.builtin_pytest:
            excluded = self.tester_red_exit_codes or self.green_exit_codes
            return "tester did not leave failing tests" if code in excluded else ""
        if isinstance(result, _PytestResult) and result.observed_tests and new_tests:
            if code == 1 and result.observed_tests.intersection(new_tests):
                return ""
            if code == 2 and result.observed_tests <= new_tests:
                unplanned = sorted(
                    set(result.missing_modules).difference(planned_modules)
                )
                if not unplanned:
                    return ""
                return (
                    "tester did not leave failing tests (pytest exit 2: "
                    "new test imports unplanned missing module(s): "
                    + ", ".join(unplanned)
                    + ")"
                )
        detail = {
            0: "tests passed",
            1: "no verified failed call in a new test",
            2: "interrupted or no verified missing implementation in a new test",
            3: "internal error",
            4: "invalid invocation or configuration (check pytest addopts)",
            5: "no tests collected",
        }.get(code, "unexpected status")
        return f"tester did not leave failing tests (pytest exit {code}: {detail})"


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
        builtin_pytest=True,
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


def _normalize_mutable_existing(raw: str) -> str:
    value = raw.strip()
    if not value:
        raise _invalid("[tester].mutable_existing must not contain empty paths")
    if "\x00" in value:
        raise _invalid(f"[tester].mutable_existing must not contain NUL: {raw!r}")
    # Backslash values (``..\\evil``, ``a\\b``) are Windows separators, and
    # UNC paths (``\\\\server\\share``) are anchored shares, never relative
    # POSIX files. Reject them before PurePosixPath can read them as names.
    if "\\" in value:
        raise _invalid(
            f"[tester].mutable_existing must be a POSIX path without backslash: {raw!r}"
        )
    if _DRIVE_PREFIX.match(value):
        raise _invalid(f"[tester].mutable_existing must be relative: {raw}")
    if value.endswith("/"):
        raise _invalid(
            f"[tester].mutable_existing must name files, not directories: {raw}"
        )
    path = PurePosixPath(value)
    if path.is_absolute():
        raise _invalid(f"[tester].mutable_existing must be relative: {raw}")
    if ".." in path.parts:
        raise _invalid(f"[tester].mutable_existing must not contain '..': {raw}")
    parts = [part for part in path.parts if part != "."]
    if not parts:
        raise _invalid(f"[tester].mutable_existing must name a file: {raw!r}")
    return PurePosixPath(*parts).as_posix()


def _mutable_existing(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _invalid("[tester].mutable_existing must be a list of strings")
    paths: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _invalid("[tester].mutable_existing must be a list of strings")
        paths.append(_normalize_mutable_existing(item))
    return tuple(paths)


def _validate_mutable_existing(
    contract: TargetContract,
) -> TargetContract:
    """Cross-check mutable_existing against write_roots.

    Every listed file must sit under a tester write root — otherwise the
    tester could not write it anyway, and the entry would look like a
    permission it never grants.
    """
    for rel in contract.mutable_existing:
        if not write_allowed(rel, contract.write_roots):
            raise _invalid(
                f"[tester].mutable_existing entry {rel!r} is not under "
                f"[tester].write_roots {contract.write_roots!r}"
            )
    return contract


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
    contract = TargetContract(
        command=_command_list(gate.get("command")),
        green_exit_codes=greens,
        write_roots=_write_roots(tester.get("write_roots")),
        tester_red_exit_codes=reds,
        ignored_allow=_ignored_allow(gate.get("ignored_allow", [])),
        mutable_existing=_mutable_existing(tester.get("mutable_existing", [])),
    )
    return _validate_mutable_existing(contract)


# Marker file -> (label, suggested test command) for stacks whose test
# runner is never the Python pytest default.
_STACK_MARKERS: tuple[tuple[str, str, str], ...] = (
    ("go.mod", "Go", "go test ./..."),
    ("pom.xml", "Java/Maven", "./mvnw test or mvn test"),
    ("build.gradle", "Java/Gradle", "./gradlew test or gradle test"),
    ("build.gradle.kts", "Java/Gradle", "./gradlew test or gradle test"),
    ("package.json", "Node.js", "npm test"),
    ("Cargo.toml", "Rust", "cargo test"),
)

# Ticket mentions -> label. Weaker than marker files: the ticket is a
# hint about intent, never proof of the target stack.
_TICKET_STACKS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bgolang\b|\bgo\.mod\b|\bgo\s+test\b|(?<![A-Za-z0-9_])Go(?![A-Za-z0-9_])"),
        "Go",
    ),
    (re.compile(r"\bjava\b|\bmaven\b|\bgradle\b|\bspring\s+boot\b", re.IGNORECASE), "Java"),
    (re.compile(r"\bnode\.?js\b|\bnpm\b|\btypescript\b", re.IGNORECASE), "Node.js"),
    (re.compile(r"\brand\b|\bcargo\b", re.IGNORECASE), "Rust"),
)


# --- deterministic triage (strategy layer 1) ---------------------------


@dataclass(frozen=True)
class TriageDecision:
    outcome: str  # "run" | "reject" | "needs_human"
    reason_code: str | None  # None when outcome == "run"
    reason: str  # human-readable, English
    suggested_strategy: str | None  # "implement" for a runnable run
    warnings: tuple[str, ...] = ()


def triage(repo: Path, ticket_text: str = "") -> TriageDecision:
    """Deterministic preflight decision for one ticket/repo pair.

    This is the triage mapping of :func:`preflight`: the same checks in
    the same order, with the first four outcomes as hard rejects and the
    last two (empty repo, ticket stack hint) promoted to a human
    decision. It never suggests ``docs`` or ``research-only``; those
    arrive via the operator hint or the planner.
    """
    repo = Path(repo)
    if not repo.is_dir():
        return TriageDecision(
            "reject", "repo_missing", f"repository does not exist: {repo}", None
        )
    if (repo / CONTRACT_FILE).is_file():
        try:
            contract = load_contract(repo)
        except ContractError as exc:
            return TriageDecision("reject", "invalid_contract", str(exc), None)
        if _gate_binary_missing(repo, contract.command):
            return TriageDecision(
                "reject",
                "gate_binary_missing",
                f"gate command {contract.command[0]!r} from factory.toml "
                "was not found; fix the command or install the tool",
                None,
            )
        return TriageDecision("run", None, "", "implement")

    found = [
        (name, label, hint)
        for name, label, hint in _STACK_MARKERS
        if (repo / name).is_file()
    ]
    if found:
        markers = ", ".join(name for name, _label, _hint in found)
        _name, label, hint = found[0]
        return TriageDecision(
            "reject",
            "missing_contract",
            f"found stack marker(s) {markers} ({label}) but no factory.toml: "
            "without one the Python pytest default applies, not "
            f"{hint}. Create factory.toml declaring the {label} test "
            "command under [gate] and the tester write roots under [tester].",
            None,
        )

    warnings: list[str] = []
    try:
        entries = [entry for entry in repo.iterdir() if entry.name != ".git"]
    except OSError:
        entries = []
    if not entries:
        warnings.append(
            "repository is empty and has no factory.toml; "
            "the Python pytest default applies"
        )
    for pattern, label in _TICKET_STACKS:
        if pattern.search(ticket_text or ""):
            warnings.append(
                f"ticket mentions {label} but the repository has no "
                "factory.toml; the Python pytest default applies unless "
                "the target declares its test command"
            )
    if warnings:
        first = warnings[0]
        code = "empty_repo" if not entries else "stack_mismatch_hint"
        return TriageDecision("needs_human", code, first, "implement", tuple(warnings))
    return TriageDecision("run", None, "", "implement")


def _gate_binary_missing(repo: Path, command: Sequence[str]) -> bool:
    if not command:
        return False
    program = command[0]
    if "/" in program:
        candidate = Path(program) if Path(program).is_absolute() else repo / program
        return not candidate.is_file()
    return shutil.which(program) is None


def preflight(repo: Path, ticket_text: str = "") -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Fail-fast target checks before any agent spends a turn.

    Returns ``(errors, warnings)``. Errors are unambiguous mismatches
    that must block the run: an invalid ``factory.toml``, a non-Python
    stack marker without ``factory.toml`` (the pytest default would
    silently test the wrong thing), a gate binary that does not exist,
    or a missing repository. Warnings are hints that still allow the
    start: an empty repository or a ticket naming a non-Python stack,
    each time without a ``factory.toml`` declaring the real test
    command.
    """
    repo = Path(repo)
    if not repo.is_dir():
        return (f"repository does not exist: {repo}",), ()
    if (repo / CONTRACT_FILE).is_file():
        try:
            contract = load_contract(repo)
        except ContractError as exc:
            return (str(exc),), ()
        if _gate_binary_missing(repo, contract.command):
            return (
                (
                    f"gate command {contract.command[0]!r} from factory.toml "
                    "was not found; fix the command or install the tool",
                ),
                (),
            )
        return (), ()
    found = [
        (name, label, hint)
        for name, label, hint in _STACK_MARKERS
        if (repo / name).is_file()
    ]
    if found:
        markers = ", ".join(name for name, _label, _hint in found)
        _name, label, hint = found[0]
        return (
            (
                f"found stack marker(s) {markers} ({label}) but no factory.toml: "
                "without one the Python pytest default applies, not "
                f"{hint}. Create factory.toml declaring the {label} test "
                "command under [gate] and the tester write roots under [tester].",
            ),
            (),
        )
    warnings: list[str] = []
    try:
        entries = [entry for entry in repo.iterdir() if entry.name != ".git"]
    except OSError:
        entries = []
    if not entries:
        warnings.append(
            "repository is empty and has no factory.toml; "
            "the Python pytest default applies"
        )
    for pattern, label in _TICKET_STACKS:
        if pattern.search(ticket_text or ""):
            warnings.append(
                f"ticket mentions {label} but the repository has no "
                "factory.toml; the Python pytest default applies unless "
                "the target declares its test command"
            )
    return (), tuple(warnings)


def run_command(
    worktree: Path,
    command: Sequence[str],
    timeout: int | None = None,
    sandbox_mode: str | None = None,
) -> CommandResult:
    try:
        return run_sandboxed(worktree, command, timeout=timeout, sandbox_mode=sandbox_mode)
    except SandboxError as exc:
        return CommandResult(1, execution_error=str(exc))


def _observed_report(
    data: bytes, invocation: str, code: int
) -> tuple[frozenset[str], frozenset[str]]:
    try:
        report = json.loads(data)
    except (ValueError, RecursionError):
        return frozenset(), frozenset()
    if (
        not isinstance(report, dict)
        or report.get("invocation") != invocation
        or report.get("exit") != code
        or report.get("other_error") is not False
    ):
        return frozenset(), frozenset()
    errors = report.get("collection_errors")
    if code == 1 and errors == 0 and report.get("interrupt") == "":
        paths = report.get("failed_calls")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            return frozenset(), frozenset()
        return frozenset(paths), frozenset()
    if (
        code == 2
        and report.get("interrupt") == "collection"
        and isinstance(errors, int)
    ):
        paths = report.get("missing_imports")
        entries = report.get("missing_modules", [])
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            return frozenset(), frozenset()
        if not isinstance(entries, list):
            return frozenset(), frozenset()
        observed_modules: set[str] = set()
        observed_paths = set(paths)
        for entry in entries:
            if not isinstance(entry, dict):
                return frozenset(), frozenset()
            test = entry.get("test")
            module = entry.get("module")
            if not isinstance(test, str) or not isinstance(module, str):
                return frozenset(), frozenset()
            observed_paths.add(test)
            observed_modules.add(module)
        if errors != len(paths) + len(entries) or errors <= 0:
            return frozenset(), frozenset()
        return frozenset(observed_paths), frozenset(observed_modules)
    return frozenset(), frozenset()


def run_tester_command(
    worktree: Path,
    contract: TargetContract,
    timeout: int | None = None,
    sandbox_mode: str | None = None,
) -> CommandResult:
    """Run the built-in pytest with a fresh report outside the changeset."""
    if not contract.builtin_pytest:
        return run_command(worktree, contract.command, timeout, sandbox_mode)
    invocation = secrets.token_hex(16)
    try:
        hook = Path(__file__).with_name("_pytest_hook.py").read_text(encoding="utf-8")
        command = [contract.command[0], "-c", hook, *contract.command[3:], invocation]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            with path.open("w+b") as report:
                result = run_sandboxed(
                    worktree, command, timeout=timeout, sandbox_mode=sandbox_mode, report_file=path
                )
                if not result.completed or result.exit_code not in (1, 2):
                    return result
                observed, missing_modules = _observed_report(
                    report.read(1_048_576), invocation, result.exit_code
                )
    except (SandboxError, OSError) as exc:
        return CommandResult(1, execution_error=str(exc))
    return _PytestResult(
        result.exit_code,
        result.output,
        observed_tests=observed,
        missing_modules=missing_modules,
    )


def is_green(exit_code: int, green_exit_codes: Sequence[int]) -> bool:
    return exit_code in green_exit_codes


def gate_is_green(
    command: Sequence[str], result: CommandResult, green_exit_codes: Sequence[int]
) -> bool:
    """The gate and refactor baseline require collected tests, unlike tester RED."""
    if not result.completed:
        return False
    if result.exit_code == 5 and any("pytest" in part for part in command):
        return False
    return is_green(result.exit_code, green_exit_codes)


def write_allowed(rel_posix: str, write_roots: Sequence[str]) -> bool:
    if "." in write_roots:
        return True
    for root in write_roots:
        if rel_posix == root or rel_posix.startswith(root + "/"):
            return True
    return False


def test_command_flags(contract: TargetContract) -> list[str]:
    flags: list[str] = []
    for part in contract.command:
        if part.startswith("-"):
            flags.append(f"--test-command={part}")
        else:
            flags.extend(["--test-command", part])
    return flags


def gate_cli_flags(contract: TargetContract) -> list[str]:
    flags = test_command_flags(contract)
    for code in contract.green_exit_codes:
        flags.extend(["--green-exit", str(code)])
    for pattern in contract.ignored_allow:
        flags.extend(["--ignored-allow", pattern])
    return flags


def tester_cli_flags(contract: TargetContract) -> list[str]:
    flags: list[str] = []
    for root in contract.write_roots:
        flags.extend(["--write-root", root])
    for rel in contract.mutable_existing:
        flags.extend(["--mutable-existing", rel])
    return flags
