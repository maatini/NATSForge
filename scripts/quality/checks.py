"""Offline acceptance checks. No imports or execution from an agent worktree.

Only use the code probes on trusted local submissions. The temporary directory,
isolated interpreter, empty environment and timeout do not provide OS confinement.
"""

import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from agents.plan_schema import validate_plan
from scripts.quality.catalog import Case
from scripts.quality.examples import (
    ADDITIONAL,
    DOCS,
    IMPLEMENT,
    REFACTOR,
    TEST,
    TESTS,
    defects,
    reference,
    research_data,
    solution,
    variations,
)

__all__ = ["Unchecked", "assess", "defects", "reference"]

_PROBE = Path(__file__).with_name("_probe.py").resolve()


class Unchecked(Exception):
    """No trustworthy probe verdict is available."""


def _run(
    source: str,
    *,
    tests: str | list[str] | None = None,
    client: str | None = None,
    failures: dict | None = None,
    **request,
) -> int:
    # Never materialize arbitrary submitted paths or copy the checkout.
    with tempfile.TemporaryDirectory(prefix="factory-assess-") as tmp:
        root = Path(tmp)
        (root / "solution.py").write_text(source, encoding="utf-8")
        if client is not None:
            (root / "client.py").write_text(client, encoding="utf-8")
        mode = "behavior"
        if tests is not None:
            (root / "tests").mkdir()
            if isinstance(tests, str):
                mode = "tests"
                (root / TEST).write_text(tests, encoding="utf-8")
            else:
                mode = "pytest"
                for index, content in enumerate(tests):
                    (root / f"tests/test_{index}.py").write_text(
                        content, encoding="utf-8"
                    )
        request["mode"] = mode
        flags = ["-I", "-B"]
        if mode != "pytest":
            flags.append("-S")  # Standard library only for this mode.
        try:
            result = subprocess.run(
                [sys.executable, *flags, str(_PROBE)],
                input=json.dumps(request).encode(),
                cwd=root,
                env={},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
        except subprocess.TimeoutExpired as exc:
            raise Unchecked("probe timeout") from exc
        verdict = root / "verdict.txt"
        if result.returncode or not verdict.is_file() or verdict.is_symlink():
            raise Unchecked("probe exited without a verdict")
        value = verdict.read_bytes()
        if len(value) != 1 or not value.isdigit():
            raise Unchecked("invalid probe verdict")
        if failures is not None and (root / "examples.json").is_file():
            indices = json.loads((root / "examples.json").read_bytes())
            for criterion, index in indices.items():
                failures[int(criterion)] = request["probes"][index][2]
        return int(value)


def _regression_tests(files: dict[str, str]) -> str | list[str] | None:
    sources = [
        content
        for path, content in sorted(files.items())
        if re.fullmatch(r"tests/(?:\w+/)*(?:test_\w+|\w+_test)\.py", path)
    ]
    if not sources:
        return None
    # Reuse the standard-library runner for pure unittest modules. Keep pytest's
    # own discovery, assertion rewriting and parameterization for function tests.
    if len(sources) == 1:
        try:
            tree = ast.parse(sources[0])
        except SyntaxError:
            return None
        if "unittest.TestCase" in sources[0] and not any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test")
            for node in tree.body
        ):
            return sources[0]
    return sources


def _implementation(
    case: Case, files: dict[str, str], counterexamples: dict | None
) -> tuple[bool, ...]:
    name = case.name
    correct, ordinary, edge, normal_cases, edge_cases = IMPLEMENT[name]
    probes = []
    for index, cases in enumerate((normal_cases, edge_cases)):
        for args, expected in cases:
            error = expected is ValueError
            probes.append(
                (
                    index,
                    name,
                    args,
                    None if error else expected,
                    "ValueError" if error else "",
                )
            )
    for index, args, expected in variations(name):
        error = expected is ValueError
        probes.append(
            (
                index,
                name,
                args,
                None if error else expected,
                "ValueError" if error else "",
            )
        )
    # First failure per criterion is the shortest JSON input in the fixed set.
    probes.sort(key=lambda p: len(json.dumps(p[2], ensure_ascii=False)))
    source = files.get("solution.py")
    failures = {}
    mask = _run(source, probes=probes, mutation=2, failures=failures) if source else 7
    if counterexamples is not None:
        counterexamples.update({case.criteria[i]: args for i, args in failures.items()})
    behavior = tuple(not mask & flag for flag in (1, 2, 4))
    tests = _regression_tests(files)
    if tests is None or _run(solution(case, correct), tests=tests) != 0:
        return *behavior, False, False
    mutants = [ordinary, edge, *ADDITIONAL[name].values()]
    detected = any(_run(solution(case, body), tests=tests) == 1 for body in mutants)
    submitted_passes = bool(source) and _run(source, tests=tests) == 0
    return *behavior, submitted_passes, detected


def _tests(case: Case, files: dict[str, str]) -> tuple[bool, ...]:
    unchanged = {
        path: value for path, value in files.items() if path != TEST
    } == case.baseline
    source = files.get(TEST)
    correct, mutants, _ = TESTS[case.name]
    if not source or _run(solution(case, correct), tests=source) != 0:
        return unchanged, *(False for _ in case.criteria[1:])
    variants = [
        case.baseline["solution.py"],
        *(solution(case, body) for body in mutants),
    ]
    return unchanged, True, *(_run(body, tests=source) == 1 for body in variants)


def _refactor(case: Case, files: dict[str, str]) -> tuple[bool, ...]:
    name = case.name
    helper, inputs, outputs = REFACTOR[name]
    probes = [
        (1, name, [inputs], outputs, ""),
        (1, name, {"values": inputs}, outputs, ""),
        (1, "first", {"values": inputs}, outputs[0], ""),
        (1, name, [inputs[::-1]], outputs[::-1], ""),
        (1, name, [inputs[:2] * 2], outputs[:2] * 2, ""),
        (2, name, [[]], [], ""),
        (2, "first", [[]], None, "IndexError"),
    ]
    for value, expected in zip(inputs, outputs, strict=True):
        probes.extend(
            [
                (1, "first", [[value, inputs[0]]], expected, ""),
                (1, name, [[value]], [expected], ""),
            ]
        )
    mask = (
        _run(files["solution.py"], probes=probes, helper=helper, mutation=1)
        if files.get("solution.py")
        else 7
    )
    unchanged = {k: v for k, v in files.items() if k.startswith("tests/")} == {
        "tests/test_existing.py": case.baseline["tests/test_existing.py"]
    }
    return not mask & 1, not mask & 2, not mask & 4, unchanged


def _docs(case: Case, files: dict[str, str]) -> tuple[bool, ...]:
    option, default, example = DOCS[case.name]
    readme = files.get("README.md", "")
    untouched = {**files, "README.md": case.baseline["README.md"]} == case.baseline
    command = f"python {case.name}.py --{option} {example}"
    lines = [
        line.replace("`", "").replace("**", "").strip()
        for line in readme.splitlines()
        if line.strip() and not line.strip().startswith("```")
    ]
    values = re.findall(
        r"\bdefaults?\b\s*(?:(?:is|to|value(?: is)?)\s*)?[:=]?\s*([+-]?\d+(?:\.\d+)?)",
        "\n".join(lines),
        re.I,
    )
    contradictory = re.compile(
        r"\b(?:not|never|incorrect|wrong|invalid default)\b", re.I
    )
    correct_default = False
    error = f"--{option} must be positive"
    zero_errors = []
    for i, line in enumerate(lines):
        if re.search(rf"\bdefault\s+{default}\b", line, re.I):
            context = line if "--" in line or not i else lines[i - 1] + " " + line
            flags = set(re.findall(r"--[\w-]+", context))
            if flags == {f"--{option}"} and not contradictory.search(context):
                correct_default = True
        if re.search(r"\b(?:zero|0)\b", line, re.I):
            if error not in line and i + 1 < len(lines) and error in lines[i + 1]:
                line += " " + lines[i + 1]
            if (
                re.search(
                    r"\b(?:error|raises?|fails?|prints?|produces?|allowed|accepted|valid|succeeds?)\b",
                    line,
                    re.I,
                )
                or error in line
            ):
                zero_errors.append(line)
    return (
        untouched and readme != case.baseline["README.md"],
        correct_default and set(values) == {str(default)},
        bool(re.search(rf"(?m)^[ \t`$]*{re.escape(command)}[` \t]*$", readme)),
        bool(zero_errors)
        and all(
            re.search(rf"{re.escape(error)}[.!\"'’” )]*$", line)
            and set(re.findall(r"--[\w-]+", line)) == {f"--{option}"}
            and not contradictory.search(line)
            for line in zero_errors
        ),
    )


def _research(case: Case, files: dict[str, str]) -> tuple[bool, ...]:
    metric, limit, data, option = research_data(case)
    report = files.get("research.md", "").replace("`", "")
    plan = files.get("plan.md", "")
    sources = set(re.findall(r"[\w./-]+\.csv\b", report, re.I))
    reported = set(
        re.findall(r"(?m)^[ \t]*[-*]?[ \t]*(\w+)[ \t]*=[ \t]*(\d+)[ \t]*$", report)
    )
    facts = {(key, str(value)) for key, value in data.items()}
    lines = [line.strip(" -*`\t").rstrip(".") for line in plan.splitlines()]
    notes = [line.strip(" -*`\t").rstrip(".") for line in report.splitlines()]

    def has_only(prefix: str, expected: str) -> bool:
        matches = {s for s in lines + notes if re.match(rf"{prefix}\b", s, re.I)}
        return expected in lines and matches == {expected}

    return (
        sources == {"results.csv"} and reported == facts,
        has_only("Select", f"Select {option}"),
        has_only("Verify", f"Verify {metric} <= {limit}"),
        has_only("Rollback", f"Rollback to current if {metric} > {limit}"),
        not validate_plan(plan),
        {k: v for k, v in files.items() if k not in ("plan.md", "research.md")}
        == case.baseline,
    )


def assess(
    case: Case, files: dict[str, str], *, counterexamples: dict | None = None
) -> tuple[str, ...]:
    """Return unmet criteria in the same order as the versioned task."""
    checks = {
        "implement": lambda c, f: _implementation(c, f, counterexamples),
        "refactor": _refactor,
        "test-only": _tests,
        "docs": _docs,
        "research-only": _research,
    }
    if case.strategy not in checks:
        raise ValueError(f"Unknown strategy {case.strategy!r}")
    results = checks[case.strategy](case, files)
    return tuple(c for c, met in zip(case.criteria, results, strict=True) if not met)
