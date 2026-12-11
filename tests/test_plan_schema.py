"""A published plan must name task type, architecture, layers, and simplicity."""

from __future__ import annotations

from agents.builder import BUILDER_SYSTEM
from agents.plan_schema import (
    REQUIRED_SECTIONS,
    format_plan_schema_reason,
    validate_plan,
)
from agents.planner import PLANNER_SYSTEM

VALID_PLAN = """# Plan

## Task type
strategy: implement
function — a single helper in an existing module.

## Architecture
existing tree: Python module plus tests. No new packages.

## Layers
not layered because this is a single function, not a web app or service.

## Simplicity
No HTTP, no extra modules, no framework.

## Steps
1. Add add(a, b) in utils.py.
2. Test add(2, 3) == 5.
"""


def test_valid_plan_has_no_errors():
    assert validate_plan(VALID_PLAN) == []


def test_ticket_dump_is_not_a_plan():
    errors = validate_plan("# Plan\n\n# Ticket: add()\n\nFüge add() hinzu.\n")
    assert "missing Task type" in errors
    assert "missing Architecture" in errors
    assert "missing Layers" in errors
    assert "missing Simplicity" in errors
    assert "missing Steps" in errors


def test_empty_section_is_invalid():
    text = VALID_PLAN.replace(
        "## Architecture\nexisting tree: Python module plus tests. No new packages.\n",
        "## Architecture\n\n",
    )
    assert "empty Architecture" in validate_plan(text)


def test_heading_match_is_case_insensitive_and_allows_colon():
    text = VALID_PLAN.replace("## Task type\n", "## TASK TYPE:\n")
    assert validate_plan(text) == []


def test_hash_heading_does_not_satisfy_schema():
    text = VALID_PLAN.replace("## Layers\n", "# Layers\n")
    assert "missing Layers" in validate_plan(text)


def test_reason_lists_errors():
    reason = format_plan_schema_reason(["missing Layers", "empty Simplicity"])
    assert reason == "invalid plan schema: missing Layers, empty Simplicity"


def test_required_sections_are_stable():
    assert REQUIRED_SECTIONS == (
        "Task type",
        "Architecture",
        "Layers",
        "Simplicity",
        "Steps",
    )


def test_planner_prompt_demands_each_section():
    for name in REQUIRED_SECTIONS:
        assert f"## {name}" in PLANNER_SYSTEM


def test_planner_prompt_sections_match_schema_exactly():
    # The prompt must not drift from REQUIRED_SECTIONS: every required
    # heading present, and no extra ## heading the schema would ignore.
    import re

    from agents.plan_schema import _norm_heading

    headings = {
        _norm_heading(match)
        for match in re.findall(r"^##\s+(.+?)\s*$", PLANNER_SYSTEM, re.MULTILINE)
    }
    required = {_norm_heading(name) for name in REQUIRED_SECTIONS}
    assert headings == required


def test_planner_prompt_demands_task_type_and_defaults():
    assert "modular monolith" in PLANNER_SYSTEM.lower()
    assert "web-app" in PLANNER_SYSTEM.lower() or "web app" in PLANNER_SYSTEM.lower()
    assert "YAGNI" in PLANNER_SYSTEM or "simplicity" in PLANNER_SYSTEM.lower()


def test_planner_prompt_names_every_strategy_and_reason_code():
    # Prompt/catalog sync: every catalog id and every planner reason code
    # must appear in PLANNER_SYSTEM, so prompt and closed catalog cannot
    # drift apart unnoticed.
    from orchestrator.strategies import CATALOG, PLANNER_REASON_CODES

    for strategy_id in CATALOG:
        assert strategy_id in PLANNER_SYSTEM, strategy_id
    for code in PLANNER_REASON_CODES:
        assert code in PLANNER_SYSTEM, code


def test_builder_prompt_follows_plan_shape():
    lowered = BUILDER_SYSTEM.lower()
    assert "architecture" in lowered
    assert "layers" in lowered
    assert "simplicity" in lowered


def test_builder_prompt_demands_verification_and_minimal_diff():
    lowered = BUILDER_SYSTEM.lower()
    assert "minimal" in lowered
    assert "run the test command" in lowered


def test_tester_prompt_demands_red_and_run():
    from agents.tester import tester_system

    text = tester_system(["tests"]).lower()
    assert "tests" in text
    assert "placeholder" in text
    assert "existing tests unchanged" in text
    assert "failing tests" in text


def test_researcher_prompt_demands_sources_and_uncertainties():
    from agents.researcher import RESEARCHER_SYSTEM

    assert "## Findings" in RESEARCHER_SYSTEM
    assert "## Sources" in RESEARCHER_SYSTEM
    assert "## Uncertainties" in RESEARCHER_SYSTEM
    assert "8000" in RESEARCHER_SYSTEM


def test_reviewer_prompt_has_checklist():
    from agents.reviewer import REVIEWER_SYSTEM

    lowered = REVIEWER_SYSTEM.lower()
    assert "checklist" in lowered
    assert "weaken" in lowered or "deleted tests" in lowered
    assert "secret" in lowered
