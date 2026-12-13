"""Offline evaluation of paired, completed snapshots. Never launches a model."""

import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import pstdev

from orchestrator.strategies import CATALOG
from scripts.quality.catalog import CASES, Case
from scripts.quality.checks import assess, reference

_CASES = {case.id: case for case in CASES}


def fingerprint(case: Case) -> str:
    data = json.dumps([case.ticket, case.baseline], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def prepare(root: Path, cases: tuple[Case, ...]) -> None:
    """Export clean inputs only. Keep the operator manifest outside all targets."""
    root.mkdir(parents=True, exist_ok=False)
    manifest = []
    for case in cases:
        folder = root / case.id
        for name, content in case.baseline.items():
            path = folder / "repo" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode())
        (folder / "ticket.md").write_bytes(case.ticket.encode())
        manifest.append({"case": case.id, "input_sha256": fingerprint(case),
                         "expected": case.strategy, "criteria": case.criteria})
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def control(case: Case, good: bool) -> dict:
    """Synthetic successes expose the acceptance gap, including false approvals."""
    return {
        "case": case.id, "input_sha256": fingerprint(case),
        "profile": "positive" if good else "negative", "repeat": 1,
        "budget": {"turns": 0, "timeout": 0, "repairs": 0},
        "classified": case.strategy, "successful": True, "repairs": 0,
        "approved": CATALOG[case.strategy].terminal == "merge",
        "seconds": 0, "cost_usd": 0, "failure": None, "files": reference(case, good),
    }


def _number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _validate(row: dict) -> Case:
    if not isinstance(row, dict) or not isinstance(row.get("case"), str) or row["case"] not in _CASES:
        raise ValueError("unknown case")
    case = _CASES[row["case"]]
    if row.get("input_sha256") != fingerprint(case):
        raise ValueError(f"{case.id} input mismatch")
    if not isinstance(row.get("profile"), str) or not row["profile"].strip():
        raise ValueError("missing profile")
    if type(row.get("repeat")) is not int or row["repeat"] < 1:
        raise ValueError("invalid repeat")
    budget = row.get("budget")
    if (not isinstance(budget, dict) or set(budget) != {"turns", "timeout", "repairs"}
            or any(type(n) is not int or n < 0 for n in budget.values())):
        raise ValueError("invalid budget")
    if type(row.get("repairs")) is not int or not 0 <= row["repairs"] <= budget["repairs"]:
        raise ValueError("invalid repair count")
    if any(type(row.get(k)) is not bool for k in ("successful", "approved")):
        raise ValueError("missing success or approval flag")
    if "classified" not in row or row["classified"] not in (*CATALOG, None):
        raise ValueError("unknown classification")
    if not _number(row.get("seconds")) or (row.get("cost_usd") is not None and not _number(row["cost_usd"])):
        raise ValueError("invalid duration or cost")
    failure = row.get("failure")
    if failure is not None and (not isinstance(failure, str) or not failure.strip() or row["successful"]):
        raise ValueError("invalid failure")
    files = row.get("files")
    if files is None:
        if not failure:
            raise ValueError("provide a finished snapshot or an explicit failure")
    elif not isinstance(files, dict) or not all(isinstance(v, str) for v in files.values()):
        raise ValueError("files must map paths to text")
    return case


def _paired(rows: list[dict]) -> None:
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a non-empty array of finished runs")
    by_profile = defaultdict(set)
    budgets = {}
    for row in rows:
        case = _validate(row)
        key = (case.id, row["repeat"])
        seen = by_profile[row["profile"]]
        if key in seen:
            raise ValueError(f"duplicate observation {key}")
        seen.add(key)
        if budgets.setdefault(case.id, row["budget"]) != row["budget"]:
            raise ValueError(f"unequal budgets for {case.id}")
    if any(keys != next(iter(by_profile.values())) for keys in by_profile.values()):
        raise ValueError("profiles must have matching cases and repeat numbers")


def _stats(group: list[dict]) -> dict:
    n = len(group)
    checked = [r for r in group if r["failed_criteria"] is not None]
    approvals = [r for r in checked if r["approved"]]
    times = [r["seconds"] for r in group]
    accepted = [not r["failed_criteria"] for r in checked]
    return {
        "runs": n,
        "classified": [sum(r["classified"] == r["expected"] for r in group), n],
        "first_pass": [sum(r["successful"] and not r["repairs"] for r in group), n],
        "final_pass": [sum(r["successful"] for r in group), n],
        "acceptance": [sum(accepted), len(checked)],
        "false_approvals": [sum(bool(r["failed_criteria"]) for r in approvals), len(approvals)],
        "unchecked_approvals": sum(r["approved"] for r in group) - len(approvals),
        "rework": [sum(r["repairs"] > 0 for r in group), n],
        "repair_count": sum(r["repairs"] for r in group),
        "failures": sum(bool(r.get("failure")) for r in group),
        "seconds": sum(times), "seconds_range": [min(times), max(times)],
        "seconds_sd": pstdev(times), "acceptance_sd": pstdev(accepted) if accepted else None,
        "cost_usd": math.fsum(r.get("cost_usd") or 0 for r in group),
        "unknown_costs": sum(r.get("cost_usd") is None for r in group),
    }


def compare(rows: list[dict]) -> dict:
    """Validate all pairings before executing any candidate. Group by expected strategy."""
    _paired(rows)
    groups = defaultdict(list)
    cases = defaultdict(list)
    details = []
    for row in rows:
        case = _CASES[row["case"]]
        detail = {k: row.get(k) for k in (
            "case", "input_sha256", "profile", "repeat", "budget", "classified", "successful",
            "repairs", "approved", "seconds", "cost_usd", "failure",
        )}
        detail["expected"] = case.strategy
        detail["failed_criteria"] = (list(assess(case, row["files"]))
                                     if row.get("files") is not None else None)
        groups[row["profile"], case.strategy].append(detail)
        cases[row["profile"], case.id].append(detail)
        details.append(detail)

    def summaries(grouped: dict) -> dict:
        result: dict = {}
        for (profile, key), group in grouped.items():
            result.setdefault(profile, {})[key] = _stats(group)
        return result

    return {
        "limits": [
            "Rates are [numerator, denominator]. Zero denominators are undefined.",
            "Only supplied snapshots were checked. Missing costs are excluded from totals.",
            "Finite probes and fixed rubrics do not establish general model quality.",
        ],
        "profiles": summaries(groups), "by_case": summaries(cases),
        "false_approvals": [r for r in details if r["approved"] and r["failed_criteria"]],
        "runs": details,
    }
