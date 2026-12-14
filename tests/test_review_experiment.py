"""Independent scenario checks and shadow-only reviewer protocol."""

import copy
from itertools import product

import pytest

from scripts.quality.catalog import CASES
from scripts.quality.examples import defects, reference
from scripts.quality.review_cases import MERGE, comparison
from scripts.quality.review_experiment import aggregate, optimistic, schedule, score
from scripts.quality.review_scenarios import observe


@pytest.mark.parametrize("case", MERGE, ids=lambda c: c.name)
def test_independent_execution_has_positive_and_negative_controls(case):
    good = observe(case, reference(case, True))
    assert good and set(good.values()) == {"VERIFIED"}
    assert set(good) <= comparison(case)["sources"].keys()
    bad = [
        files
        for label, _, files in defects(case)
        if label in ("boundary", "empty", "wrong-command")
    ]
    assert len(bad) == 1 and "FAILED" in observe(case, bad[0]).values()


@pytest.fixture(scope="module")
def trial():
    from scripts.quality.review_gate import calibration

    return schedule(calibration((CASES[0],)))


def test_schedule_paired_no_labels_in_requests_and_no_stale_context(trial):
    rows = trial["schedule"]
    assert len(rows) == 5 * 4 * 3
    assert len({r["task"] for r in rows}) == len(rows)
    assert all(not {"failed", "variant", "technical"} & set(r) for r in rows)
    assert {r["arm"] for r in rows} == set("ABCD")
    assert all(bool(r["observed"]) == (r["arm"] in "CD") for r in rows)
    assert all(sum(r["budget"].values()) == 40 for r in rows)
    for r in rows:
        assert len(r["criteria"]) == 1 if r["arm"] == "A" else len(r["criteria"]) > 1
    bad_plan = copy.deepcopy(trial)
    bad_plan["schedule"][0]["arm"] = "Z"
    with pytest.raises(ValueError):
        score(bad_plan, optimistic(trial))


def test_metrics_include_nondecisions_and_reject_missing_or_reordered_rows(trial):
    runs = optimistic(trial)
    stats = score(trial, runs)["arms"]
    assert stats["A"]["false_acceptance"] == [12, 12]
    assert stats["A"]["false_approvals"] == [12, 15]
    assert stats["D"]["false_acceptance"][0] < 12
    assert stats["D"]["correct_pass"] == [3, 3]
    assert stats["A"]["false_rejection"] == [0, 3]
    assert stats["A"]["precision"] == [0, 0]
    with pytest.raises(ValueError):
        score(trial, runs[:-1])
    with pytest.raises(ValueError):
        score(trial, runs[::-1])
    runs[0]["reviews"] = {}
    assert score(trial, runs)["arms"][trial["schedule"][0]["arm"]]["unavailable"] == [
        1,
        15,
    ]


def test_binding_and_wrong_or_missing_test_reference_never_pass(trial):
    runs = optimistic(trial)
    request, row = next(
        (p, r)
        for p, r in zip(trial["schedule"], runs, strict=True)
        if p["arm"] == "D" and "FAILED" not in p["observed"].values()
    )
    for key in (
        "gate_id",
        "task",
        "repeat",
        "baseline",
        "changeset_hash",
        "contract_hash",
        "version",
    ):
        assert (
            aggregate(dict(request, **{key: "other"}), row["reviews"]) == "unavailable"
        )
    for refs in ({}, {"behavior-2-1": "invented"}):
        invalid = copy.deepcopy(row["reviews"])
        invalid["acceptance"]["references"] = refs
        assert aggregate(request, invalid) == "unavailable"
    incomplete = copy.deepcopy(row["reviews"])
    incomplete["acceptance"]["results"] = {}
    assert aggregate(request, incomplete) == "unavailable"


def test_verdict_cross_product(trial):
    request, row = next(
        (p, r)
        for p, r in zip(trial["schedule"], optimistic(trial), strict=True)
        if p["arm"] == "D" and "FAILED" not in p["observed"].values()
    )
    priority = ["unavailable", "rejected", "needs_human", "passed"]
    for left, right in product(priority, repeat=2):
        reviews = copy.deepcopy(row["reviews"])
        reviews["code"]["verdict"] = left
        reviews["acceptance"]["verdict"] = right
        assert aggregate(request, reviews) == min([left, right], key=priority.index)


def test_invalid_evidence_and_swapped_roles_block(trial):
    idx = next(i for i, req in enumerate(trial["schedule"]) if req["arm"] == "D")
    request = trial["schedule"][idx]
    reviews = optimistic(trial)[idx]["reviews"]
    assert (
        aggregate(request, dict(reviews, code=reviews["acceptance"])) == "unavailable"
    )
    assert aggregate(dict(request, observed={}), reviews) == "unavailable"
    for key, val in [
        ("tokens", -1),
        ("seconds", float("nan")),
        ("cost_usd", None),
        ("cost_usd", 1),
    ]:
        rows = optimistic(trial)
        rows[0][key] = val
        with pytest.raises(ValueError):
            score(trial, rows)


def test_probe_timeout_cannot_be_a_verdict(monkeypatch):
    from scripts.quality.checks import Unchecked

    def timeout(*args, **kwargs):
        raise Unchecked("probe timeout")

    monkeypatch.setattr("scripts.quality.review_scenarios._run", timeout)
    with pytest.raises(Unchecked):
        observe(CASES[0], reference(CASES[0], True))


def test_cli_trial_never_accepts_modified_controls(tmp_path, capsys, monkeypatch):
    import hashlib
    import json

    from scripts.quality import __main__ as review_gate
    from scripts.quality.__main__ import main
    from scripts.quality.review_gate import calibration

    case = CASES[3]
    report = calibration((case,))
    monkeypatch.setattr(review_gate, "calibration", lambda: report)
    main(["review-controls"])
    raw = capsys.readouterr().out.encode()
    path = tmp_path / "report.json"
    path.write_bytes(raw)
    args = ["review-trial", str(path), "--sha256", hashlib.sha256(raw).hexdigest()]
    main(args)
    result = json.loads(capsys.readouterr().out)
    assert (
        result["arms"]["D"]["runs"] == 24
        and result["scope"] == "synthetic calibration only"
    )
    assert len(result["counterexamples"]) == 7
    path.write_bytes(raw.replace(b"passed", b"rejected"))
    with pytest.raises(SystemExit):
        main(args)
