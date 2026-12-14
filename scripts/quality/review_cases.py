"""Operator-only v4 traceability. Proposals are not approved or submitted tickets."""

import ast
import hashlib
import json
from collections.abc import Iterator

from orchestrator.acceptance import contract_for, contract_hash
from orchestrator.strategies import get_strategy
from scripts.quality.catalog import CASES, Case
from scripts.quality.examples import DOCS, REFACTOR, defects, reference
from scripts.quality.report import fingerprint

MERGE = tuple(c for c in CASES if get_strategy(c.strategy).terminal == "merge")
REVIEW_VERSION = 1


def digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def candidate_set(case: Case) -> Iterator[tuple[str, int | None, dict[str, str]]]:
    good = reference(case, True)
    yield "reference", None, good
    yield from defects(case)
    if case.strategy in ("implement", "refactor"):
        # Same behavior, but the product tries to load a third-party dependency.
        prefix = "try:\n    import pytest\nexcept ImportError:\n    pass\n\n"
        yield (
            "external-import",
            None,
            good | {"solution.py": prefix + good["solution.py"]},
        )


def technical_findings(files: dict[str, str]) -> list[str]:
    """One fixed counterexample, NOT a general dependency analyzer."""
    tree = ast.parse(files.get("solution.py", ""))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(n.name == "pytest" for n in node.names):
            return ["stdlib"]
    return []


# Break compound clauses apart without supplying the reference implementation.
_SPLITS = {
    "search": (
        (
            "Return original strings containing query as a case-insensitive Unicode substring using casefold.",
            "Preserve the original order of matches.",
            "Preserve duplicate matches.",
        ),
        ("An empty query returns all items.",),
    ),
    "unique": (
        ("Deduplicate strings.", "Use first-occurrence order."),
        ("Keep case variants distinct.", "Support an empty list."),
    ),
    "chunks": (
        (
            "Split a list into consecutive lists of length size.",
            "Keep a short final chunk.",
        ),
        ("Raise ValueError for nonpositive size.",),
    ),
    "counts": (
        ("Count exact occurrences of each string in a dictionary.",),
        ("Count empty strings.", "Return an empty dictionary for empty input."),
    ),
    "rotate": (
        ("Return a list rotated left by steps modulo its length.",),
        ("Negative steps rotate right.", "An empty input returns an empty list."),
    ),
    "merge": (
        (
            "Return a new dictionary combining both mappings.",
            "Prefer right on conflicts.",
        ),
        ("Preserve falsy values.", "Handle empty mappings."),
    ),
}


def comparison(case: Case) -> dict:
    if case not in MERGE:
        raise ValueError("only v4 merge cases have review contracts")
    original = contract_for(case.ticket.encode(), case.strategy)
    criteria = []
    sources = {}
    mapping = []
    negatives = [(label, i) for label, i, _ in defects(case)]

    def add(key: str, statement: str, source: str) -> str:
        if not source or source not in case.ticket:
            raise ValueError(f"{case.id}: missing ticket source for {key}")
        criteria.append(
            dict(id=key, required=True, proof="review", statement=statement)
        )
        sources[key] = source
        return key

    def link(ids: list[str], method: str, assumption: str = "") -> None:
        i = len(mapping)
        variants = [label for label, index in negatives if index == i]
        if not variants:
            raise ValueError(f"{case.id}: missing counterexample {i}")
        mapping.append(
            dict(
                criterion=case.criteria[i],
                ids=ids,
                method=method,
                assumption=assumption,
                positive="reference",
                negative=variants,
            )
        )

    if case.strategy == "implement":
        header = case.ticket.split(" with the Python")[0]
        add("api", header + ".", header)
        add(
            "stdlib",
            "Use only the Python standard library in solution.py.",
            "with the Python standard library",
        )
        for i, group in enumerate(_SPLITS[case.name]):
            ids = [
                add(f"behavior-{i + 1}-{j}", text, case.criteria[i])
                for j, text in enumerate(group, 1)
            ]
            link(ids, "fixed examples and input variations")
        link(
            [
                add(
                    "immutable",
                    "Leave all inputs unchanged.",
                    "Leave all inputs unchanged.",
                )
            ],
            "compare arguments before and after",
        )
        tests = "Add regression tests under tests/ using unittest or pytest."
        link(
            [add("tests", tests, tests)],
            "run tests on reference and candidate",
            "Requiring the same suite to pass on the reference is an evaluator convention.",
        )
        coverage = case.ticket.split(tests + " ")[1]
        link(
            [add("regression", coverage, coverage)],
            "assertion against a seeded defect",
            "The finite mutant set is a proxy, not the only possible regression proof.",
        )
    elif case.strategy == "refactor":
        helper = REFACTOR[case.name][0]
        first, calls, preserve, tests, library = case.ticket.rstrip(".").split(". ")
        add("stdlib", library + ".", library)
        ids = [add("extract", first + ".", first)]
        for name in (case.name, "first"):
            ids.append(
                add(
                    f"call-{name}",
                    f"Call {helper}(value) directly from {name}(values).",
                    calls,
                )
            )
        link(
            ids,
            "substitute helper and observe both return values",
            "A direct call must also use the returned conversion.",
        )
        link(
            [
                add("apis", "Preserve both APIs.", preserve),
                add("order", "Preserve input order.", preserve),
                add("conversion", "Preserve the conversion.", first),
            ],
            "positional and keyword calls; ordering and mutation probes",
            "Input mutation is treated as an observable API change.",
        )
        link(
            [add("empty", "Preserve existing behavior for empty lists.", preserve)],
            "empty list and exception probes",
        )
        link([add("tests", tests + ".", tests)], "compare existing test tree")
    else:
        flag, _, example = DOCS[case.name]
        link(
            [add("path", "Update README.md only.", "Update README.md only.")],
            "tree comparison",
        )
        option = f"Document --{flag} for {case.name}.py."
        link(
            [
                add("option", option, option),
                add(
                    "default",
                    "Include the default as 'default N'.",
                    "Include the default as 'default N'",
                ),
            ],
            "match option and unique default against CLI fixture",
            "The text matcher accepts a finite set of formulations.",
        )
        command = f"a runnable example 'python {case.name}.py --{flag} {example}'"
        link(
            [add("example", "Include " + command + ".", command)],
            "exact command line",
            "v4 checks the literal command, not its execution.",
        )
        link(
            [
                add(
                    "error",
                    "Include the exact error message for zero.",
                    "the exact error message for zero.",
                )
            ],
            "match zero and error together",
        )

    block = {"criteria": criteria}
    if original["paths"]:
        block["paths"] = original["paths"]
    ticket = "```acceptance-v1\n" + json.dumps(block, indent=2) + "\n```\n"
    proposed = contract_for(ticket.encode(), case.strategy)
    if proposed["paths"] != original["paths"] or len(mapping) != len(case.criteria):
        raise ValueError(f"{case.id}: changed scope or incomplete mapping")
    return dict(
        case=case.id,
        family=case.name,
        strategy=case.strategy,
        input_sha256=fingerprint(case),
        original_hash=contract_hash(original),
        proposal_hash=contract_hash(proposed),
        proposal=ticket,
        sources=sources,
        mapping=mapping,
        manual=sorted(set(sources) - {k for m in mapping for k in m["ids"]}),
    )
