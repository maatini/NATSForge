"""Autonomous classification (catalog v3): parse/validate/budgets."""

from __future__ import annotations

import pytest

from orchestrator.classification import (
    ARCH_LAYOUTS,
    ARCH_ORGANIZATIONS,
    ARCH_SHAPES,
    ARTIFACT_TYPES,
    BUDGET_FLOORS,
    CONFIDENCES,
    EFFORT_CLASSES,
    EFFORT_FLOOR,
    EFFORT_LEVELS,
    MAX_REPAIRS_BY_CLASS,
    RISKS,
    SCOPES,
    TIMEOUT_FACTORS,
    WORK_INTENTS,
    ArchitectureProfile,
    Classification,
    RepoSignals,
    classification_from_dict,
    classification_summary,
    classification_to_dict,
    effort_at_least,
    effort_class_for,
    escalation_reason_code,
    is_valid_arch_shape,
    is_valid_artifact_type,
    is_valid_work_intent,
    parse_classification,
    render_architecture_md,
    resolve_max_repairs,
    resolve_role_turns,
    resolve_timeout,
    validate_classification,
    workflow_for,
)


def _arch(**overrides) -> dict:
    arch = {
        "shape": "existing-tree",
        "layout": "existing-tree",
        "organization": "none",
        "alternatives": [],
        "rationale": "Keep the current tree.",
    }
    arch.update(overrides)
    return arch


def _data(**overrides) -> dict:
    data = {
        "workIntent": "implement",
        "artifactType": "existing-change",
        "scope": "small",
        "risk": "low",
        "confidence": "high",
        "needsResearch": False,
        "researchReason": "",
        "rationale": "Small, well-scoped change to the existing tree.",
        "architecture": _arch(),
    }
    data.update(overrides)
    return data


def _cls(**overrides) -> Classification:
    params = dict(
        work_intent="implement",
        artifact_type="existing-change",
        scope="small",
        risk="low",
        confidence="high",
        needs_research=False,
        research_reason="",
        architecture=ArchitectureProfile(
            shape="existing-tree",
            layout="existing-tree",
            organization="none",
            alternatives=(),
            rationale="Keep the current tree.",
        ),
        rationale="Small, well-scoped change to the existing tree.",
    )
    params.update(overrides)
    return Classification(**params)


def _parse_ok(data: dict) -> Classification:
    cls, errors = parse_classification(data)
    assert errors == []
    assert cls is not None
    return cls


# --- vocabularies ----------------------------------------------------------


def test_vocabularies_match_the_contract():
    assert WORK_INTENTS == ("implement", "docs", "refactor", "test-only", "research-only", "reject")
    assert ARTIFACT_TYPES == (
        "function",
        "library",
        "cli",
        "web-app",
        "service",
        "game",
        "script",
        "existing-change",
    )
    assert SCOPES == ("trivial", "small", "medium", "large")
    assert RISKS == ("low", "medium", "high")
    assert CONFIDENCES == ("high", "medium", "low")
    assert ARCH_SHAPES == (
        "existing-tree",
        "modular-monolith",
        "vertical-slice",
        "library-package",
        "cli-package",
        "single-module",
        "microservices",
    )
    assert ARCH_LAYOUTS == ("existing-tree", "single-repo", "monorepo")
    assert ARCH_ORGANIZATIONS == ("layered", "vertical-slice", "none")
    assert EFFORT_CLASSES == ("lean", "standard", "thorough")
    assert EFFORT_LEVELS == ("low", "medium", "high", "xhigh", "max")
    assert EFFORT_FLOOR == {"lean": "medium", "standard": None, "thorough": "high"}


def test_validity_helpers():
    assert is_valid_work_intent("implement") is True
    assert is_valid_work_intent("rewrite") is False
    assert is_valid_work_intent(None) is False
    assert is_valid_work_intent(3) is False
    assert is_valid_artifact_type("web-app") is True
    assert is_valid_artifact_type("mobile-app") is False
    assert is_valid_arch_shape("microservices") is True
    assert is_valid_arch_shape("distributed-monolith") is False


# --- parse_classification: happy path -------------------------------------


def test_parse_happy_path():
    cls = _parse_ok(_data())
    assert cls.work_intent == "implement"
    assert cls.artifact_type == "existing-change"
    assert cls.scope == "small"
    assert cls.risk == "low"
    assert cls.confidence == "high"
    assert cls.needs_research is False
    assert cls.research_reason == ""
    assert cls.reason_code is None
    assert cls.architecture.shape == "existing-tree"
    assert cls.architecture.alternatives == ()


def test_parse_keeps_reason_code_for_later_validation():
    cls = _parse_ok(_data(workIntent="reject", reasonCode="scope_too_large"))
    assert cls.reason_code == "scope_too_large"


def test_parse_research_record():
    cls = _parse_ok(
        _data(workIntent="research-only", needsResearch=True, researchReason="Which queue?")
    )
    assert cls.needs_research is True
    assert cls.research_reason == "Which queue?"


def test_parse_alternatives_become_tuple_of_shapes():
    cls = _parse_ok(
        _data(architecture=_arch(shape="vertical-slice", alternatives=["modular-monolith"]))
    )
    assert cls.architecture.alternatives == ("modular-monolith",)


# --- parse_classification: structural errors -------------------------------


def test_parse_non_dict():
    cls, errors = parse_classification(["not", "a", "dict"])
    assert cls is None
    assert errors == ["classification must be an object"]
    cls, errors = parse_classification(None)
    assert cls is None
    assert "classification must be an object" in errors


@pytest.mark.parametrize(
    "key,label",
    [
        ("workIntent", "missing workIntent"),
        ("artifactType", "missing artifactType"),
        ("scope", "missing scope"),
        ("risk", "missing risk"),
        ("confidence", "missing confidence"),
        ("needsResearch", "missing needsResearch"),
    ],
)
def test_parse_missing_fields(key, label):
    data = _data()
    del data[key]
    cls, errors = parse_classification(data)
    assert cls is None
    assert label in errors


@pytest.mark.parametrize(
    "key,value,label",
    [
        ("workIntent", "rewrite", "unknown workIntent: rewrite"),
        ("artifactType", "mobile-app", "unknown artifactType: mobile-app"),
        ("scope", "huge", "unknown scope: huge"),
        ("risk", "extreme", "unknown risk: extreme"),
        ("confidence", "certain", "unknown confidence: certain"),
    ],
)
def test_parse_unknown_enum_values(key, value, label):
    cls, errors = parse_classification(_data(**{key: value}))
    assert cls is None
    assert label in errors


def test_parse_empty_rationale():
    cls, errors = parse_classification(_data(rationale="  "))
    assert cls is None
    assert "empty rationale" in errors
    data = _data()
    del data["rationale"]
    cls, errors = parse_classification(data)
    assert cls is None
    assert "empty rationale" in errors


def test_parse_needs_research_requires_reason():
    cls, errors = parse_classification(_data(needsResearch=True, researchReason=""))
    assert cls is None
    assert "needsResearch requires researchReason" in errors


def test_parse_needs_research_must_be_bool():
    cls, errors = parse_classification(_data(needsResearch="yes"))
    assert cls is None
    assert "needsResearch must be a boolean" in errors


def test_parse_reason_code_must_be_string():
    cls, errors = parse_classification(_data(reasonCode=7))
    assert cls is None
    assert "reasonCode must be a string" in errors


def test_parse_missing_architecture():
    data = _data()
    del data["architecture"]
    cls, errors = parse_classification(data)
    assert cls is None
    assert "missing architecture" in errors


@pytest.mark.parametrize(
    "arch,label",
    [
        ({"shape": "blob"}, "unknown architecture shape: blob"),
        ({"layout": "multi-repo"}, "unknown architecture layout: multi-repo"),
        ({"organization": "flat"}, "unknown architecture organization: flat"),
    ],
)
def test_parse_unknown_architecture_enums(arch, label):
    merged = _arch(**arch)
    cls, errors = parse_classification(_data(architecture=merged))
    assert cls is None
    assert label in errors


@pytest.mark.parametrize(
    "alternatives",
    ["modular-monolith", [1], ["nope-shape"], None, 3],
)
def test_parse_alternatives_must_be_list_of_shapes(alternatives):
    cls, errors = parse_classification(
        _data(architecture=_arch(shape="vertical-slice", alternatives=alternatives))
    )
    assert cls is None
    assert "alternatives must be a list of shapes" in errors


def test_parse_empty_architecture_rationale():
    cls, errors = parse_classification(_data(architecture=_arch(rationale="")))
    assert cls is None
    assert "empty architecture rationale" in errors


def test_parse_collects_multiple_errors():
    cls, errors = parse_classification(_data(scope="huge", rationale=""))
    assert cls is None
    assert "unknown scope: huge" in errors
    assert "empty rationale" in errors


# --- validate_classification ----------------------------------------------


def test_validate_baseline_record_is_clean():
    cls = _parse_ok(_data())
    assert validate_classification(cls, RepoSignals()) == []


def test_validate_microservices_requires_alternatives_and_scope():
    arch = ArchitectureProfile(
        shape="microservices",
        layout="single-repo",
        organization="vertical-slice",
        alternatives=(),
        rationale="Services split by domain.",
    )
    cls = _cls(scope="medium", architecture=arch)
    errors = validate_classification(cls, RepoSignals())
    assert "microservices requires alternatives" in errors
    assert "new shape on existing tree requires alternatives" in errors

    small = _cls(scope="small", architecture=arch)
    errors = validate_classification(small, RepoSignals())
    assert "microservices requires scope medium or large" in errors


def test_validate_microservices_with_alternatives_ok():
    arch = ArchitectureProfile(
        shape="microservices",
        layout="single-repo",
        organization="vertical-slice",
        alternatives=("modular-monolith",),
        rationale="Services split by domain.",
    )
    cls = _cls(scope="medium", architecture=arch)
    assert validate_classification(cls, RepoSignals()) == []


def test_validate_new_shape_on_existing_tree_requires_alternatives():
    arch = ArchitectureProfile(
        shape="vertical-slice",
        layout="single-repo",
        organization="vertical-slice",
        alternatives=(),
        rationale="Slice by feature.",
    )
    cls = _cls(architecture=arch)
    assert "new shape on existing tree requires alternatives" in validate_classification(
        cls, RepoSignals()
    )
    # Greenfield carries no such duty.
    assert validate_classification(cls, RepoSignals(repo_empty=True)) == []


def test_validate_existing_tree_on_empty_repo():
    cls = _cls()
    errors = validate_classification(cls, RepoSignals(repo_empty=True))
    assert "existing-tree shape requires a non-empty repository" in errors


def test_validate_monorepo_with_existing_tree_shape():
    arch = ArchitectureProfile(
        shape="existing-tree",
        layout="monorepo",
        organization="none",
        alternatives=(),
        rationale="Keep the current tree.",
    )
    cls = _cls(architecture=arch)
    assert "monorepo layout cannot use existing-tree shape" in validate_classification(
        cls, RepoSignals()
    )


def test_validate_refactor_requires_suite_and_non_empty_repo():
    cls = _cls(work_intent="refactor")
    errors = validate_classification(cls, RepoSignals(has_test_suite=False))
    assert "refactor requires a test suite" in errors
    errors = validate_classification(
        cls, RepoSignals(repo_empty=True, has_test_suite=True)
    )
    assert "refactor requires a non-empty repository" in errors
    assert validate_classification(cls, RepoSignals(has_test_suite=True)) == []


def test_validate_test_only_requires_write_roots():
    cls = _cls(work_intent="test-only")
    errors = validate_classification(cls, RepoSignals(has_write_roots=False))
    assert "test-only requires write roots" in errors
    assert validate_classification(cls, RepoSignals()) == []


def test_validate_research_only_requires_needs_research():
    cls = _cls(work_intent="research-only", needs_research=False)
    errors = validate_classification(cls, RepoSignals())
    assert "research-only requires needsResearch" in errors
    ok = _cls(work_intent="research-only", needs_research=True, research_reason="Queue?")
    assert validate_classification(ok, RepoSignals()) == []


def test_validate_reason_code_must_be_planner_code():
    cls = _cls(reason_code="nope")
    assert validate_classification(cls, RepoSignals()) == ["unknown reason code: nope"]
    ok = _cls(work_intent="reject", reason_code="forbidden_action")
    assert validate_classification(ok, RepoSignals()) == []


# --- effort_class_for ------------------------------------------------------


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"scope": "trivial", "risk": "low"}, "lean"),
        ({"scope": "small", "risk": "low"}, "lean"),
        ({"scope": "small", "risk": "medium"}, "standard"),
        ({"scope": "medium", "risk": "low"}, "standard"),
        ({"scope": "medium", "risk": "medium"}, "standard"),
        ({"scope": "small", "risk": "high"}, "thorough"),
        ({"scope": "large", "risk": "low"}, "thorough"),
    ],
)
def test_effort_class_for_table(overrides, expected):
    assert effort_class_for(_cls(**overrides)) == expected


def test_effort_class_greenfield_web_app_is_thorough():
    arch = ArchitectureProfile(
        shape="modular-monolith",
        layout="single-repo",
        organization="layered",
        alternatives=("single-module",),
        rationale="Browser app with a server part.",
    )
    cls = _cls(
        artifact_type="web-app", scope="medium", risk="low", architecture=arch
    )
    assert effort_class_for(cls) == "thorough"


def test_effort_class_existing_tree_web_app_stays_standard():
    cls = _cls(artifact_type="web-app", scope="medium", risk="low")
    assert effort_class_for(cls) == "standard"


def test_effort_class_greenfield_service_is_thorough():
    arch = ArchitectureProfile(
        shape="cli-package",
        layout="single-repo",
        organization="layered",
        alternatives=("single-module",),
        rationale="New service.",
    )
    cls = _cls(artifact_type="service", scope="medium", architecture=arch)
    assert effort_class_for(cls) == "thorough"


# --- workflow_for / escalation_reason_code --------------------------------


@pytest.mark.parametrize("intent", WORK_INTENTS)
def test_workflow_for_is_identity(intent):
    assert workflow_for(_cls(work_intent=intent)) == intent


def test_escalation_reject_with_valid_reason_code():
    cls = _cls(work_intent="reject", reason_code="scope_too_large")
    assert escalation_reason_code(cls) == "scope_too_large"


def test_escalation_reject_with_invalid_reason_code_falls_back():
    cls = _cls(work_intent="reject", reason_code="made_up")
    assert escalation_reason_code(cls) == "ambiguous_ticket"
    assert escalation_reason_code(_cls(work_intent="reject")) == "ambiguous_ticket"


def test_escalation_low_confidence():
    cls = _cls(confidence="low", reason_code="forbidden_action")
    assert escalation_reason_code(cls) == "forbidden_action"
    assert escalation_reason_code(_cls(confidence="low")) == "ambiguous_ticket"


def test_escalation_normal_record_is_none():
    assert escalation_reason_code(_cls()) is None
    ok = _cls(confidence="medium", reason_code="ambiguous_ticket")
    assert escalation_reason_code(ok) is None


# --- budget resolution -----------------------------------------------------


def test_budget_tables_match_the_contract():
    assert BUDGET_FLOORS["lean"] == {
        "triage": 12,
        "researcher": 20,
        "planner": 12,
        "tester": 12,
        "builder": 12,
        "reviewer": 8,
    }
    assert BUDGET_FLOORS["standard"] == {
        "triage": 12,
        "researcher": 30,
        "planner": 20,
        "tester": 20,
        "builder": 20,
        "reviewer": 12,
    }
    assert BUDGET_FLOORS["thorough"] == {
        "triage": 12,
        "researcher": 40,
        "planner": 30,
        "tester": 30,
        "builder": 40,
        "reviewer": 20,
    }
    assert TIMEOUT_FACTORS == {"lean": 0.5, "standard": 1.0, "thorough": 1.5}
    assert MAX_REPAIRS_BY_CLASS == {"lean": 1, "standard": 2, "thorough": 3}


def test_resolve_role_turns_floors():
    assert resolve_role_turns("researcher", "lean", None) == 20
    assert resolve_role_turns("builder", "standard", None) == 20
    assert resolve_role_turns("reviewer", "thorough", None) == 20
    assert resolve_role_turns("triage", "lean", None) == 12


def test_resolve_role_turns_operator_wins_by_max():
    assert resolve_role_turns("builder", "lean", 30) == 30
    assert resolve_role_turns("builder", "thorough", 10) == 40


def test_resolve_role_turns_unknown_role_or_class():
    assert resolve_role_turns("mystery", "standard", None) == 20
    assert resolve_role_turns("mystery", "standard", 9) == 9
    assert resolve_role_turns("builder", "bogus-class", None) == 20
    assert resolve_role_turns("builder", "bogus-class", 33) == 33


def test_resolve_timeout_factors():
    assert resolve_timeout("lean", None) == 300
    assert resolve_timeout("standard", None) == 600
    assert resolve_timeout("thorough", None) == 900
    assert resolve_timeout("bogus", None) == 600


def test_resolve_timeout_operator_wins():
    assert resolve_timeout("thorough", 42) == 42
    assert resolve_timeout("lean", 1200) == 1200


def test_resolve_max_repairs():
    assert resolve_max_repairs("lean", None) == 1
    assert resolve_max_repairs("standard", None) == 2
    assert resolve_max_repairs("thorough", None) == 3
    assert resolve_max_repairs("bogus", None) == 2
    assert resolve_max_repairs("lean", 0) == 0
    assert resolve_max_repairs("thorough", 5) == 5


@pytest.mark.parametrize(
    "configured,floor,expected",
    [
        (None, None, None),
        (None, "high", "high"),
        ("low", None, "low"),
        ("low", "medium", "medium"),
        ("medium", "low", "medium"),
        ("high", "high", "high"),
        ("low", "high", "high"),
        ("xhigh", "high", "xhigh"),
        ("max", "medium", "max"),
        ("bogus", "high", "high"),
        ("low", "bogus", "low"),
        ("bogus", None, "bogus"),
        ("bogus", "also-bogus", "bogus"),
    ],
)
def test_effort_at_least_matrix(configured, floor, expected):
    assert effort_at_least(configured, floor) == expected


# --- dict round-trip, summary, rendering ----------------------------------


def test_dict_round_trip():
    cls = _cls(
        work_intent="refactor",
        scope="medium",
        risk="medium",
        confidence="medium",
        needs_research=True,
        research_reason="Check the current seams.",
        reason_code="ambiguous_ticket",
        architecture=ArchitectureProfile(
            shape="vertical-slice",
            layout="single-repo",
            organization="vertical-slice",
            alternatives=("modular-monolith", "existing-tree"),
            rationale="Slice by feature to bound the change.",
        ),
    )
    data = classification_to_dict(cls)
    assert classification_from_dict(data) == cls
    # JSON-shaped round trip (lists in, tuples out).
    restored = classification_from_dict(
        {**data, "architecture": {**data["architecture"]}}
    )
    assert restored.architecture.alternatives == ("modular-monolith", "existing-tree")


def test_to_dict_camel_case_keys():
    data = classification_to_dict(_cls())
    assert set(data) == {
        "workIntent",
        "artifactType",
        "scope",
        "risk",
        "confidence",
        "needsResearch",
        "researchReason",
        "rationale",
        "reasonCode",
        "architecture",
    }
    assert set(data["architecture"]) == {
        "shape",
        "layout",
        "organization",
        "alternatives",
        "rationale",
    }
    assert data["reasonCode"] is None


def test_from_dict_rejects_invalid_records():
    with pytest.raises(ValueError, match="unknown scope: huge"):
        classification_from_dict(_data(scope="huge"))
    with pytest.raises(ValueError, match="classification must be an object"):
        classification_from_dict("nope")


def test_summary_keys_and_derived_effort_class():
    cls = _cls(
        artifact_type="web-app",
        scope="medium",
        architecture=ArchitectureProfile(
            shape="modular-monolith",
            layout="single-repo",
            organization="layered",
            alternatives=("single-module",),
            rationale="Browser app with a server part.",
        ),
    )
    summary = classification_summary(cls)
    assert set(summary) == {
        "workIntent",
        "artifactType",
        "scope",
        "risk",
        "confidence",
        "effortClass",
        "needsResearch",
        "architectureShape",
        "architectureLayout",
        "architectureOrganization",
    }
    assert summary["effortClass"] == "thorough"
    assert summary["architectureShape"] == "modular-monolith"
    assert summary["architectureLayout"] == "single-repo"
    assert summary["architectureOrganization"] == "layered"


def test_render_architecture_md_contents():
    cls = _cls(
        scope="medium",
        architecture=ArchitectureProfile(
            shape="vertical-slice",
            layout="single-repo",
            organization="vertical-slice",
            alternatives=("modular-monolith",),
            rationale="Slice by feature to bound the change.",
        ),
        rationale="A medium feature with clear seams.",
    )
    md = render_architecture_md(cls)
    assert md.startswith("# Architecture decision")
    assert "| Work intent | implement |" in md
    assert "| Effort class | standard |" in md
    assert "Shape: `vertical-slice`" in md
    assert "Layout: `single-repo`" in md
    assert "Organization: `vertical-slice`" in md
    assert "- `modular-monolith`" in md
    assert "Slice by feature to bound the change." in md
    assert "A medium feature with clear seams." in md
    assert "## Consequences and next steps" in md
    # Deterministic: rendering twice yields byte-identical output.
    assert render_architecture_md(cls) == md
