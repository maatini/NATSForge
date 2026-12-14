"""Offline paired review experiment. No factory evidence, provider calls or release path."""

import math
from collections import defaultdict

from orchestrator.acceptance import contract_for
from orchestrator.outcome import acceptance_review
from scripts.quality.catalog import QUALITY_VERSION
from scripts.quality.review_cases import (
    MERGE,
    REVIEW_VERSION,
    candidate_set,
    comparison,
    digest,
)
from scripts.quality.review_scenarios import observe

ARMS = "ABCD"


def _controls(report: dict):
    if (
        report["review_version"] != REVIEW_VERSION
        or report["quality_version"] != QUALITY_VERSION
    ):
        raise ValueError("incompatible control version")
    cases = {c.id: c for c in MERGE}
    seen = set()
    rows = iter(report["candidates"])
    for table in report["tables"]:
        case = cases[table["case"]]
        if table != comparison(case) or case.id in seen:
            raise ValueError("invalid calibration table")
        seen.add(case.id)
        for variant, _, files in candidate_set(case):
            row = next(rows, None)
            if (
                not row
                or (row["case"], row["variant"], row["snapshot"])
                != (case.id, variant, digest(files))
                or not row["synthetic"]
            ):
                raise ValueError("missing or mismatched fixture")
            if row["gate"] == "passed":
                if row["exit_code"] != 0:
                    raise ValueError("inconsistent fixture gate")
                yield case, table, row, files
            elif row["gate"] not in ("not_reached", "rejected"):
                raise ValueError("unknown gate status")
    if not seen or next(rows, None) is not None:
        raise ValueError("unexpected calibration scope")


def schedule(report: dict) -> dict:
    """Use only gate-passing calibration snapshots. The answer key stays with the operator."""
    requests = []
    answers = {}
    for i, (case, table, row, files) in enumerate(_controls(report)):
        pair = digest([case.id, row["snapshot"]])
        if pair in answers:
            raise ValueError("duplicate candidate")
        answers[pair] = dict(
            case=case.id,
            strategy=case.strategy,
            variant=row["variant"],
            defects=row["failed"] + row["technical"],
        )
        observed = observe(case, files)
        if not observed or not observed.keys() <= table["sources"].keys():
            raise ValueError("missing or unidentified scenario")
        original = contract_for(case.ticket.encode(), case.strategy)
        proposal = contract_for(table["proposal"].encode(), case.strategy)
        for repeat in range(1, 4):
            offset = (i + repeat - 1) % 4
            for arm in ARMS[offset:] + ARMS[:offset]:
                task = digest([REVIEW_VERSION, pair, arm, repeat])
                contract = table["original_hash" if arm == "A" else "proposal_hash"]
                # This ID denotes a local fixture, never a JetStream gate event.
                gate_id = digest([task, contract, row["changeset_hash"]])
                requests.append(
                    dict(
                        version=REVIEW_VERSION,
                        task=task,
                        pair=pair,
                        arm=arm,
                        repeat=repeat,
                        gate_id=gate_id,
                        changeset_hash=row["changeset_hash"],
                        baseline=digest(case.baseline),
                        contract_hash=contract,
                        criteria=(original if arm == "A" else proposal)["criteria"],
                        observed=observed if arm in "CD" else {},
                        budget={"code": 20, "acceptance": 20}
                        if arm == "D"
                        else {"combined": 40},
                    )
                )
    plan = dict(
        scope="synthetic calibration only",
        schedule=requests,
        answers=answers,
        controls_hash=digest(report),
        limit_usd=0,
    )
    return dict(plan, checksum=digest(plan))


def _references(request: dict) -> dict:
    binding = digest(request)
    return {k: digest([binding, k, v]) for k, v in request["observed"].items()}


def optimistic(plan: dict) -> list[dict]:
    """Counterfactual all-pass double, intentionally blind to defects."""
    rows = []
    for request in plan["schedule"]:
        reviews = {}
        for role in request["budget"]:
            review = dict(binding=digest([role, request]), verdict="passed")
            if role != "code":
                review["results"] = {c["id"]: "VERIFIED" for c in request["criteria"]}
                review["references"] = _references(request)
            reviews[role] = review
        rows.append(
            dict(
                task=request["task"],
                reviews=reviews,
                findings=[],
                tokens=0,
                seconds=0,
                cost_usd=0,
            )
        )
    return rows


def aggregate(request: dict, reviews: dict) -> str:
    """Shadow verdict only. Trusted scenario observations never come from the reviews."""
    roles = {"code", "acceptance"} if request["arm"] == "D" else {"combined"}
    evidence = request["observed"]
    if (
        not isinstance(reviews, dict)
        or set(reviews) != roles
        or bool(evidence) != (request["arm"] in "CD")
        or any(v not in ("VERIFIED", "FAILED") for v in evidence.values())
    ):
        return "unavailable"
    verdicts = []
    for role, review in reviews.items():
        if not isinstance(review, dict) or review.get("binding") != digest(
            [role, request]
        ):
            return "unavailable"
        verdict = review.get("verdict")
        if verdict not in ("passed", "needs_human", "rejected"):
            return "unavailable"
        if role != "code":
            if review.get("references") != _references(request):
                return "unavailable"
            # Require all IDs even on rejection in this comparison protocol.
            result = acceptance_review(
                request["criteria"], review.get("results"), "passed"
            )
            if result == "unavailable":
                return "unavailable"
            verdicts.append(result)
        verdicts.append(verdict)
    if "FAILED" in evidence.values() or "rejected" in verdicts:
        return "rejected"
    return "needs_human" if "needs_human" in verdicts else "passed"


def _stats(group: list) -> dict:
    count = len(group)
    bad = sum(bool(g["defects"]) for g in group)
    passed = [g for g in group if g["verdict"] == "passed"]
    wrong = sum(bool(g["defects"]) for g in passed)
    confirmed = sum(len(set(g["defects"]) & set(g["findings"])) for g in group)
    return dict(
        runs=count,
        false_acceptance=[wrong, bad],
        false_approvals=[wrong, len(passed)],
        false_rejection=[
            sum(not g["defects"] and g["verdict"] == "rejected" for g in group),
            count - bad,
        ],
        correct_pass=[len(passed) - wrong, count - bad],
        needs_human=[sum(g["verdict"] == "needs_human" for g in group), count],
        unavailable=[sum(g["verdict"] == "unavailable" for g in group), count],
        precision=[confirmed, sum(len(set(g["findings"])) for g in group)],
        recall=[confirmed, sum(len(set(g["defects"])) for g in group)],
        tokens=sum(g["tokens"] for g in group),
        seconds=math.fsum(g["seconds"] for g in group),
        cost_usd=math.fsum(g["cost_usd"] for g in group),
    )


def score(plan: dict, rows: list[dict]) -> dict:
    """Score operator-matched finding IDs; no free-text similarity judgments."""
    if digest({k: v for k, v in plan.items() if k != "checksum"}) != plan["checksum"]:
        raise ValueError("plan checksum mismatch")
    groups = defaultdict(list)
    strategies = defaultdict(lambda: defaultdict(list))
    counterexamples = {}
    for req, row in zip(plan["schedule"], rows, strict=True):
        if req["task"] != row["task"]:
            raise ValueError("missing or reordered result")
        if not isinstance(row["findings"], list) or not all(
            isinstance(s, str) and s for s in row["findings"]
        ):
            raise ValueError("invalid finding IDs")
        if type(row["tokens"]) is not int or any(
            type(row[k]) not in (int, float) or not math.isfinite(row[k]) or row[k] < 0
            for k in ("tokens", "seconds", "cost_usd")
        ):
            raise ValueError("unknown or invalid costs")
        answer = plan["answers"][req["pair"]]
        scored = dict(
            row, defects=answer["defects"], verdict=aggregate(req, row["reviews"])
        )
        if answer["defects"] and scored["verdict"] == "passed":
            example = counterexamples.setdefault(req["pair"], dict(answer, passes={}))
            example["passes"].setdefault(req["arm"], []).append(req["repeat"])
        groups[req["arm"]].append(scored)
        strategies[answer["strategy"]][req["arm"]].append(scored)
    if math.fsum(r["cost_usd"] for r in rows) > plan["limit_usd"]:
        raise ValueError("offline trial only")
    return dict(
        scope=plan["scope"],
        plan_hash=plan["checksum"],
        counterexamples=list(counterexamples.values()),
        arms={k: _stats(v) for k, v in groups.items()},
        strategies={
            s: {k: _stats(v) for k, v in arms.items()} for s, arms in strategies.items()
        },
    )
