"""Offline review calibration must never turn labels into factory approvals."""

import pytest

from orchestrator.acceptance import contract_for, contract_hash
from scripts.quality.catalog import CASES
from scripts.quality.examples import defects, reference
from scripts.quality.review_cases import MERGE, candidate_set, comparison
from scripts.quality.review_gate import calibration, check_candidate


def test_traceability_for_all_merge_tickets_only():
    assert len(MERGE) == 18
    tables = [comparison(c) for c in MERGE]
    assert sum(len(t["mapping"]) for t in tables) == 78
    for case, table in zip(MERGE, tables, strict=True):
        a = contract_for(case.ticket.encode(), case.strategy)
        b = contract_for(table["proposal"].encode(), case.strategy)
        assert a["paths"] == b["paths"]
        assert contract_hash(a) == table["original_hash"] != table["proposal_hash"]
        assert contract_hash(b) == table["proposal_hash"]
        assert all(
            c["required"] and not c["id"].startswith("line-") for c in b["criteria"]
        )
        ids = {c["id"] for c in b["criteria"]}
        assert set(table["sources"]) == ids
        assert all(source in case.ticket for source in table["sources"].values())
        assert [x["criterion"] for x in table["mapping"]] == list(case.criteria)
        for item in table["mapping"]:
            assert item["negative"] and item["positive"] == "reference"
            assert set(item["ids"]) <= ids and item["ids"] and item["method"]
        assert len({name for name, *_ in candidate_set(case)}) == len(
            list(candidate_set(case))
        )
    assert len(tables[0]["mapping"][0]["ids"]) >= 3
    assert tables[0]["mapping"][3]["assumption"]
    with pytest.raises(ValueError):
        comparison(CASES[1])


def test_real_red_gate_and_independent_findings():
    case = CASES[0]
    variants = dict((name, files) for name, _, files in defects(case))
    for name in ("missing-tests", "ineffective-test"):
        assert check_candidate(case, variants[name])["gate"] == "not_reached"
    assert check_candidate(case, variants["ordinary"])["gate"] == "rejected"
    report = calibration((case,))
    by_name = {r["variant"]: r for r in report["candidates"]}
    assert by_name["reference"]["gate"] == "passed"
    assert by_name["boundary"]["gate"] == "passed"
    assert by_name["boundary"]["failed"] == [case.criteria[1]]
    assert by_name["boundary"]["technical"] == []
    technical = by_name["external-import"]
    assert technical["gate"] == "passed" and not technical["failed"]
    assert technical["technical"] == ["stdlib"]
    assert all(r["synthetic"] and "approved" not in r for r in report["candidates"])
    assert report["summary"]["passed_bad"] > 0


def test_baseline_lock_and_docs_scope_are_not_skipped():
    refactor, docs = CASES[2:4]
    assert check_candidate(refactor, reference(refactor, False))["gate"] == "passed"
    assert check_candidate(docs, reference(docs, False))["gate"] == "passed"
    files = reference(docs, True) | {"extra.md": "changed"}
    assert "outside documentation" in check_candidate(docs, files)["reason"]
    files = reference(refactor, True)
    files["tests/test_existing.py"] += "# edit\n"
    assert "lock" in check_candidate(refactor, files)["reason"]
