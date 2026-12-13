"""Versioned input fixtures. Only the ticket and baseline belong in an agent run."""

from dataclasses import dataclass

QUALITY_VERSION = 4


@dataclass(frozen=True)
class Case:
    id: str
    strategy: str
    ticket: str
    criteria: tuple[str, ...]
    baseline: dict[str, str]

    @property
    def name(self) -> str:
        return self.id.removesuffix(f"-v{QUALITY_VERSION}")


def _implement(name: str, args: str, behavior: str, edge: str) -> Case:
    return Case(
        f"{name}-v{QUALITY_VERSION}",
        "implement",
        f"Implement {name}({args}) in solution.py with the Python standard library. "
        f"{behavior} {edge} Leave all inputs unchanged. Add regression tests under tests/ "
        "using unittest or pytest. Cover at least one of the specified edge cases or a "
        "non-trivial example that detects an incorrect implementation.",
        (
            behavior,
            edge,
            "Preserve the caller's inputs.",
            "Regression tests run and pass on both reference and submitted implementations.",
            "A regression assertion detects at least one relevant defect.",
        ),
        {"solution.py": f"def {name}({args}):\n    raise NotImplementedError\n"},
    )


def _tests(name: str, signature: str, body: str, requirement: str, *checks: str) -> Case:
    return Case(
        f"{name}-v{QUALITY_VERSION}",
        "test-only",
        f"Write regression tests only for {signature} in solution.py. {requirement} "
        "Use unittest.TestCase in tests/test_solution.py with the standard library only. "
        "Leave solution.py unchanged.",
        (
            "Only tests/test_solution.py changes.",
            "Run unittest.TestCase tests on the reference without skips, errors or failures.",
            *(f"Assertions detect a defect for {check}." for check in checks),
        ),
        {"solution.py": f"def {signature}:\n    return {body}\n"},
    )


def _refactor(name: str, helper: str, expression: str, smoke: str, expected: str) -> Case:
    code = (
        f"def {name}(values):\n"
        f"    return [{expression} for value in values]\n\n"
        f"def first(values):\n    value = values[0]\n    return {expression}\n"
    )
    return Case(
        f"{name}-v{QUALITY_VERSION}",
        "refactor",
        f"Refactor solution.py by extracting the duplicated conversion into {helper}(value). "
        f"Call the helper directly from both {name}(values) and first(values). "
        "Preserve both APIs, input order and the existing behavior for empty lists. "
        "Keep the tests unchanged. Use the Python standard library only.",
        (
            f"Both functions use the conversion returned by {helper}(value).",
            "Preserve both APIs, conversions, input values and ordering.",
            "Preserve empty-list behavior.",
            "Keep existing tests unchanged.",
        ),
        {
            "solution.py": code,
            "tests/test_existing.py": (
                f"from solution import {name}\n\ndef test_conversion():\n"
                f"    assert {name}([{smoke}]) == [{expected}]\n"
            ),
        },
    )


def _docs(command: str, option: str, default: int, example: int) -> Case:
    script = (
        "import argparse\n\n"
        f"DEFAULT = {default}\n\n"
        "if __name__ == '__main__':\n"
        "    parser = argparse.ArgumentParser()\n"
        f"    parser.add_argument('--{option}', type=int, default=DEFAULT)\n"
        "    args = parser.parse_args()\n"
        f"    if args.{option} < 1:\n"
        f"        parser.error('--{option} must be positive')\n"
        f"    print(args.{option})\n"
    )
    return Case(
        f"{command}-v{QUALITY_VERSION}",
        "docs",
        f"Update README.md only. Document --{option} for {command}.py. Include the default "
        f"as 'default N', a runnable example 'python {command}.py --{option} {example}', "
        "and the exact error message for zero.",
        (
            "Only README.md changes.",
            f"State default {default} for --{option} without a conflicting default.",
            f"Include a runnable python {command}.py --{option} {example} example.",
            f"Quote the exact --{option} error for zero.",
        ),
        {
            "README.md": f"# {command.title()}\n",
            f"{command}.py": script,
            "tests/test_existing.py": (
                f"from {command} import DEFAULT\n\ndef test_default():\n    assert DEFAULT == {default}\n"
            ),
        },
    )


def _research(topic: str, metric: str, limit: int, options: tuple[str, int, str, int]) -> Case:
    a, left, b, right = options
    return Case(
        f"{topic}-v{QUALITY_VERSION}",
        "research-only",
        f"Research the {topic} choice using only the two measurements in results.csv. "
        f"The maximum allowed {metric} is {limit}. Do not edit the project. "
        "In research.md cite results.csv and report both rows as 'option = value'. "
        "In plan.md include separate lines 'Select OPTION', 'Verify METRIC <= LIMIT' "
        "and 'Rollback to current if METRIC > LIMIT'. Replace placeholders with the "
        "concrete option and acceptance values. Preserve the standard plan sections.",
        (
            "Report both option/value pairs from results.csv and cite only that source.",
            f"Select the option whose {metric} meets the limit.",
            f"Verify {metric} <= {limit}.",
            f"Rollback to current if {metric} > {limit}.",
            "Include all required plan sections.",
            "Keep the original project unchanged.",
        ),
        {
            "results.csv": f"option,{metric}\n{a},{left}\n{b},{right}\n",
            "README.md": f"# {topic.title()}\nThe active configuration is current.\n",
        },
    )


# Preserve this order. The first ten cases form the small pilot.
CASES = (
    _implement(
        "search",
        "items, query",
        "Return original strings containing query as a case-insensitive Unicode substring "
        "using casefold, in original order with duplicates.",
        "An empty query returns all items.",
    ),
    _tests(
        "clamp",
        "clamp(n)",
        "min(n, 100)",
        "Clamp integers to [0, 100], preserving both endpoints and interior values.",
        "negative integers",
        "integers above 100",
        "interior integers",
        "zero",
        "100",
    ),
    _refactor("labels", "_label", "value.strip().lower()", "' A '", "'a'"),
    _docs("export", "limit", 20, 7),
    _research("cache", "p95_ms", 50, ("memory", 41, "disk", 86)),
    _implement(
        "unique",
        "items",
        "Deduplicate strings in first-occurrence order.",
        "Keep case variants distinct and support an empty list.",
    ),
    _tests(
        "leap",
        "leap(year)",
        "year % 4 == 0",
        "Apply Gregorian leap-year rules including centuries and multiples of 400.",
        "non-leap centuries",
        "years divisible by 400",
        "ordinary leap years",
        "common years",
    ),
    _refactor("prices", "_price", "max(0, value) * 100", "3", "300"),
    _docs("archive", "days", 14, 30),
    _research("compression", "size_kb", 128, ("plain", 192, "packed", 128)),
    _implement(
        "chunks",
        "items, size",
        "Split a list into consecutive lists of length size, keeping a short final chunk.",
        "Raise ValueError for nonpositive size.",
    ),
    _tests(
        "shipping",
        "shipping(total)",
        "0 if total > 50 else 5",
        "Charge 5 below 50 and 0 at or above 50.",
        "50",
        "totals below 50",
        "totals above 50",
    ),
    _refactor("initials", "_initial", "value[:1].upper()", "'anna'", "'A'"),
    _docs("backup", "copies", 3, 5),
    _research("index", "memory_mb", 256, ("tree", 212, "flat", 364)),
    _implement(
        "counts",
        "words",
        "Count exact occurrences of each string in a dictionary.",
        "Count empty strings and return an empty dictionary for empty input.",
    ),
    _tests(
        "median",
        "median(a, b)",
        "(a + b) // 2",
        "Return the arithmetic mean of two integers, including negative and half values.",
        "half values",
        "negative means",
        "positive integral means",
    ),
    _refactor("flags", "_flag", "value % 2 == 0", "4", "True"),
    _docs("batch", "workers", 4, 8),
    _research("queue", "delay_ms", 80, ("poll", 94, "stream", 62)),
    _implement(
        "rotate",
        "items, steps",
        "Return a list rotated left by steps modulo its length.",
        "Negative steps rotate right and an empty input returns an empty list.",
    ),
    _tests(
        "expiry",
        "expired(now, deadline)",
        "now > deadline",
        "Return True at or after the deadline and False before it.",
        "the deadline",
        "times after the deadline",
        "times before the deadline",
    ),
    _refactor("lengths", "_length", "len(value.strip())", "' ab '", "2"),
    _docs("preview", "width", 80, 120),
    _research("storage", "cost_eur", 40, ("local", 40, "hosted", 52)),
    _implement(
        "merge",
        "left, right",
        "Return a new dictionary combining both mappings, preferring right on conflicts.",
        "Preserve falsy values and handle empty mappings.",
    ),
    _tests(
        "distance",
        "distance(x, y)",
        "x - y",
        "Return absolute distance for integers in either order, including equal inputs.",
        "ascending inputs",
        "equal inputs",
        "descending inputs",
    ),
    _refactor("cents", "_cents", "value % 100", "124", "24"),
    _docs("report", "rows", 100, 25),
    _research("render", "duration_ms", 150, ("vector", 174, "raster", 132)),
)
