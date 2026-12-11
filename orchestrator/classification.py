"""Autonomous classification: closed enums, record validation, budgets.

The triage agent (catalog v3, first stage of every executable strategy)
classifies each ticket *before* researcher and planner run. This module
is the single home for that record: the closed enum vocabularies, the
``Classification`` / ``ArchitectureProfile`` records, mechanical parsing
of the agent's JSON reply, cross-field validation against mechanical
repository signals, the work-intent → workflow mapping, escalation
reason codes, and budget resolution (per-role turn floors, timeout
factors, repair caps, model-effort floors).

Layers (see ``docs/superpowers/specs/2026-12-11-autonomous-
classification-design.md``):

- layer 0 — deterministic triage in ``orchestrator.target_contract``
  (unchanged): hard rejects and the ``implement`` default suggestion.
- layer 1 — this record, produced by the triage agent.
- layer 2 — the planner, demoted from strategy choice: it plans within
  the workflow and architecture profile this record decides.

Parsing is purely structural plus enum membership. Cross-field rules
that need repository facts live in :func:`validate_classification` and
take a :class:`RepoSignals` value the pipeline derives mechanically
from the worktree and the target contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from orchestrator.strategies import PLANNER_REASON_CODES

WORK_INTENTS = ("implement", "docs", "refactor", "test-only", "research-only", "reject")
ARTIFACT_TYPES = ("function", "library", "cli", "web-app", "service", "game", "script", "existing-change")
SCOPES = ("trivial", "small", "medium", "large")
RISKS = ("low", "medium", "high")
CONFIDENCES = ("high", "medium", "low")
ARCH_SHAPES = ("existing-tree", "modular-monolith", "vertical-slice", "library-package", "cli-package", "single-module", "microservices")
ARCH_LAYOUTS = ("existing-tree", "single-repo", "monorepo")
ARCH_ORGANIZATIONS = ("layered", "vertical-slice", "none")
EFFORT_CLASSES = ("lean", "standard", "thorough")
# Mirrors orchestrator.models.EFFORT_LEVELS (the SDK effort literal).
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")

# Minimum model effort per effort class; the configured per-role effort
# is raised to the floor via effort_at_least(), never lowered.
EFFORT_FLOOR: dict[str, str | None] = {"lean": "medium", "standard": None, "thorough": "high"}

# Per-role turn floors per effort class. An explicit operator
# --max-turns always wins by max(operator, floor); unknown roles have
# no floor and fall back to the operator value or 20.
BUDGET_FLOORS: dict[str, dict[str, int]] = {
    "lean": {"triage": 12, "researcher": 20, "planner": 12, "tester": 12, "builder": 12, "reviewer": 8},
    "standard": {"triage": 12, "researcher": 30, "planner": 20, "tester": 20, "builder": 20, "reviewer": 12},
    "thorough": {"triage": 12, "researcher": 40, "planner": 30, "tester": 30, "builder": 40, "reviewer": 20},
}

TIMEOUT_FACTORS = {"lean": 0.5, "standard": 1.0, "thorough": 1.5}
MAX_REPAIRS_BY_CLASS = {"lean": 1, "standard": 2, "thorough": 3}
BASE_TIMEOUT_SECONDS = 600

_DEFAULT_ROLE_TURNS = 20


@dataclass(frozen=True)
class ArchitectureProfile:
    shape: str
    layout: str
    organization: str
    alternatives: tuple[str, ...]
    rationale: str


@dataclass(frozen=True)
class Classification:
    work_intent: str
    artifact_type: str
    scope: str
    risk: str
    confidence: str
    needs_research: bool
    research_reason: str
    architecture: ArchitectureProfile
    rationale: str
    reason_code: str | None = None


@dataclass(frozen=True)
class RepoSignals:
    """Mechanical repository facts the cross-field rules check against."""

    repo_empty: bool = False
    has_test_suite: bool = False
    has_write_roots: bool = True


def is_valid_work_intent(value: object) -> bool:
    return isinstance(value, str) and value in WORK_INTENTS


def is_valid_artifact_type(value: object) -> bool:
    return isinstance(value, str) and value in ARTIFACT_TYPES


def is_valid_arch_shape(value: object) -> bool:
    return isinstance(value, str) and value in ARCH_SHAPES


def effort_class_for(cls: Classification) -> str:
    """Derive the effort class deterministically from the record."""
    if (
        cls.risk == "high"
        or cls.scope == "large"
        or (
            cls.artifact_type in ("web-app", "service")
            and cls.scope in ("medium", "large")
            and cls.architecture.shape != "existing-tree"
        )
    ):
        return "thorough"
    if cls.scope in ("trivial", "small") and cls.risk == "low":
        return "lean"
    return "standard"


def workflow_for(cls: Classification) -> str:
    """Map the work intent 1:1 onto a strategy-catalog id."""
    return cls.work_intent


def escalation_reason_code(cls: Classification) -> str | None:
    """Human-escalation code for reject / low-confidence records.

    A ``reject`` intent or a ``low`` confidence escalates to a human
    decision with the record's reason code when it names a valid
    planner code, and ``ambiguous_ticket`` otherwise. Every other
    record runs without escalation. The LLM never terminates a run:
    the escalation is always ``needs_human``, never ``reject``.
    """
    if cls.work_intent == "reject" or cls.confidence == "low":
        if cls.reason_code in PLANNER_REASON_CODES:
            return cls.reason_code
        return "ambiguous_ticket"
    return None


def _enum_field(
    data: dict[str, Any],
    key: str,
    allowed: tuple[str, ...],
    *,
    label: str,
    errors: list[str],
) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"missing {label}")
        return ""
    value = value.strip()
    if value not in allowed:
        errors.append(f"unknown {label}: {value}")
    return value


def parse_classification(data: object) -> tuple[Classification | None, list[str]]:
    """Mechanically validate the triage agent's JSON dict.

    Purely structural plus enum membership: the ``reasonCode`` type is
    checked here, but its validity against ``PLANNER_REASON_CODES`` is
    a cross-field rule (see :func:`validate_classification`); an
    invalid code is kept on the record and
    :func:`escalation_reason_code` falls back to ``ambiguous_ticket``.
    """
    if not isinstance(data, dict):
        return None, ["classification must be an object"]

    errors: list[str] = []
    work_intent = _enum_field(data, "workIntent", WORK_INTENTS, label="workIntent", errors=errors)
    artifact_type = _enum_field(data, "artifactType", ARTIFACT_TYPES, label="artifactType", errors=errors)
    scope = _enum_field(data, "scope", SCOPES, label="scope", errors=errors)
    risk = _enum_field(data, "risk", RISKS, label="risk", errors=errors)
    confidence = _enum_field(data, "confidence", CONFIDENCES, label="confidence", errors=errors)

    needs_research_raw = data.get("needsResearch")
    if not isinstance(needs_research_raw, bool):
        if "needsResearch" not in data:
            errors.append("missing needsResearch")
        else:
            errors.append("needsResearch must be a boolean")
        needs_research = False
    else:
        needs_research = needs_research_raw

    research_reason_raw = data.get("researchReason")
    if research_reason_raw is None:
        research_reason = ""
    elif isinstance(research_reason_raw, str):
        research_reason = research_reason_raw.strip()
    else:
        errors.append("researchReason must be a string")
        research_reason = ""
    if needs_research and not research_reason:
        errors.append("needsResearch requires researchReason")

    rationale_raw = data.get("rationale")
    rationale = rationale_raw.strip() if isinstance(rationale_raw, str) else ""
    if not rationale:
        errors.append("empty rationale")

    reason_code_raw = data.get("reasonCode")
    if reason_code_raw is None:
        reason_code: str | None = None
    elif isinstance(reason_code_raw, str):
        reason_code = reason_code_raw.strip() or None
    else:
        errors.append("reasonCode must be a string")
        reason_code = None

    architecture: ArchitectureProfile | None = None
    arch_raw = data.get("architecture")
    if arch_raw is None and "architecture" not in data:
        errors.append("missing architecture")
    elif not isinstance(arch_raw, dict):
        errors.append("architecture must be an object")
    else:
        arch_errors_start = len(errors)
        shape = _enum_field(arch_raw, "shape", ARCH_SHAPES, label="architecture shape", errors=errors)
        layout = _enum_field(arch_raw, "layout", ARCH_LAYOUTS, label="architecture layout", errors=errors)
        organization = _enum_field(
            arch_raw, "organization", ARCH_ORGANIZATIONS, label="architecture organization", errors=errors
        )
        alternatives_raw = arch_raw.get("alternatives")
        alternatives: tuple[str, ...] = ()
        if not isinstance(alternatives_raw, (list, tuple)) or not all(
            isinstance(item, str) and item in ARCH_SHAPES for item in alternatives_raw
        ):
            errors.append("alternatives must be a list of shapes")
        else:
            alternatives = tuple(alternatives_raw)
        arch_rationale_raw = arch_raw.get("rationale")
        arch_rationale = arch_rationale_raw.strip() if isinstance(arch_rationale_raw, str) else ""
        if not arch_rationale:
            errors.append("empty architecture rationale")
        if len(errors) == arch_errors_start:
            architecture = ArchitectureProfile(
                shape=shape,
                layout=layout,
                organization=organization,
                alternatives=alternatives,
                rationale=arch_rationale,
            )

    if errors or architecture is None:
        return None, errors
    return (
        Classification(
            work_intent=work_intent,
            artifact_type=artifact_type,
            scope=scope,
            risk=risk,
            confidence=confidence,
            needs_research=needs_research,
            research_reason=research_reason,
            architecture=architecture,
            rationale=rationale,
            reason_code=reason_code,
        ),
        [],
    )


def validate_classification(cls: Classification, signals: RepoSignals) -> list[str]:
    """Cross-field rules against mechanical repository signals."""
    errors: list[str] = []
    architecture = cls.architecture

    if architecture.shape == "microservices":
        if not architecture.alternatives:
            errors.append("microservices requires alternatives")
        if cls.scope not in ("medium", "large"):
            errors.append("microservices requires scope medium or large")
    if not signals.repo_empty and architecture.shape != "existing-tree" and not architecture.alternatives:
        errors.append("new shape on existing tree requires alternatives")
    if signals.repo_empty and architecture.shape == "existing-tree":
        errors.append("existing-tree shape requires a non-empty repository")
    if architecture.layout == "monorepo" and architecture.shape == "existing-tree":
        errors.append("monorepo layout cannot use existing-tree shape")

    if cls.work_intent == "refactor":
        if signals.repo_empty:
            errors.append("refactor requires a non-empty repository")
        if not signals.has_test_suite:
            errors.append("refactor requires a test suite")
    if cls.work_intent == "test-only" and not signals.has_write_roots:
        errors.append("test-only requires write roots")
    if cls.work_intent == "research-only" and not cls.needs_research:
        errors.append("research-only requires needsResearch")

    if cls.reason_code is not None and cls.reason_code not in PLANNER_REASON_CODES:
        errors.append(f"unknown reason code: {cls.reason_code}")
    return errors


def resolve_role_turns(role: str, effort_class: str, operator_max_turns: int | None) -> int:
    """Turn budget for one role: class floor, operator wins by max."""
    floor = BUDGET_FLOORS.get(effort_class, {}).get(role)
    if operator_max_turns is not None and floor is not None:
        return max(operator_max_turns, floor)
    if operator_max_turns is not None:
        return operator_max_turns
    if floor is not None:
        return floor
    return _DEFAULT_ROLE_TURNS


def resolve_timeout(effort_class: str, operator_timeout: int | None) -> int:
    """Stage timeout in seconds: class factor of the base, operator wins."""
    if operator_timeout is not None:
        return operator_timeout
    factor = TIMEOUT_FACTORS.get(effort_class, TIMEOUT_FACTORS["standard"])
    return int(BASE_TIMEOUT_SECONDS * factor)


def resolve_max_repairs(effort_class: str, operator_max_repairs: int | None) -> int:
    """Builder repair rounds for the class, operator wins when set."""
    if operator_max_repairs is not None:
        return operator_max_repairs
    return MAX_REPAIRS_BY_CLASS.get(effort_class, MAX_REPAIRS_BY_CLASS["standard"])


def effort_at_least(configured: str | None, floor: str | None) -> str | None:
    """Raise a configured model effort to the class floor.

    Lenient on unknown levels: an unknown configured level yields the
    floor when the floor is known, an unknown floor leaves the
    configured level unchanged.
    """
    if configured is None:
        return floor
    if floor is None:
        return configured
    if configured not in EFFORT_LEVELS:
        return floor if floor in EFFORT_LEVELS else configured
    if floor not in EFFORT_LEVELS:
        return configured
    if EFFORT_LEVELS.index(floor) > EFFORT_LEVELS.index(configured):
        return floor
    return configured


def classification_to_dict(cls: Classification) -> dict[str, Any]:
    """Full camelCase record (``state.json`` / ``triage.json`` round-trip)."""
    architecture = cls.architecture
    return {
        "workIntent": cls.work_intent,
        "artifactType": cls.artifact_type,
        "scope": cls.scope,
        "risk": cls.risk,
        "confidence": cls.confidence,
        "needsResearch": cls.needs_research,
        "researchReason": cls.research_reason,
        "rationale": cls.rationale,
        "reasonCode": cls.reason_code,
        "architecture": {
            "shape": architecture.shape,
            "layout": architecture.layout,
            "organization": architecture.organization,
            "alternatives": list(architecture.alternatives),
            "rationale": architecture.rationale,
        },
    }


def classification_from_dict(data: object) -> Classification:
    """Strict structural load for checkpoints; raises ``ValueError``.

    Applies :func:`parse_classification` only — cross-field rules need
    repository signals, so callers that need them run
    :func:`validate_classification` explicitly.
    """
    cls, errors = parse_classification(data)
    if errors or cls is None:
        raise ValueError("; ".join(errors) or "invalid classification")
    return cls


def classification_summary(cls: Classification) -> dict[str, Any]:
    """CamelCase event summary with the derived effort class."""
    architecture = cls.architecture
    return {
        "workIntent": cls.work_intent,
        "artifactType": cls.artifact_type,
        "scope": cls.scope,
        "risk": cls.risk,
        "confidence": cls.confidence,
        "effortClass": effort_class_for(cls),
        "needsResearch": cls.needs_research,
        "architectureShape": architecture.shape,
        "architectureLayout": architecture.layout,
        "architectureOrganization": architecture.organization,
    }


def render_architecture_md(cls: Classification) -> str:
    """Human-readable decision record (architecture.md sidecar).

    Deterministic output: the same record always renders the same
    document. The planner consumes the chosen profile from here
    instead of inventing an architecture in free text.
    """
    architecture = cls.architecture
    if architecture.alternatives:
        alternatives = "\n".join(f"- `{alternative}`" for alternative in architecture.alternatives)
    else:
        alternatives = "- None recorded."
    lines = [
        "# Architecture decision",
        "",
        "## Classification",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Work intent | {cls.work_intent} |",
        f"| Artifact type | {cls.artifact_type} |",
        f"| Scope | {cls.scope} |",
        f"| Risk | {cls.risk} |",
        f"| Confidence | {cls.confidence} |",
        f"| Effort class | {effort_class_for(cls)} |",
        f"| Workflow | {workflow_for(cls)} |",
        f"| Needs research | {'yes' if cls.needs_research else 'no'} |",
        f"| Research reason | {cls.research_reason or '-'} |",
        "",
        "## Chosen architecture",
        "",
        f"- Shape: `{architecture.shape}`",
        f"- Layout: `{architecture.layout}`",
        f"- Organization: `{architecture.organization}`",
        "",
        "## Alternatives considered",
        "",
        alternatives,
        "",
        "## Architecture rationale",
        "",
        architecture.rationale,
        "",
        "## Classification rationale",
        "",
        cls.rationale,
        "",
        "## Consequences and next steps",
        "",
        "- [ ] The plan follows the chosen shape/layout/organization above.",
        "- [ ] Record deviations from this decision in the plan sidecar.",
        "",
    ]
    return "\n".join(lines)
