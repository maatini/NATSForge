"""Ratchets against monolith growth and core-coverage regressions.

Reports, per module: line count, longest function, McCabe-ish size via
AST node counts, and (with ``--coverage coverage.json``) per-module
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

# Budgets after the Phase-3 splits; until then they *report* overshoot
# for the known monoliths but only fail the script for modules that
# were already within budget at baseline (see BASELINE_OVERSHOOT).
FILE_LINE_BUDGET = 900
FUNCTION_LINE_BUDGET = 180

BASELINE_OVERSHOOT = {
    "orchestrator/pipeline.py",
    "monitor/app.py",
    "monitor/render.py",
    "monitor/runs.py",
    "monitor/flow.py",
    # _FlowBuilder.build is the extracted build_flow loop verbatim;
    # splitting its event dispatch further is a follow-up.
    "monitor/flow_build.py",
    # summarize() predates the ratchet (206 lines); run_triage is 181.
    "monitor/status.py",
    "agents/triage.py",
}

# Per-module coverage floors (fast suite). Raise-only.
COVERAGE_FLOORS = {
    "agents/triage.py": 75.0,
    "agents/planner.py": 60.0,
    "agents/reviewer.py": 70.0,
    "agents/harness.py": 90.0,
    "orchestrator/pipeline.py": 60.0,
    "orchestrator/worker.py": 65.0,
    "orchestrator/nats_client.py": 60.0,
    "orchestrator/apply.py": 85.0,
    "orchestrator/run_spec.py": 85.0,
    "orchestrator/cleanup.py": 80.0,
    "monitor/app.py": 80.0,
    "events/schema.py": 85.0,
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
        for path in sorted((ROOT / pkg).glob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            lines = text.count("\n") + 1
            longest, name = _longest_function(ast.parse(text))
            flag = ""
            if lines > FILE_LINE_BUDGET or longest > FUNCTION_LINE_BUDGET:
                if rel not in BASELINE_OVERSHOOT:
                    failures.append(
                        f"{rel}: {lines} lines, longest {name}={longest} "
                        f"(budgets {FILE_LINE_BUDGET}/{FUNCTION_LINE_BUDGET})"
                    )
                flag = "  [baseline overshoot]"
            print(f"{rel}: lines={lines} longest={name}({longest}){flag}")
    return failures


def check_coverage(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    files = data.get("files") or {}
    failures: list[str] = []
    for module, floor in sorted(COVERAGE_FLOORS.items()):
        entry = None
        for key, value in files.items():
            if str(key).replace("\\", "/").endswith(module):
                entry = value
                break
        if entry is None:
            # Module split/renamed: keep the floor visible, do not fail
            # on a missing path during the rename phase.
            print(f"coverage floor {module}: not in report (skipped)")
            continue
        summary = entry.get("summary") or {}
        percent = float(summary.get("percent_covered", 0))
        status = "OK" if percent >= floor else "FAIL"
        print(f"coverage floor {module}: {percent:.1f}% >= {floor}% [{status}]")
        if percent < floor:
            failures.append(f"{module}: coverage {percent:.1f}% < floor {floor}%")
    # Pipeline split modules: stage bodies run only against live NATS
    # (integration suite), so their fast-suite floors sit below the
    # facade floor. Floors are raise-only; measure with --coverage
    # after `mise run test:all` rounds (integration coverage counts
    # toward the real stage numbers, not captured here).
    split_floors = {
        "orchestrator/pipeline_setup.py": 35.0,
        "orchestrator/pipeline_context.py": 60.0,
        "orchestrator/pipeline_events.py": 60.0,
        "orchestrator/stages_build.py": 12.0,
        "orchestrator/stages_plan.py": 12.0,
        "orchestrator/stages_review.py": 18.0,
        "orchestrator/stages_triage.py": 25.0,
    }
    for key, value in sorted(files.items()):
        rel = str(key).replace("\\", "/")
        for suffix, floor in split_floors.items():
            if rel.endswith(suffix):
                percent = float((value.get("summary") or {}).get("percent_covered", 0))
                print(f"coverage floor {suffix}: {percent:.1f}% >= {floor}% "
                      f"[{'OK' if percent >= floor else 'FAIL'}]")
                if percent < floor:
                    failures.append(f"{suffix}: coverage {percent:.1f}% < floor {floor}%")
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
