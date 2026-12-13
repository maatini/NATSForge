"""Reproducible, paired comparisons of finished runs. No pipeline launch."""

import json

import pytest

from scripts.quality.catalog import CASES
from scripts.quality.checks import reference
from scripts.quality.report import compare, control, prepare


def test_independent_assessment_denominator_and_repeats():
    case = CASES[0]
    rows = [control(case, good=True) | {"repeat": i} for i in range(1, 5)]
    for row in rows:
        row["budget"]["repairs"] = 1
    rows[0].update(files=reference(case, False), cost_usd=None)
    rows[1].update(repairs=1, seconds=6, cost_usd=1.5)
    rows[2].update(files=None, successful=False, approved=False, failure="timeout", classified=None)
    rows[3].update(
        approved=False, successful=False, classified="docs", files=reference(case, False)
    )
    result = compare(rows)
    stats = result["profiles"]["positive"]["implement"]
    assert stats["false_approvals"] == [1, 2]
    assert stats["acceptance"] == [1, 3]
    assert stats["classified"] == [2, 4]
    assert stats["first_pass"] == [1, 4] and stats["final_pass"] == [2, 4]
    assert stats["failures"] == 1 and stats["rework"] == [1, 4]
    assert stats["unknown_costs"] == 1 and stats["cost_usd"] == 1.5
    assert result["by_case"]["positive"][case.id]["seconds_range"] == [0, 6]
    assert result["false_approvals"][0]["failed_criteria"] == [case.criteria[0], case.criteria[3]]


@pytest.mark.parametrize(
    "change",
    [
        {"repeat": 2},
        {"budget": {"turns": 2}},
        {"input_sha256": "bad"},
        {"cost_usd": -1},
        {"seconds": float("nan")},
        {"successful": "no"},
        {"files": None},
        {"failure": "timeout"},
        {"profile": "positive"},
    ],
)
def test_unpaired_or_inconsistent_rows_are_refused(change):
    rows = [control(CASES[0], good=flag) for flag in (True, False)]
    rows[1].update(change)
    with pytest.raises(ValueError):
        compare(rows)


def test_pilot_materialization_separates_inputs_and_answers(tmp_path):
    root = tmp_path / "pilot"
    prepare(root, CASES[:10])
    assert (root / "search-v4" / "repo" / "solution.py").read_text() == CASES[0].baseline[
        "solution.py"
    ]
    assert set(p.name for p in (root / "search-v4").iterdir()) == {"ticket.md", "repo"}
    manifest = json.loads((root / "manifest.json").read_text())
    assert len(manifest) == 10
    assert manifest[0]["input_sha256"] == control(CASES[0], True)["input_sha256"]
    with pytest.raises(FileExistsError):
        prepare(root, CASES[:10])


def test_compare_cli_reports_incomplete_evidence_separately(tmp_path, capsys):
    from scripts.quality.__main__ import main

    row = control(CASES[0], True)
    row.update(files=None, successful=False, approved=True, failure="snapshot unavailable")
    source = tmp_path / "runs.json"
    source.write_text(json.dumps([row]))
    main(["compare", str(source)])
    report = json.loads(capsys.readouterr().out)
    stats = report["profiles"]["positive"]["implement"]
    assert stats["unchecked_approvals"] == 1
    assert stats["false_approvals"] == stats["acceptance"] == [0, 0]
    assert stats["acceptance_sd"] is None
    assert not report["false_approvals"]


def test_over_budget_repairs_cannot_enter_paired_comparison():
    with pytest.raises(ValueError, match="repair"):
        compare([control(CASES[0], True) | {"repairs": 1}])


def test_version_and_distinct_failed_criteria_for_all_runs(tmp_path):
    case = CASES[0]
    root = tmp_path / "pilot"
    prepare(root, CASES[:1])
    manifest = json.loads((root / "manifest.json").read_text())
    row = control(case, True)
    row["files"] = {"solution.py": "def search(items, query):\n    return []\n"}
    report = compare([row])
    assert manifest[0]["quality_version"] == report["quality_version"] == 4
    assert report["runs"][0]["failed_criteria"] == list(case.criteria[:2] + case.criteria[3:5])
    assert report["profiles"]["positive"]["implement"]["failed_criteria"][case.criteria[0]] == 1
    with pytest.raises(ValueError, match="unknown case"):
        compare([row | {"case": "search-v1"}])


def test_probe_timeout_is_not_a_false_approval(monkeypatch):
    import subprocess

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("probe", 4)

    monkeypatch.setattr("scripts.quality.checks.subprocess.run", timeout)
    result = compare([control(CASES[0], True)])
    stats = result["profiles"]["positive"]["implement"]
    assert stats["unchecked"] == stats["unchecked_approvals"] == 1
    assert stats["acceptance"] == stats["false_approvals"] == [0, 0]
    assert result["runs"][0]["failed_criteria"] is None
    assert "timeout" in result["runs"][0]["unchecked_reason"]


def _protocol_config():
    from orchestrator.models import LLM_ROLES

    return {
        "commit": "a" * 40,
        "profiles": {
            name: {role: {"model": f"example-{name}", "effort": "high"} for role in LLM_ROLES}
            for name in ("left", "right")
        },
        "budget": {"turns": 40, "timeout": 600, "repairs": 2},
        "limit_usd": 0,
    }


@pytest.mark.parametrize("full,count", [(False, 20), (True, 180)])
def test_prepare_optional_offline_protocol(tmp_path, full, count):
    from scripts.quality.__main__ import main

    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps(_protocol_config()))
    root = tmp_path / "inputs"
    main(["prepare", str(root), "--protocol", str(settings), *(["--full"] if full else [])])
    protocol = json.loads((root / "protocol.json").read_text())
    assert protocol["quality_version"] == 4 and protocol["strategy_version"] == 3
    assert protocol["commit"] == "a" * 40
    assert protocol["settings"] == {
        "strategy": "auto",
        "review_mode": "strict",
        "apply": False,
        "cleanup": False,
    }
    slots = protocol["schedule"]
    assert len({slot["task_id"] for slot in slots}) == len(slots) == count
    assert [s["profile"] for s in slots[:4]] == ["left", "right", "right", "left"]
    assert {s["repeat"] for s in slots} == ({1, 2, 3} if full else {1})
    assert slots[0]["input_sha256"] == control(CASES[0], True)["input_sha256"]
    assert all("profiles" not in p.read_text() for p in root.glob("*/ticket.md"))


def test_protocol_checks_completeness_order_and_effective_budgets_before_execution(tmp_path):
    root = tmp_path / "pilot"
    prepare(root, CASES[:10], protocol=_protocol_config())
    plan = json.loads((root / "protocol.json").read_text())
    run = dict(
        files=None,
        classified=None,
        approved=False,
        successful=False,
        repairs=0,
        failure="no result",
        budget=plan["budget"],
        seconds=2,
        cost_usd=0,
    )
    rows = [slot | run for slot in plan["schedule"]]
    report = compare(rows, protocol=plan)
    assert report["protocol"]["cost_status"] == "exhausted"
    assert report["runs"][0]["task_id"] == rows[0]["task_id"]
    rows[0]["cost_usd"] = None
    assert compare(rows, protocol=plan)["protocol"]["cost_status"] == "unknown"
    for altered in (
        rows[:-2],
        [rows[1], rows[0], *rows[2:]],
        [row | {"budget": row["budget"] | {"turns": 10}} for row in rows],
        [rows[0] | {"task_id": "unplanned"}, *rows[1:]],
    ):
        with pytest.raises(ValueError, match="protocol"):
            compare(altered, protocol=plan)


@pytest.mark.parametrize(
    "invalid",
    [
        {"commit": "HEAD"},
        {"limit_usd": -1},
        {"api_key": "do not export"},
        {"profiles": {"a": {}, "b": {}}},
        {"budget": {"turns": 10}},
    ],
)
def test_protocol_rejects_incomplete_or_extra_settings_before_export(tmp_path, invalid):
    root = tmp_path / "invalid"
    with pytest.raises(ValueError):
        prepare(root, CASES[:10], protocol=_protocol_config() | invalid)
    assert not root.exists()


def test_unchecked_partial_runs_are_counted_per_profile():
    rows = [control(case, True) for case in CASES[3:5]]
    rows[0].update(files=None, successful=False, approved=True, failure="snapshot missing")
    result = compare(rows)
    total = result["profile_totals"]["positive"]
    assert total["unchecked"] == total["unchecked_approvals"] == 1
    assert total["acceptance"] == [1, 1]
    assert total["false_approvals"] == [0, 0]
    with pytest.raises(ValueError, match="version"):
        compare([row | {"quality_version": 1} for row in rows])


def test_cost_and_duration_include_unsuccessful_attempts():
    good = control(CASES[0], True) | {"seconds": 2.0, "cost_usd": 1.0}
    bad = good | {"repeat": 2, "seconds": 4.0, "cost_usd": 0.5, "files": reference(CASES[0], False)}
    stats = compare([good, bad])["profile_totals"]["positive"]
    assert stats["cost_per_accepted_usd"] == 1.5
    assert stats["seconds_per_accepted"] == 6.0
    assert stats["accepted_without_repair"] == [1, 2]
    no_pass = compare([bad | {"repeat": 1}])["profile_totals"]["positive"]
    assert no_pass["cost_per_accepted_usd"] is no_pass["seconds_per_accepted"] is None
    unknown = compare([good | {"cost_usd": None}])["profile_totals"]["positive"]
    assert unknown["cost_per_accepted_usd"] is None


def test_one_delivery_and_nine_timeouts():
    good = control(CASES[0], True)
    rows = [good] + [
        good
        | dict(
            repeat=i,
            successful=False,
            approved=False,
            failure="timeout",
            files=None,
            cost_usd=None,
        )
        for i in range(2, 11)
    ]
    report = compare(rows)
    for stats in (
        report["total"],
        report["strategy_totals"]["implement"],
        report["profile_totals"]["positive"],
        report["profiles"]["positive"]["implement"],
    ):
        assert stats["end_to_end"] == stats["checkability"] == [1, 10]
        assert stats["end_to_end_without_repair"] == [1, 10]
        assert stats["acceptance"] == [1, 1]
        assert stats["cost_per_delivery_usd"] is None
    assert compare(rows[1:])["total"]["acceptance"] == [0, 0]
    good.update(repairs=1, budget={"turns": 5, "repairs": 1, "timeout": 10})
    assert compare([good])["total"]["end_to_end_without_repair"] == [0, 1]
    good.update(successful=False, approved=False)
    stats = compare([good])["total"]
    assert stats["acceptance"] == [1, 1] and stats["end_to_end"] == [0, 1]
    assert stats["seconds_per_delivery"] is None


def test_duplicate_task_id_even_across_profiles():
    with pytest.raises(ValueError, match="task_id"):
        compare([control(CASES[0], ok) | {"task_id": "same"} for ok in (True, False)])


def test_report_identifies_reproducible_strip_counterexample():
    row = control(CASES[0], True)
    source = row["files"]["solution.py"]
    row["files"]["solution.py"] = source.replace("s.casefold()", "s.strip().casefold()")
    output = json.loads(json.dumps(compare([row])))
    assert output["runs"][0]["counterexamples"][CASES[0].criteria[0]] == [
        [" a", "a"],
        " ",
    ]
    assert output["total"]["end_to_end"] == [0, 1]
