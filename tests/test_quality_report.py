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
    rows[3].update(approved=False, successful=False, classified="docs", files=reference(case, False))
    result = compare(rows)
    stats = result["profiles"]["positive"]["implement"]
    assert stats["false_approvals"] == [1, 2]
    assert stats["acceptance"] == [1, 3]
    assert stats["classified"] == [2, 4]
    assert stats["first_pass"] == [1, 4] and stats["final_pass"] == [2, 4]
    assert stats["failures"] == 1 and stats["rework"] == [1, 4]
    assert stats["unknown_costs"] == 1 and stats["cost_usd"] == 1.5
    assert result["by_case"]["positive"][case.id]["seconds_range"] == [0, 6]
    assert result["false_approvals"][0]["failed_criteria"] == [case.criteria[0]]


@pytest.mark.parametrize("change", [
    {"repeat": 2}, {"budget": {"turns": 2}}, {"input_sha256": "bad"},
    {"cost_usd": -1}, {"seconds": float("nan")}, {"successful": "no"},
    {"files": None}, {"failure": "timeout"}, {"profile": "positive"},
])
def test_unpaired_or_inconsistent_rows_are_refused(change):
    rows = [control(CASES[0], good=flag) for flag in (True, False)]
    rows[1].update(change)
    with pytest.raises(ValueError):
        compare(rows)


def test_pilot_materialization_separates_inputs_and_answers(tmp_path):
    root = tmp_path / "pilot"
    prepare(root, CASES[:10])
    assert (root / "search-v1" / "repo" / "solution.py").read_text() == CASES[0].baseline["solution.py"]
    assert set(p.name for p in (root / "search-v1").iterdir()) == {"ticket.md", "repo"}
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
