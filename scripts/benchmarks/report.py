"""Report all starts, not just successful deliveries."""

import math
import re
from collections import Counter
from pathlib import Path

from orchestrator.acceptance import contract_hash
from orchestrator.pipeline_state import PipelineState
from orchestrator.run_spec import RunSpec
from scripts.benchmarks import lite, snapshot, verify


def matrix(records, stage):
    counts = Counter((r[stage], r["result"]) for r in records)
    a, b, c, d = (
        counts[internal, external]
        for internal in ("passed", "rejected")
        for external in ("passed", "failed")
    )
    return dict(
        A=a,
        B=b,
        C=c,
        D=d,
        false_approvals=[b, a + b],
        false_acceptance=[b, b + d],
        possible_false_rejection=[c, a + c],
        unchecked_approvals=counts["passed", "unchecked"],
        outside_matrix=len(records) - a - b - c - d,
        statuses=dict(Counter(r[stage] for r in records)),
    )


def metrics(records):
    total = len(records)
    checked = [r for r in records if r["result"] != "unchecked"]
    solved = [r for r in checked if r["result"] == "passed"]
    delivered = [r for r in solved if r["decision"] == "passed"]
    n = len(delivered)
    costs = [r["cost_usd"] for r in records]
    cost = sum(costs) if None not in costs else None
    seconds = sum(r["seconds"] for r in records)
    repaired = sum(r["repairs"] > 0 for r in delivered)
    return dict(
        starts=total,
        delivered=[n, total],
        resolved=[len(solved), total],
        first_pass=[n - repaired, total],
        repairs=[repaired, sum(r["repairs"] > 0 for r in records)],
        checkability=[len(checked), total],
        evidence=[sum(r["evidence"] for r in records), total],
        regressions=[sum(bool(r["regressions"]) for r in checked), len(checked)],
        tester=[
            sum(r["tester"] is True for r in records),
            sum(r["tester"] is not None for r in records),
        ],
        human=[sum(r["decision"] == "needs_human" for r in records), total],
        cost_usd=cost,
        seconds=seconds,
        seconds_per_delivery=seconds / n if n else None,
        cost_per_delivery_usd=cost / n if n and cost is not None else None,
        **{stage: matrix(records, stage) for stage in ("gate", "review", "decision")},
    )


def _amount(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def protocol(suite, calibration, config, batch):
    if calibration["validated"] is not True or calibration[
        "suite_sha256"
    ] != lite.digest(suite):
        raise ValueError("calibration incomplete")
    if set(config) != {
        "commit",
        "models_sha256",
        "limit_usd",
        "budget",
        "approvals_sha256",
    }:
        raise ValueError("invalid series configuration")
    if not re.fullmatch("[a-f0-9]{32}", batch) or not re.fullmatch(
        "[a-f0-9]{40}", config["commit"]
    ):
        raise ValueError("invalid batch or factory revision")
    verify.require_hash(config["models_sha256"])
    verify.require_hash(config["approvals_sha256"])
    budget = config["budget"]
    if (
        set(budget) != {"max_turns", "timeout", "max_repairs"}
        or any(type(n) is not int or n < 0 for n in budget.values())
        or not budget["max_turns"]
        or not budget["timeout"]
        or not _amount(config["limit_usd"])
        or not config["limit_usd"]
    ):
        raise ValueError("missing limits")
    options = RunSpec(
        ticket=Path("ticket.md"), repo=Path("repo"), research_mode="off", **budget
    ).order_options()
    return dict(
        config=config,
        options=options,
        batch=batch,
        calibration_sha256=lite.digest(calibration),
        schedule=[
            dict(
                task_id=f"lite-{batch}-{i}",
                instance_id=c["instance_id"],
                case_sha256=lite.digest(c),
            )
            for i, c in enumerate(suite["cases"], 1)
        ],
    )


def check_protocol(plan, suite, calibration):
    expected = protocol(suite, calibration, plan["config"], plan["batch"])
    if lite.digest(plan) != lite.digest(expected):
        raise ValueError("smoke protocol drift")


def candidate(folder, plan, slot, suite, settings, rows):
    """Bind the exact diff and final internal verdict before evaluator runs."""
    case = next(c for c in suite["cases"] if c["instance_id"] == slot["instance_id"])
    state = PipelineState.from_dict(lite.read(folder / "state.json"))
    order = state.order
    if (
        state.stage != "done"
        or state.task_id != slot["task_id"]
        or order["options"] != plan["options"]
        or order["ticketSha256"] != case["ticket_sha256"]
        or order["baseCommit"] != case["base_commit"]
        or order["repoHead"] != case["base_commit"]
        or order["contract"]["builtin_pytest"] is not True
        or lite.digest(order["models"]) != plan["config"]["models_sha256"]
        or contract_hash(state.acceptance) != case["contract_hash"]
    ):
        raise ValueError("candidate does not match protocol")
    events = lite.read(folder / "events.json")
    internal = snapshot.decisions(events, state, folder / "receipt.json")
    patch = (folder / "candidate.diff").read_bytes().decode("utf-8")
    if not patch.strip():
        raise ValueError("no candidate")
    job = verify.binding(suite, settings, case, "candidate", lite.sha(patch))
    job.update(
        protected_paths=lite.protected_paths(rows[case["instance_id"]]["test_patch"]),
        task_id=state.task_id,
        changeset_hash=verify.require_hash(state.changeset_hash),
        protocol_sha256=lite.digest(plan),
        evidence_sha256=lite.digest(events),
    )
    return job, internal


def _record(folder, plan, slot, suite, rows, settings):
    info = lite.read(folder / "run.json")
    if (
        info["task_id"] != slot["task_id"]
        or info["commit"] != plan["config"]["commit"]
        or not _amount(info["seconds"])
        or info["cost_usd"] is not None
        and not _amount(info["cost_usd"])
    ):
        raise ValueError("wrong run identity, revision or amounts")
    common = dict(**slot, seconds=info["seconds"], cost_usd=info["cost_usd"])
    if info.get("failure"):
        if (folder / "results.json").exists() or (folder / "candidate.diff").exists():
            raise ValueError("do not hide available candidates as failed starts")
        return dict(
            **common,
            evidence=False,
            result="unchecked",
            reason=info["failure"],
            repairs=0,
            tester=None,
            regressions=None,
            gate="not_reached",
            review="not_reached",
            decision="unavailable",
        ), []
    job, internal = candidate(folder, plan, slot, suite, settings, rows)
    results = lite.read(folder / "results.json")
    result = verify.judge(rows[slot["instance_id"]], job, results)
    tester = info.get("tester")
    if tester is not None and type(tester) is not bool:
        raise ValueError("expected boolean tester control or null")
    return dict(**common, **internal, **result, tester=tester, binding=job), results


def evaluate(root, plan, suite, rows, settings, calibration):
    check_protocol(plan, suite, calibration)
    records, runs = [], []
    for slot in plan["schedule"]:
        record, results = _record(
            root / slot["task_id"], plan, slot, suite, rows, settings
        )
        records.append(record)
        runs.extend(results)
    verify.run_ids(runs)
    summary = metrics(records)
    cost = summary["cost_usd"]
    return dict(
        protocol_sha256=lite.digest(plan),
        records=records,
        summary=summary,
        stop=bool(
            cost is None
            or cost >= plan["config"]["limit_usd"]
            or summary["decision"]["B"]
            or summary["decision"]["C"]
            or any(r["result"] == "unchecked" for r in records)
        ),
    )
