"""Strategy catalog (layer 0): closed set, subsequence rule, reason codes."""

from __future__ import annotations

import pytest

from orchestrator.pipeline import STAGES as PIPELINE_STAGES
from orchestrator.strategies import (
    CATALOG,
    CATALOG_VERSION,
    HINT_IDS,
    PLANNER_REASON_CODES,
    REASON_CODES,
    RESEARCH_MODES,
    STAGES,
    UnknownStrategyError,
    get_strategy,
    is_valid_hint,
    is_valid_strategy_id,
    validate_catalog,
)


def test_catalog_version_is_three():
    assert CATALOG_VERSION == 3


def test_catalog_ids_are_the_v3_strategies():
    assert set(CATALOG) == {
        "implement",
        "research-only",
        "docs",
        "refactor",
        "test-only",
        "reject",
    }
    assert CATALOG["implement"].stages == (
        "triage",
        "plan",
        "test",
        "build_gate",
        "review",
        "sealed",
    )
    assert CATALOG["research-only"].stages == ("triage", "research", "plan")
    assert CATALOG["docs"].stages == (
        "triage",
        "plan",
        "build_gate",
        "review",
        "sealed",
    )
    assert CATALOG["refactor"].stages == (
        "triage",
        "plan",
        "build_gate",
        "review",
        "sealed",
    )
    assert CATALOG["test-only"].stages == ("triage", "plan", "test")
    assert CATALOG["reject"].stages == ()


def test_research_modes_are_closed():
    assert RESEARCH_MODES == ("auto", "on", "off")


def test_catalog_gate_modes_and_terminals():
    assert CATALOG["implement"].gate_mode == "tester-red"
    assert CATALOG["implement"].terminal == "merge"
    assert CATALOG["docs"].gate_mode == "contract"
    assert CATALOG["docs"].terminal == "merge"
    assert CATALOG["refactor"].gate_mode == "baseline"
    assert CATALOG["refactor"].terminal == "merge"
    assert CATALOG["refactor"].allow_apply is True
    assert CATALOG["research-only"].gate_mode == "none"
    assert CATALOG["research-only"].terminal == "output"
    assert CATALOG["research-only"].allow_apply is False
    assert CATALOG["research-only"].allow_repair is False
    assert CATALOG["test-only"].gate_mode == "none"
    assert CATALOG["test-only"].terminal == "output"
    assert CATALOG["test-only"].allow_apply is False
    assert CATALOG["test-only"].allow_repair is False
    assert CATALOG["reject"].terminal == "reject"


def test_pipeline_stages_match_catalog_vocabulary():
    assert PIPELINE_STAGES == STAGES


def test_catalog_validates_at_import():
    validate_catalog()


def test_every_strategy_stage_is_a_subsequence_of_stages():
    order = {stage: index for index, stage in enumerate(STAGES)}
    for strategy in CATALOG.values():
        indexes = [order[stage] for stage in strategy.stages]
        assert indexes == sorted(indexes)
        assert len(indexes) == len(set(indexes))
        assert "created" not in strategy.stages
        assert "done" not in strategy.stages


def test_review_and_sealed_pairing_holds():
    for strategy in CATALOG.values():
        if "review" in strategy.stages:
            assert "build_gate" in strategy.stages
            assert strategy.stages.index("build_gate") < strategy.stages.index("review")
        if "sealed" in strategy.stages:
            assert "review" in strategy.stages


def test_unknown_strategy_is_a_contract_error():
    with pytest.raises(UnknownStrategyError, match="unknown strategy: nope"):
        get_strategy("nope")
    assert is_valid_strategy_id("implement") is True
    assert is_valid_strategy_id("refactor") is True
    assert is_valid_strategy_id("test-only") is True
    assert is_valid_strategy_id("banana") is False
    assert is_valid_strategy_id(None) is False


def test_hint_ids_include_auto_and_catalog():
    assert HINT_IDS == (
        "auto",
        "implement",
        "research-only",
        "docs",
        "refactor",
        "test-only",
        "reject",
    )
    assert is_valid_hint("auto") is True
    assert is_valid_hint("docs") is True
    assert is_valid_hint("banana") is False
    assert is_valid_hint("") is False


def test_reason_code_set_is_closed():
    assert REASON_CODES == (
        "repo_missing",
        "invalid_contract",
        "missing_contract",
        "gate_binary_missing",
        "empty_repo",
        "stack_mismatch_hint",
        "no_testable_acceptance",
        "scope_too_large",
        "requires_external_state",
        "forbidden_action",
        "ambiguous_ticket",
    )
    assert len(REASON_CODES) == len(set(REASON_CODES))
    assert PLANNER_REASON_CODES == REASON_CODES[6:]
