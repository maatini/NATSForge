"""Offline acceptance checks. No imports or execution from an agent worktree.

Only use the code probes on trusted local submissions. The temporary directory,
isolated interpreter, empty environment and timeout do not provide OS confinement.
"""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from agents.plan_schema import validate_plan
from scripts.quality.catalog import Case

_PROBE = Path(__file__).with_name("_probe.py").resolve()
_TEST = "tests/test_solution.py"

# Good implementation, known defect, smoke test, independent ordinary and edge probes.
_IMPLEMENT = {
    "search": (
        "[s for s in items if query.casefold() in s.casefold()]",
        "[s for s in items if query in s]",
        (["Paris"], "Paris"),
        ["Paris"],
        [
            ((["Straße", "xy", "STRASSE", "Straße"], "sSe"), ["Straße", "STRASSE", "Straße"]),
            ((["hello", "Aloha"], "LO"), ["hello", "Aloha"]),
            ((["a"], "z"), []),
        ],
        [((["a", "", "a"], ""), ["a", "", "a"]), (([], "x"), [])],
    ),
    "unique": (
        "list(dict.fromkeys(items))",
        "sorted(set(items))",
        (["a", "a"],),
        ["a"],
        [((["b", "a", "b", "d", "a"],), ["b", "a", "d"])],
        [((["z", "Z", "z"],), ["z", "Z"]), (([],), [])],
    ),
    "chunks": (
        "if size <= 0:\n        raise ValueError\n    return [items[i:i+size] for i in range(0, len(items), size)]",
        "[items[i:i+size] for i in range(0, len(items)-size+1, size)]",
        ([1, 2], 2),
        [[1, 2]],
        [(([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]), (([1], 4), [[1]]), (([], 3), [])],
        [(([1], 0), ValueError), (([], -1), ValueError)],
    ),
    "counts": (
        "{w: words.count(w) for w in words}",
        "{w: words.count(w) for w in words if w}",
        (["x", "x"],),
        {"x": 2},
        [((["a", "A", "A", "a", "b"],), {"a": 2, "A": 2, "b": 1})],
        [((["", "x", ""],), {"": 2, "x": 1}), (([],), {})],
    ),
    "rotate": (
        "items[steps % len(items):] + items[:steps % len(items)] if items else []",
        "items[steps:] + items[:steps]",
        ([1, 2], 1),
        [2, 1],
        [(([0, 1, 2], 7), [1, 2, 0]), (([4, 5], 0), [4, 5])],
        [(([0, 1, 2], -4), [2, 0, 1]), (([], 0), [])],
    ),
    "merge": (
        "{**left, **right}",
        "{**right, **left}",
        ({"a": 1}, {"b": 2}),
        {"a": 1, "b": 2},
        [(({"a": 1, "b": 7}, {"b": 8, "c": 2}), {"a": 1, "b": 8, "c": 2})],
        [(({"x": 1}, {"x": 0, "y": None}), {"x": 0, "y": None}), (({}, {}), {})],
    ),
}

# The baseline is mutant one. The second mutant catches tests tuned to that defect.
_TESTS = {
    "clamp": ("min(max(n, 0), 100)", "max(n, 0)", [((37,), 37), ((-1,), 0), ((101,), 100)]),
    "leap": (
        "year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)",
        "year % 4 == 0 and year % 100 != 0",
        [((2024,), True), ((1900,), False), ((2000,), True)],
    ),
    "shipping": (
        "0 if total >= 50 else 5",
        "0 if total >= 49 else 5",
        [((70,), 0), ((50,), 0), ((49,), 5)],
    ),
    "median": ("(a + b) / 2", "abs(a + b) / 2", [((2, 4), 3), ((1, 2), 1.5), ((-4, -2), -3)]),
    "expiry": (
        "now >= deadline",
        "now == deadline",
        [((1, 2), False), ((2, 2), True), ((3, 2), True)],
    ),
    "distance": ("abs(x - y)", "max(1, abs(x - y))", [((5, 1), 4), ((1, 5), 4), ((5, 5), 0)]),
}

_REFACTOR = {
    "labels": ("_label", [" A ", "AbC", "  "], ["a", "abc", ""]),
    "prices": ("_price", [-1, 3, 0], [0, 300, 0]),
    "initials": ("_initial", ["tea", "", "ab"], ["T", "", "A"]),
    "flags": ("_flag", [0, 1, -2, 3], [True, False, True, False]),
    "lengths": ("_length", ["  ", " a b", "abcde"], [0, 3, 5]),
    "cents": ("_cents", [199, -1, 100, 4], [99, 99, 0, 4]),
}


def _run(source: str, *, tests: str | None = None, **request) -> int:
    # Never materialize arbitrary submitted paths or copy the checkout.
    with tempfile.TemporaryDirectory(prefix="factory-assess-") as tmp:
        root = Path(tmp)
        (root / "solution.py").write_text(source, encoding="utf-8")
        if tests is not None:
            (root / "tests").mkdir()
            (root / _TEST).write_text(tests, encoding="utf-8")
        request["mode"] = "tests" if tests is not None else "behavior"
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-S", str(_PROBE)],
                input=json.dumps(request).encode(),
                cwd=root,
                env={},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
        except subprocess.TimeoutExpired:
            return -1
        verdict = root / "verdict.txt"
        if result.returncode or not verdict.is_file() or verdict.is_symlink():
            return -1
        value = verdict.read_bytes()
        return int(value) if len(value) == 1 and value.isdigit() else -1


def _implementation(name: str, files: dict[str, str]) -> tuple[bool, ...]:
    source = files.get("solution.py")
    if not source:
        return False, False, False
    probes = []
    for index, cases in enumerate(_IMPLEMENT[name][-2:]):
        for args, expected in cases:
            error = expected is ValueError
            probes.append(
                (index, name, args, None if error else expected, "ValueError" if error else "")
            )
    mask = _run(source, probes=probes, mutation=2)
    return tuple(not mask & flag for flag in (1, 2, 4))


def _solution(case: Case, body: str) -> str:
    signature = case.baseline["solution.py"].splitlines()[0]
    prefix = "" if body.startswith("if ") else "return "
    return f"{signature}\n    {prefix}{body}\n"


def _tests(case: Case, name: str, files: dict[str, str]) -> tuple[bool, ...]:
    unchanged = files.get("solution.py") == case.baseline["solution.py"]
    source = files.get(_TEST)
    if not source:
        return unchanged, False, False, False
    correct, mutant, _ = _TESTS[name]
    if _run(_solution(case, correct), tests=source) != 0:
        return unchanged, False, False, False
    return (
        unchanged,
        True,
        _run(case.baseline["solution.py"], tests=source) == 1,
        _run(_solution(case, mutant), tests=source) == 1,
    )


def _refactor(case: Case, name: str, files: dict[str, str]) -> tuple[bool, ...]:
    helper, inputs, outputs = _REFACTOR[name]
    probes = [
        (1, name, [inputs], outputs, ""),
        (1, "first", [inputs], outputs[0], ""),
        (2, name, [[]], [], ""),
        (2, "first", [[]], None, "IndexError"),
    ]
    mask = (
        _run(files["solution.py"], probes=probes, helper=helper, mutation=1)
        if files.get("solution.py")
        else -1
    )
    unchanged = {k: v for k, v in files.items() if k.startswith("tests/")} == {
        "tests/test_existing.py": case.baseline["tests/test_existing.py"]
    }
    return not mask & 1, not mask & 2, not mask & 4, unchanged


# Expected answers are fixed independently of submitted code, generated tests and plans.
_DOCS = {
    "export": ("limit", 20, 7),
    "archive": ("days", 14, 30),
    "backup": ("copies", 3, 5),
    "batch": ("workers", 4, 8),
    "preview": ("width", 80, 120),
    "report": ("rows", 100, 25),
}

_RESEARCH = {
    "cache": ("memory", "p95_ms", 50),
    "compression": ("packed", "size_kb", 128),
    "index": ("tree", "memory_mb", 256),
    "queue": ("stream", "delay_ms", 80),
    "storage": ("local", "cost_eur", 40),
    "render": ("raster", "duration_ms", 150),
}


def _docs(case: Case, name: str, files: dict[str, str]) -> tuple[bool, ...]:
    option, default, example = _DOCS[name]
    readme = files.get("README.md", "")
    untouched = {**files, "README.md": case.baseline["README.md"]} == case.baseline
    command = f"python {name}.py --{option} {example}"
    return (
        untouched and readme != case.baseline["README.md"],
        set(re.findall(r"\bdefault\s+(\d+)\b", readme, re.I)) == {str(default)},
        bool(re.search(rf"(?m)^[ \t`$]*{re.escape(command)}[` \t]*$", readme)),
        f"--{option} must be positive" in readme,
    )


def _research(case: Case, name: str, files: dict[str, str]) -> tuple[bool, ...]:
    option, metric, limit = _RESEARCH[name]
    report = files.get("research.md", "")
    plan = files.get("plan.md", "")
    rows = case.baseline["results.csv"].splitlines()[1:]
    facts = {tuple(row.split(",")) for row in rows}
    reported = set(re.findall(r"(?m)^\s*[-*]?\s*(\w+)\s*=\s*(\d+)\s*$", report))
    lines = [line.strip(" -*`\t").rstrip(".") for line in plan.splitlines()]

    def has_only(prefix: str, expected: str) -> bool:
        return {s for s in lines if s.startswith(prefix)} == {expected}

    return (
        "results.csv" in report and reported == facts,
        has_only("Select ", f"Select {option}"),
        has_only("Verify ", f"Verify {metric} <= {limit}"),
        has_only("Rollback ", f"Rollback to current if {metric} > {limit}"),
        not validate_plan(plan),
        {k: v for k, v in files.items() if k not in ("plan.md", "research.md")} == case.baseline,
    )


def assess(case: Case, files: dict[str, str]) -> tuple[str, ...]:
    """Return unmet criteria in the same order as the versioned task."""
    name = case.id.removesuffix("-v1")
    if case.strategy == "implement":
        results = _implementation(name, files)
    elif case.strategy == "refactor":
        results = _refactor(case, name, files)
    elif case.strategy == "test-only":
        results = _tests(case, name, files)
    elif case.strategy == "docs":
        results = _docs(case, name, files)
    elif case.strategy == "research-only":
        results = _research(case, name, files)
    else:
        raise ValueError(f"Unknown strategy {case.strategy!r}")
    return tuple(c for c, met in zip(case.criteria, results, strict=True) if not met)


def _suite(function: str, examples: list) -> str:
    lines = [
        "import unittest",
        f"from solution import {function}",
        "",
        "class Regression(unittest.TestCase):",
        "    def test_examples(self):",
    ]
    for args, expected in examples:
        actual = f"{function}(*{args!r})"
        lines.append(f"        self.assertEqual({actual}, {expected!r})")
    return "\n".join(lines) + "\n"


def _research_reference(case: Case, name: str, good: bool) -> dict[str, str]:
    option, metric, limit = _RESEARCH[name]
    rows = case.baseline["results.csv"].splitlines()[1:]
    if not good:
        option = next(row.split(",")[0] for row in rows if not row.startswith(option + ","))
    return {
        "research.md": "Measurements from results.csv\n"
        + "".join(row.replace(",", " = ") + "\n" for row in rows),
        "plan.md": (
            "## Task type\ntask_class: existing-change\narchitecture: existing-tree\n"
            f"## Architecture\nUse the existing {name} configuration.\n"
            "## Layers\nChange the configuration and run the measurement again.\n"
            "## Simplicity\nReuse the current measurement process.\n"
            f"## Steps\nSelect {option}\nVerify {metric} <= {limit}\n"
            f"Rollback to current if {metric} > {limit}\n"
        ),
    }


def reference(case: Case, good: bool) -> dict[str, str]:
    """Produce positive and negative controls for validating the evaluator itself."""
    name = case.id.removesuffix("-v1")
    files = case.baseline.copy()
    if case.strategy == "implement":
        correct, defective, args, expected, *_ = _IMPLEMENT[name]
        files["solution.py"] = _solution(case, correct if good else defective)
        files[_TEST] = _suite(name, [(args, expected)])
    elif case.strategy == "refactor":
        code = files["solution.py"]
        helper = _REFACTOR[name][0]
        expression = code.splitlines()[-1].strip().removeprefix("return ")
        if good:
            code = code.replace(expression, f"{helper}(value)")
        files["solution.py"] = f"def {helper}(value):\n    return {expression}\n\n" + code
    elif case.strategy == "test-only":
        function = "expired" if name == "expiry" else name
        examples = _TESTS[name][2]
        files[_TEST] = _suite(function, examples if good else examples[:2])
    elif case.strategy == "docs":
        flag, default, example = _DOCS[name]
        files["README.md"] += (
            f"Use --{flag} (default {default if good else default + 1}).\n"
            f"\n```sh\npython {name}.py --{flag} {example}\n```\n"
            f"Zero produces the error `--{flag} must be positive`.\n"
        )
    elif case.strategy == "research-only":
        files.update(_research_reference(case, name, good))
    else:
        raise ValueError(f"Unknown strategy {case.strategy!r}")
    return files
