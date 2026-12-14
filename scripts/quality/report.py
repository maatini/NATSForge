"""Offline evaluation of paired, completed snapshots. Never launches a model."""

import hashlib
import json
import math
import re
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from statistics import pstdev

from orchestrator.models import EFFORT_LEVELS, LLM_ROLES
from orchestrator.strategies import CATALOG, CATALOG_VERSION
from scripts.quality.catalog import CASES, QUALITY_VERSION, Case
from scripts.quality.checks import Unchecked, assess
from scripts.quality.examples import defects, reference

_CASES = {case.id: case for case in CASES}


def fingerprint(case: Case) -> str:
    data = json.dumps(
        [case.ticket, case.baseline], sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(data.encode()).hexdigest()


def prepare(
    root: Path, cases: tuple[Case, ...], *, protocol: dict | None = None
) -> None:
    """Export clean inputs only. Keep the operator manifest outside all targets."""
    plan = _plan(protocol, cases, uuid.uuid4().hex) if protocol is not None else None
    root.mkdir(parents=True, exist_ok=False)
    manifest = []
    for case in cases:
        folder = root / case.id
        for name, content in case.baseline.items():
            path = folder / "repo" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode())
        (folder / "ticket.md").write_bytes(case.ticket.encode())
        manifest.append(
            {
                "quality_version": QUALITY_VERSION,
                "case": case.id,
                "input_sha256": fingerprint(case),
                "expected": case.strategy,
                "criteria": case.criteria,
            }
        )
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    if plan:
        (root / "protocol.json").write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8"
        )


def control(case: Case, good: bool) -> dict:
    """Synthetic successes expose the acceptance gap, including false approvals."""
    return {
        "case": case.id,
        "input_sha256": fingerprint(case),
        "profile": "positive" if good else "negative",
        "repeat": 1,
        "budget": {"turns": 0, "timeout": 0, "repairs": 0},
        "classified": case.strategy,
        "successful": True,
        "repairs": 0,
        "approved": CATALOG[case.strategy].terminal == "merge",
        "seconds": 0,
        "cost_usd": 0,
        "failure": None,
        "files": reference(case, good),
    }


def _number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _budget(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"turns", "timeout", "repairs"}
        and all(type(n) is int and n >= 0 for n in value.values())
    )


_FIELDS = ("commit", "profiles", "budget", "limit_usd")


def _plan(config: dict, cases: tuple[Case, ...], batch: str) -> dict:
    """Freeze local operator settings and pair order. No credentials or launch path."""
    if not isinstance(config, dict) or set(config) != set(_FIELDS):
        raise ValueError(f"protocol requires only {_FIELDS}")
    commit, profiles, budget, limit = (config[field] for field in _FIELDS)
    if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("protocol requires a full commit id")
    if (
        not _budget(budget)
        or not budget["turns"]
        or not budget["timeout"]
        or not _number(limit)
    ):
        raise ValueError("invalid protocol budget or cost limit")
    if not isinstance(profiles, dict) or len(profiles) != 2:
        raise ValueError("protocol requires two profiles")
    for name, roles in profiles.items():
        if (
            not name.strip()
            or not isinstance(roles, dict)
            or set(roles) != set(LLM_ROLES)
        ):
            raise ValueError(f"protocol requires role settings for {LLM_ROLES}")
        for role, settings in roles.items():
            if (
                not isinstance(settings, dict)
                or set(settings) != {"model", "effort"}
                or not isinstance(settings["model"], str)
                or not settings["model"].strip()
                or settings["effort"] not in EFFORT_LEVELS
            ):
                raise ValueError(f"invalid model or effort for {role}")
    if (
        cases not in (CASES[:10], CASES)
        or not isinstance(batch, str)
        or not re.fullmatch("[a-f0-9]{32}", batch)
    ):
        raise ValueError("invalid protocol series")
    repeats = 3 if cases == CASES else 1
    names = sorted(profiles)
    schedule = []
    for case in cases:
        for repeat in range(1, repeats + 1):
            for name in names:
                order = len(schedule) + 1
                schedule.append(
                    {
                        "order": order,
                        "case": case.id,
                        "input_sha256": fingerprint(case),
                        "repeat": repeat,
                        "profile": name,
                        "task_id": f"quality-{batch}-{order}",
                    }
                )
            names.reverse()
    return {
        **config,
        "quality_version": QUALITY_VERSION,
        "strategy_version": CATALOG_VERSION,
        "batch": batch,
        "repeats": repeats,
        "schedule": schedule,
        "settings": {
            "strategy": "auto",
            "review_mode": "strict",
            "apply": False,
            "cleanup": False,
        },
    }


def _verify_protocol(plan: dict, rows: list[dict]) -> dict:
    if not isinstance(plan, dict):
        raise ValueError("invalid protocol")
    cases = CASES if plan.get("repeats") == 3 else CASES[:10]
    expected = _plan({k: plan.get(k) for k in _FIELDS}, cases, plan.get("batch"))
    if plan != expected or len(rows) != len(expected["schedule"]):
        raise ValueError("protocol mismatch or incomplete series")
    for slot, row in zip(expected["schedule"], rows, strict=True):
        if (
            any(row.get(k) != value for k, value in slot.items())
            or row["budget"] != plan["budget"]
        ):
            raise ValueError(
                f"protocol mismatch at run {slot['order']} ({slot['case']})"
            )
    known_cost = math.fsum(row.get("cost_usd") or 0 for row in rows)
    status = "exhausted" if known_cost >= plan["limit_usd"] else "below_limit"
    if any(row.get("cost_usd") is None for row in rows):
        status = "unknown"
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    return {
        "sha256": digest,
        "commit": plan["commit"],
        "strategy_version": CATALOG_VERSION,
        "limit_usd": plan["limit_usd"],
        "known_cost_usd": known_cost,
        "cost_status": status,
    }


def _validate(row: dict) -> Case:
    if (
        not isinstance(row, dict)
        or not isinstance(row.get("case"), str)
        or row["case"] not in _CASES
    ):
        raise ValueError("unknown case")
    case = _CASES[row["case"]]
    if row.get("quality_version", QUALITY_VERSION) != QUALITY_VERSION:
        raise ValueError(f"{case.id} quality version mismatch")
    if row.get("input_sha256") != fingerprint(case):
        raise ValueError(f"{case.id} input mismatch")
    if not isinstance(row.get("profile"), str) or not row["profile"].strip():
        raise ValueError("missing profile")
    if type(row.get("repeat")) is not int or row["repeat"] < 1:
        raise ValueError("invalid repeat")
    budget = row.get("budget")
    if not _budget(budget):
        raise ValueError("invalid budget")
    if (
        type(row.get("repairs")) is not int
        or not 0 <= row["repairs"] <= budget["repairs"]
    ):
        raise ValueError("invalid repair count")
    if any(type(row.get(k)) is not bool for k in ("successful", "approved")):
        raise ValueError("missing success or approval flag")
    if "classified" not in row or row["classified"] not in (*CATALOG, None):
        raise ValueError("unknown classification")
    if not _number(row.get("seconds")) or (
        row.get("cost_usd") is not None and not _number(row["cost_usd"])
    ):
        raise ValueError("invalid duration or cost")
    failure = row.get("failure")
    if failure is not None and (
        not isinstance(failure, str) or not failure.strip() or row["successful"]
    ):
        raise ValueError("invalid failure")
    files = row.get("files")
    if files is None:
        if not failure:
            raise ValueError("provide a finished snapshot or an explicit failure")
    elif not isinstance(files, dict) or not all(
        isinstance(v, str) for v in files.values()
    ):
        raise ValueError("files must map paths to text")
    return case


def _paired(rows: list[dict]) -> None:
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a non-empty array of finished runs")
    by_profile = defaultdict(set)
    budgets = {}
    task_ids = set()
    for row in rows:
        case = _validate(row)
        if "task_id" in row:
            task = row["task_id"]
            if not isinstance(task, str) or not task.strip() or task in task_ids:
                raise ValueError("missing or duplicate task_id")
            task_ids.add(task)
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
    count = sum(accepted)
    delivered = [r for r in checked if r["successful"] and not r["failed_criteria"]]
    deliveries = len(delivered)
    cost = math.fsum(r.get("cost_usd") or 0 for r in group)
    unknown = sum(r.get("cost_usd") is None for r in group)
    return {
        "runs": n,
        "end_to_end": [deliveries, n],
        "checkability": [len(checked), n],
        "end_to_end_without_repair": [sum(not r["repairs"] for r in delivered), n],
        "seconds_per_delivery": sum(times) / deliveries if deliveries else None,
        "cost_per_delivery_usd": cost / deliveries
        if deliveries and not unknown
        else None,
        "accepted_without_repair": [
            sum(not r["failed_criteria"] and not r["repairs"] for r in checked),
            len(checked),
        ],
        "seconds_per_accepted": sum(times) / count if count else None,
        "cost_per_accepted_usd": cost / count if count and not unknown else None,
        "classified": [sum(r["classified"] == r["expected"] for r in group), n],
        "classification_errors": [
            sum(r["classified"] != r["expected"] for r in group),
            n,
        ],
        "first_pass": [sum(r["successful"] and not r["repairs"] for r in group), n],
        "final_pass": [sum(r["successful"] for r in group), n],
        "acceptance": [sum(accepted), len(checked)],
        "unchecked": n - len(checked),
        "failed_criteria": dict(
            Counter(c for r in checked for c in r["failed_criteria"])
        ),
        "false_approvals": [
            sum(bool(r["failed_criteria"]) for r in approvals),
            len(approvals),
        ],
        "unchecked_approvals": sum(r["approved"] for r in group) - len(approvals),
        "rework": [sum(r["repairs"] > 0 for r in group), n],
        "repair_count": sum(r["repairs"] for r in group),
        "failures": sum(bool(r.get("failure")) for r in group),
        "seconds": sum(times),
        "seconds_range": [min(times), max(times)],
        "seconds_sd": pstdev(times),
        "acceptance_sd": pstdev(accepted) if accepted else None,
        "cost_usd": cost,
        "unknown_costs": unknown,
    }


def compare(rows: list[dict], *, protocol: dict | None = None) -> dict:
    """Validate all pairings before executing any candidate. Group by expected strategy."""
    _paired(rows)
    if protocol is None:
        return _report(rows)
    summary = _verify_protocol(protocol, rows)
    return _report(rows) | {"protocol": summary}


def controls(cases: tuple[Case, ...]) -> dict:
    """Controls are intentionally asymmetric. Validate each intended failure by name."""
    rows = []
    for case in cases:
        rows.append(control(case, True))
        covered = set()
        for repeat, (label, index, files) in enumerate(defects(case), 1):
            covered.add(index)
            rows.append(
                control(case, False)
                | {
                    "variant": label,
                    "target": case.criteria[index],
                    "repeat": repeat,
                    "files": files,
                }
            )
        if covered != set(range(len(case.criteria))):
            raise ValueError(f"{case.id} missing control coverage")
    result = _report(rows, synthetic=True)
    result["limits"].insert(
        0, "Synthetic controls only. All pipeline outcomes are simulated."
    )
    for row in result["runs"]:
        failed = row["failed_criteria"]
        if failed is None or (
            row["target"] not in failed if row["target"] else bool(failed)
        ):
            raise ValueError(
                f"{row['case']} {row['variant']} unexpected control result: {failed}"
            )
    return result


def _report(rows: list[dict], *, synthetic: bool = False) -> dict:
    details = []
    for row in rows:
        case = _CASES[row["case"]]
        detail = {
            k: row.get(k)
            for k in (
                "case",
                "input_sha256",
                "profile",
                "repeat",
                "budget",
                "classified",
                "successful",
                "repairs",
                "approved",
                "seconds",
                "cost_usd",
                "failure",
            )
        }
        detail["expected"] = case.strategy
        if "task_id" in row:
            detail.update(task_id=row["task_id"], order=row.get("order"))
        if synthetic:
            detail.update(
                variant=row.get("variant", "reference"), target=row.get("target")
            )
        detail["failed_criteria"] = None
        detail["unchecked_reason"] = None
        if row.get("files") is None:
            detail["unchecked_reason"] = row["failure"]
        else:
            try:
                examples = {}
                detail["failed_criteria"] = list(
                    assess(case, row["files"], counterexamples=examples)
                )
                if examples:
                    detail["counterexamples"] = examples
            except (Unchecked, OSError) as exc:
                detail["unchecked_reason"] = str(exc)
        details.append(detail)
    return summarize(details)


def summarize(details: list[dict]) -> dict:
    """Aggregate graded observations without importing or executing a submission."""
    totals = defaultdict(list)
    groups = defaultdict(list)
    strategies = defaultdict(list)
    cases = defaultdict(list)
    for detail in details:
        profile, strategy = detail["profile"], detail["expected"]
        groups[profile, strategy].append(detail)
        strategies[strategy].append(detail)
        totals[profile].append(detail)
        cases[profile, detail["case"]].append(detail)

    def summaries(grouped: dict) -> dict:
        result: dict = {}
        for (profile, key), group in grouped.items():
            result.setdefault(profile, {})[key] = _stats(group)
        return result

    return {
        "quality_version": QUALITY_VERSION,
        "limits": [
            "Rates are [numerator, denominator]. Zero denominators are undefined.",
            "Only supplied snapshots were checked. Missing costs are excluded from totals.",
            "Finite probes and fixed rubrics do not establish general model quality.",
        ],
        "total": _stats(details),
        "strategy_totals": {key: _stats(group) for key, group in strategies.items()},
        "profiles": summaries(groups),
        "by_case": summaries(cases),
        "profile_totals": {profile: _stats(group) for profile, group in totals.items()},
        "false_approvals": [
            r for r in details if r["approved"] and r["failed_criteria"]
        ],
        "runs": details,
    }
