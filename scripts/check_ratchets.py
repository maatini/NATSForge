"""Ratchets against monolith growth and core-coverage regressions.

Reports, per module: line count, longest function, and (with ``--coverage coverage.json``) per-module
coverage against the floors below. Floors may only move in one
direction: file/function budgets shrink, coverage floors grow.
Run: ``python scripts/check_ratchets.py [--coverage coverage.json]``
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FILE_LINE_BUDGET = 900
FUNCTION_LINE_BUDGET = 180

# Per-module coverage floors (fast suite). Raise-only.
COVERAGE_FLOORS = {
    "agents/builder.py": 70.0,
    "agents/tester.py": 70.0,
    "agents/verifier.py": 70.0,
    "agents/triage.py": 75.0,
    "agents/planner.py": 60.0,
    "agents/reviewer.py": 70.0,
    "agents/harness.py": 90.0,
    "orchestrator/main.py": 70.0,
    "orchestrator/pipeline.py": 80.0,
    "orchestrator/worker.py": 85.0,
    "monitor/index.py": 85.0,
    "orchestrator/nats_client.py": 60.0,
    "orchestrator/apply.py": 95.0,
    "orchestrator/run_spec.py": 85.0,
    "orchestrator/cleanup.py": 95.0,
    "monitor/app.py": 80.0,
    "monitor/projection.py": 90.0,
    "events/schema.py": 85.0,
    "orchestrator/pipeline_setup.py": 60.0,
    "orchestrator/pipeline_context.py": 60.0,
    "orchestrator/pipeline_events.py": 85.0,
    "orchestrator/stages_build.py": 80.0,
    "orchestrator/stages_plan.py": 60.0,
    "orchestrator/stages_review.py": 75.0,
    "orchestrator/stages_triage.py": 70.0,
}


def _longest_function(tree: ast.AST) -> tuple[int, str]:
    best_len, best_name = 0, "-"
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno:
            length = node.end_lineno - node.lineno + 1
            if length > best_len:
                best_len, best_name = length, node.name
    return best_len, best_name


def check_sources() -> list[str]:
    failures: list[str] = []
    for pkg in ("agents", "orchestrator", "monitor", "events"):
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            lines = len(text.splitlines())
            longest, name = _longest_function(ast.parse(text))
            if lines > FILE_LINE_BUDGET or longest > FUNCTION_LINE_BUDGET:
                failures.append(
                    f"{rel}: {lines} lines, longest {name}={longest} "
                    f"(budgets {FILE_LINE_BUDGET}/{FUNCTION_LINE_BUDGET})"
                )
            print(f"{rel}: lines={lines} longest={name}({longest})")
    return failures


def check_coverage(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    files = data.get("files") or {}
    failures: list[str] = []
    for module, floor in sorted(COVERAGE_FLOORS.items()):
        entry = None
        for key, value in files.items():
            if ("/" + str(key).replace("\\", "/")).endswith("/" + module):
                entry = value
                break
        if entry is None:
            failures.append(f"{module}: missing from coverage report")
            continue
        summary = entry.get("summary") or {}
        percent = float(summary.get("percent_covered", 0))
        status = "OK" if percent >= floor else "FAIL"
        print(f"coverage floor {module}: {percent:.1f}% >= {floor}% [{status}]")
        if percent < floor:
            failures.append(f"{module}: coverage {percent:.1f}% < floor {floor}%")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage", default=None, help="coverage.json path")
    args = parser.parse_args(argv)
    failures = check_sources()
    if args.coverage:
        failures += check_coverage(Path(args.coverage))
    if failures:
        print("\nRATCHET FAILURES:", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print("ratchets OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
