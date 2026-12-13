"""Fixed values, defect models and synthetic controls kept outside exported inputs."""

from scripts.quality.catalog import Case

TEST = "tests/test_solution.py"

# Correct body, ordinary defect, edge defect, ordinary examples, edge examples.
IMPLEMENT = {
    "search": (
        "[s for s in items if query.casefold() in s.casefold()]",
        "[s for s in items if query.lower() in s.casefold()]",
        "[s for s in items if query and query.casefold() in s.casefold()]",
        [
            ((["SS"], "ß"), ["SS"]),
            ((["a b", "ab"], " "), ["a b"]),
            (
                (["Straße", "xy", "STRASSE", "Straße"], "sSe"),
                ["Straße", "STRASSE", "Straße"],
            ),
            ((["hello", "Aloha"], "LO"), ["hello", "Aloha"]),
            ((["a"], "z"), []),
            (([], "x"), []),
        ],
        [((["a", "", "a"], ""), ["a", "", "a"]), (([], ""), [])],
    ),
    "unique": (
        "list(dict.fromkeys(items))",
        "sorted(set(items))",
        "list({s.casefold(): s for s in items}.values())",
        [
            ((["b", "a", "b", "d", "a"],), ["b", "a", "d"]),
            ((["", "", "x"],), ["", "x"]),
        ],
        [((["z", "Z", "z"],), ["z", "Z"]), (([],), [])],
    ),
    "chunks": (
        "if size <= 0:\n        raise ValueError\n    return [items[i:i+size] for i in range(0, len(items), size)]",
        "if size <= 0:\n        raise ValueError\n    return [items[i:i+size] for i in range(0, len(items)-size+1, size)]",
        "[items[i:i+size] for i in range(0, len(items), size)]",
        [
            (([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]),
            (([1], 4), [[1]]),
            (([1, 2], 1), [[1], [2]]),
            (([1, 2], 2), [[1, 2]]),
            (([], 3), []),
        ],
        [
            (([1], 0), ValueError),
            (([], 0), ValueError),
            (([1], -1), ValueError),
            (([], -1), ValueError),
        ],
    ),
    "counts": (
        "{w: words.count(w) for w in words}",
        "{w: 1 for w in words}",
        "{w: words.count(w) for w in words if w}",
        [
            ((["a", "A", "A", "a", "b"],), {"a": 2, "A": 2, "b": 1}),
            ((["ß", "SS"],), {"ß": 1, "SS": 1}),
        ],
        [((["", "x", ""],), {"": 2, "x": 1}), (([],), {})],
    ),
    "rotate": (
        "items[steps % len(items):] + items[:steps % len(items)] if items else []",
        "items[steps:] + items[:steps]",
        "items[abs(steps) % len(items):] + items[:abs(steps) % len(items)] if items else []",
        [(([0, 1, 2], 7), [1, 2, 0]), (([4, 5], 0), [4, 5]), (([1], 1), [1])],
        [(([0, 1, 2], -4), [2, 0, 1]), (([], 0), []), (([], -2), [])],
    ),
    "merge": (
        "{**left, **right}",
        "{**right, **left}",
        "{k: v for k, v in {**left, **right}.items() if v}",
        [(({"a": 1, "b": 7}, {"b": 8, "c": 2}), {"a": 1, "b": 8, "c": 2})],
        [
            (({"x": 1}, {"x": 0, "y": None}), {"x": 0, "y": None}),
            (({}, {}), {}),
            (({"k": False}, {}), {"k": False}),
            (({}, {"s": ""}), {"s": ""}),
        ],
    ),
}

# More plausible defects an implementation test can detect.
ADDITIONAL = {
    "search": {
        "trimmed-items": "[s for s in items if query.casefold() in s.strip().casefold()]",
        "trimmed-query": "[s for s in items if query.strip().casefold() in s.casefold()]",
        "item-lower": "[s for s in items if query.casefold() in s.lower()]",
        "case-sensitive": "[s for s in items if query in s]",
        "whole-string": "[s for s in items if query.casefold() == s.casefold()]",
        "deduplicated": "list(dict.fromkeys(s for s in items if query.casefold() in s.casefold()))",
        "reordered": "[s for s in reversed(items) if query.casefold() in s.casefold()]",
    },
    "unique": {"duplicates": "list(items)"},
    "chunks": {
        "nonpositive": "[] if size <= 0 else [items[i:i+size] for i in range(0, len(items), size)]"
    },
    "counts": {"case-folded": "{w.lower(): words.count(w) for w in words}"},
    "rotate": {"right": "items[-steps:] + items[:-steps]"},
    "merge": {"aliased": "left if not right else {**left, **right}"},
}

# The first mutant is the original baseline. Examples correspond to individual
# defect classes, in the same order as the criteria in the ticket catalog.
TESTS = {
    "clamp": (
        "min(max(n, 0), 100)",
        [
            "max(n, 0)",
            "100 if n >= 100 else 0",
            "1 if n == 0 else min(max(n, 0), 100)",
            "99 if n == 100 else min(max(n, 0), 100)",
        ],
        [((-1,), 0), ((101,), 100), ((37,), 37), ((0,), 0), ((100,), 100)],
    ),
    "leap": (
        "year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)",
        [
            "year % 4 == 0 and year % 100 != 0",
            "year % 400 == 0",
            "year % 100 != 0 or year % 400 == 0",
        ],
        [((1900,), False), ((2000,), True), ((2024,), True), ((2023,), False)],
    ),
    "shipping": (
        "0 if total >= 50 else 5",
        ["0", "0 if total == 50 else 5"],
        [((50,), 0), ((49,), 5), ((70,), 0)],
    ),
    "median": (
        "(a + b) / 2",
        ["abs(a + b) / 2", "(a+b) / 2 if (a+b) % 2 or a+b <= 0 else 0"],
        [((1, 2), 1.5), ((-4, -2), -3), ((2, 4), 3)],
    ),
    "expiry": (
        "now >= deadline",
        ["now == deadline", "True"],
        [((2, 2), True), ((3, 2), True), ((1, 2), False)],
    ),
    "distance": (
        "abs(x - y)",
        ["max(1, abs(x - y))", "y - x"],
        [((1, 5), 4), ((5, 5), 0), ((5, 1), 4)],
    ),
}

REFACTOR = {
    "labels": ("_label", [" A ", "AbC", "  ", "Äß", ""], ["a", "abc", "", "äß", ""]),
    "prices": ("_price", [-1, 3, 0, 1.25], [0, 300, 0, 125.0]),
    "initials": ("_initial", ["tea", "", "ab", "ßa"], ["T", "", "A", "SS"]),
    "flags": ("_flag", [0, 1, -2, 3, -5], [True, False, True, False, False]),
    "lengths": ("_length", ["  ", " a b", "abcde", "", " Ä "], [0, 3, 5, 0, 1]),
    "cents": ("_cents", [199, -1, 100, 4, 0, -238], [99, 99, 0, 4, 0, 62]),
}

DOCS = {
    "export": ("limit", 20, 7),
    "archive": ("days", 14, 30),
    "backup": ("copies", 3, 5),
    "batch": ("workers", 4, 8),
    "preview": ("width", 80, 120),
    "report": ("rows", 100, 25),
}

LIMITS = {
    "cache": 50,
    "compression": 128,
    "index": 256,
    "queue": 80,
    "storage": 40,
    "render": 150,
}


def research_data(case: Case) -> tuple[str, int, dict[str, int], str]:
    header, *rows = case.baseline["results.csv"].splitlines()
    metric = header.split(",")[1]
    limit = LIMITS[case.name]
    data = {key: int(n) for key, n in (row.split(",") for row in rows)}
    (feasible,) = (key for key, value in data.items() if value <= limit)
    return metric, limit, data, feasible


def solution(case: Case, body: str) -> str:
    signature = case.baseline["solution.py"].splitlines()[0]
    prefix = "" if body.startswith("if ") else "return "
    return f"{signature}\n    {prefix}{body}\n"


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


def _research_reference(case: Case, good: bool) -> dict[str, str]:
    metric, limit, data, option = research_data(case)
    if not good:
        option = next(key for key in data if key != option)
    return {
        "research.md": "Measurements from results.csv\n"
        + "".join(f"{key} = {value}\n" for key, value in data.items()),
        "plan.md": (
            "## Task type\ntask_class: existing-change\narchitecture: existing-tree\n"
            f"## Architecture\nUse the existing {case.name} configuration.\n"
            "## Layers\nChange the configuration and run the measurement again.\n"
            "## Simplicity\nReuse the current measurement process.\n"
            f"## Steps\nSelect {option}\nVerify {metric} <= {limit}\n"
            f"Rollback to current if {metric} > {limit}\n"
        ),
    }


def reference(case: Case, good: bool) -> dict[str, str]:
    """Produce positive and negative controls for validating the evaluator itself."""
    name = case.name
    files = case.baseline.copy()
    if case.strategy == "implement":
        correct, defective, _, examples, _ = IMPLEMENT[name]
        files["solution.py"] = solution(case, correct if good else defective)
        files[TEST] = _suite(name, examples)
    elif case.strategy == "refactor":
        code = files["solution.py"]
        helper = REFACTOR[name][0]
        expression = code.splitlines()[-1].strip().removeprefix("return ")
        if good:
            code = code.replace(expression, f"{helper}(value)")
        files["solution.py"] = (
            f"def {helper}(value):\n    return {expression}\n\n" + code
        )
    elif case.strategy == "test-only":
        function = "expired" if name == "expiry" else name
        examples = TESTS[name][2]
        files[TEST] = _suite(
            function, examples if good else examples[:1] + examples[2:]
        )
    elif case.strategy == "docs":
        flag, default, example = DOCS[name]
        files["README.md"] += (
            f"Use --{flag} (default {default if good else default + 1}).\n"
            f"\n```sh\npython {name}.py --{flag} {example}\n```\n"
            f"Zero produces the error `--{flag} must be positive`.\n"
        )
    elif case.strategy == "research-only":
        files.update(_research_reference(case, good))
    else:
        raise ValueError(f"Unknown strategy {case.strategy!r}")
    return files


def _implementation_defects(case: Case, files: dict):
    name = case.name
    _, ordinary, edge, *_ = IMPLEMENT[name]
    yield "ordinary", 0, files | {"solution.py": solution(case, ordinary)}
    yield "boundary", 1, files | {"solution.py": solution(case, edge)}
    for label, body in ADDITIONAL[name].items():
        yield (
            label,
            int(label in ("aliased", "nonpositive")),
            files | {"solution.py": solution(case, body)},
        )
    first = case.baseline["solution.py"].split("(")[1].split(")")[0].split(",")[0]
    source = files["solution.py"].replace("\n    return ", "\n    result = ")
    source += f"    {first}.clear()\n    return result\n"
    yield "mutated-input", 2, files | {"solution.py": source}
    yield "missing-tests", 3, {"solution.py": files["solution.py"]}
    yield "wrong-reference", 3, files | {TEST: files[TEST] + "        self.fail()\n"}
    yield (
        "ineffective-test",
        4,
        files | {TEST: _suite(name, []).replace("self):", "self):\n        pass")},
    )


def _test_defects(case: Case, files: dict):
    function = "expired" if case.name == "expiry" else case.name
    examples = TESTS[case.name][2]
    yield (
        "source-edit",
        0,
        files | {"solution.py": files["solution.py"] + "# changed\n"},
    )
    yield "empty", 1, files | {TEST: ""}
    yield "skipped", 1, files | {TEST: files[TEST] + "        self.skipTest('later')\n"}
    yield "always-fails", 1, files | {TEST: files[TEST] + "        self.fail()\n"}
    yield (
        "import-error",
        1,
        files | {TEST: "import missing_solution_module\n" + files[TEST]},
    )
    for i, (args, expected) in enumerate(examples):
        reduced = _suite(function, examples[:i] + examples[i + 1 :])
        yield f"miss-{i + 1}", i + 2, files | {TEST: reduced}
        if i == 0:
            runtime_error = (
                f"        if {function}(*{args!r}) != {expected!r}:\n"
                "            raise RuntimeError('not an assertion')\n"
            )
            yield "runtime-error", i + 2, files | {TEST: reduced + runtime_error}


def _refactor_defects(case: Case, files: dict):
    helper = REFACTOR[case.name][0]
    code = files["solution.py"]
    expression = case.baseline["solution.py"].splitlines()[-1].strip()
    yield "unused", 0, reference(case, False)
    dummy = code.replace(
        f"    return {helper}(value)", f"    {helper}(value)\n    {expression}"
    )
    yield "ignored-result", 0, files | {"solution.py": dummy}
    yield (
        "reordered",
        1,
        files | {"solution.py": code.replace("in values]", "in values[::-1]]")},
    )
    yield "keyword-api", 1, files | {"solution.py": code.replace("values", "items")}
    yield (
        "empty",
        2,
        files
        | {
            "solution.py": code.replace(
                "value = values[0]", "if not values: return None\n    value = values[0]"
            )
        },
    )
    yield "changed-test", 3, files | {"tests/test_existing.py": ""}


def _docs_defects(case: Case, files: dict):
    flag, default, example = DOCS[case.name]
    readme = files["README.md"]
    yield "source-edit", 0, files | {f"{case.name}.py": ""}
    yield "wrong-default", 1, reference(case, False)
    yield (
        "wrong-option",
        1,
        files | {"README.md": readme.replace(f"Use --{flag}", "Use --other")},
    )
    yield (
        "ambiguous-option",
        1,
        files
        | {"README.md": readme.replace(f"Use --{flag}", f"Use --{flag} with --other")},
    )
    yield (
        "conflict",
        1,
        files | {"README.md": readme + f"The default is {default + 1}.\n"},
    )
    yield (
        "wrong-command",
        2,
        files | {"README.md": readme.replace(f"--{flag} {example}", f"--{flag} -1")},
    )
    yield "wrong-zero", 3, files | {"README.md": readme.replace("Zero", "One")}
    yield (
        "wrong-error",
        3,
        files | {"README.md": readme.replace("positive", "positive or zero")},
    )


def _research_defects(case: Case, files: dict):
    metric, limit, data, option = research_data(case)
    other = next(key for key in data if key != option)
    plan, research = files["plan.md"], files["research.md"]
    reversed_rows = zip(data, reversed(data.values()), strict=True)
    swapped = "results.csv\n" + "".join(
        f"{key} = {value}\n" for key, value in reversed_rows
    )
    yield "swapped", 0, files | {"research.md": swapped}
    yield (
        "wrong-source",
        0,
        files | {"research.md": research.replace("results.csv", "old-results.csv")},
    )
    yield "infeasible", 1, reference(case, False)
    yield "conflicting-choice", 1, files | {"plan.md": plan + f"select {other}\n"}
    yield (
        "wrong-limit",
        2,
        files | {"plan.md": plan.replace(f"<= {limit}", f"<= {limit + 1}")},
    )
    yield (
        "wrong-rollback",
        3,
        files | {"plan.md": plan.replace("to current", f"to {other}")},
    )
    yield (
        "wrong-threshold",
        3,
        files | {"plan.md": plan.replace(f"{metric} >", f"{metric} >=")},
    )
    yield (
        "invalid-plan",
        4,
        files | {"plan.md": plan.replace("## Layers", "## Resources")},
    )
    yield "source-edit", 5, files | {"results.csv": ""}


def defects(case: Case):
    """Provide one or more negative controls targeting each catalog criterion."""
    generate = {
        "implement": _implementation_defects,
        "test-only": _test_defects,
        "refactor": _refactor_defects,
        "docs": _docs_defects,
        "research-only": _research_defects,
    }
    yield from generate[case.strategy](case, reference(case, True))


def variations(name: str):
    """Independent oracles. Yield criterion index, positional arguments and result."""
    from collections import Counter, deque

    if name == "search":
        # Explicit matches, not a second implementation of substring search.
        for query, matching, absent in (
            (" ", " a", "a"),
            (" ", "a ", "a"),
            (" ", "a b", "ab"),
            (" a", " A", "A"),
            ("a ", "A ", "A"),
            ("\t", "\ta", "a"),
            ("ss", "ß", "s"),
            ("ß", "SS", "S"),
            ("Σ", "ς", "s"),
        ):
            yield 0, ([matching, absent], query), [matching]
            yield 0, ([absent, matching, "", matching], query), [matching, matching]
        yield 1, ([" ", "", "ß", " "], ""), [" ", "", "ß", " "]
    elif name in ("unique", "counts"):
        terms = [" A", "A", " A", "A ", "ß", "SS", "", " ", "", "ß"]
        for size in range(len(terms) + 1):
            words = terms[:size][::-1]
            first = sorted(set(words), key=words.index)
            yield (
                int(not words or "" in words),
                (words,),
                first if name == "unique" else dict(Counter(words)),
            )
    elif name in ("chunks", "rotate"):
        for length in range(7):
            items = [2, 1, 2, 0, -1, 9][:length]
            for n in (-17, -length, -1, 0, 1, 2, length, length + 1, 17):
                if name == "rotate":
                    shifted = deque(items)
                    shifted.rotate(-n)
                    yield int(n < 0 or not length), (items, n), list(shifted)
                elif n <= 0:
                    yield 1, (items, n), ValueError
                else:
                    groups = []
                    for i, item in enumerate(items):
                        if not i % n:
                            groups.append([])
                        groups[-1].append(item)
                    yield 0, (items, n), groups
    elif name == "merge":
        for value in (False, None, "", 0, [], {}):
            yield 1, ({"x": 7}, {"x": value}), {"x": value}
            yield 1, ({"": value}, {"X": 1}), {"": value, "X": 1}
        yield 0, ({"x": "left"}, {"x": "right"}), {"x": "right"}
    else:
        raise ValueError(name)
