"""Small, visible development probes. Never use these as a blind benchmark."""

import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.quality.catalog import Case
from scripts.quality.checks import Unchecked, _run
from scripts.quality.examples import DOCS
from scripts.quality.review_cases import MERGE

# One focused edge probe per implementation. The index refers to the proposed
# contract, not the combined v4 criterion. All values are fixed by the operator.
_EDGES = {
    "search": (1, [["Straße", "SS", "Straße"], ""], ["Straße", "SS", "Straße"], ""),
    "unique": (1, [["Data", "DATA", "Data"]], ["Data", "DATA"], ""),
    "chunks": (1, [[8, 9], -7], None, "ValueError"),
    "counts": (1, [["", "z", ""]], {"": 2, "z": 1}, ""),
    "rotate": (1, [[11, 12, 13], -1], [13, 11, 12], ""),
    "merge": (1, [{"a": 11}, {"a": False}], {"a": False}, ""),
}


def _status(passed: bool) -> str:
    return "VERIFIED" if passed else "FAILED"


def _docs(case: Case, files: dict[str, str]) -> dict[str, str]:
    option, _, value = DOCS[case.name]
    script = f"{case.name}.py"
    command = f"python {script} --{option} {value}"
    if files[script] != case.baseline[script]:
        raise Unchecked("CLI changed, not a documentation-only control")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / script).write_bytes(case.baseline[script].encode())
        # Never execute text from README or a ticket.
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-S", script, f"--{option}", str(value)],
                env={},
                cwd=tmp,
                capture_output=True,
                timeout=5,
            )
        except subprocess.TimeoutExpired as exc:
            raise Unchecked("CLI timeout") from exc
        if result.returncode or result.stdout.strip() != str(value).encode():
            raise Unchecked("broken CLI fixture")
    lines = [line.strip(" `$\t") for line in files["README.md"].splitlines()]
    return {"example": _status(command in lines)}


def observe(case: Case, files: dict[str, str]) -> dict[str, str]:
    """Check only built-in synthetic fixtures, never an arbitrary submission."""
    if case not in MERGE:
        raise ValueError("unsupported scenario")
    if case.strategy == "docs":
        return _docs(case, files)
    if case.strategy == "implement":
        index, args, expected, error = _EDGES[case.name]
        key = f"behavior-2-{index}"
        probes = [(0, case.name, args, expected, error)]
    else:
        key = "empty"
        probes = [(0, case.name, [[]], [], ""), (0, "first", [[]], None, "IndexError")]
    mask = _run(files["solution.py"], probes=probes, mutation=1)
    if mask not in range(4):
        raise Unchecked("scenario did not complete")
    checks = {key: _status(not mask & 1)}
    if case.strategy == "implement":
        checks["immutable"] = _status(not mask & 2)
    return checks
