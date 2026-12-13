"""Closed strategy catalog for the factory pipeline (strategy triage, layer 0).

The catalog is data, not behaviour scattered across stages: each entry
names the stage subsequence a run walks, the gate mode, and the terminal
outcome. ``STAGES`` stays the resume/checkpoint vocabulary; a strategy's
stages are a subsequence of it minus ``created``/``done``.

Unknown strategy ids are a contract error, never a fallback. The catalog
is validated at import time; a malformed catalog is a programming error
that fails fast in tests.
"""

from __future__ import annotations

from dataclasses import dataclass

CATALOG_VERSION = 3

# Stage vocabulary shared with orchestrator.pipeline.STAGES (re-exported
# from there). Kept here so the catalog can validate itself at import
# time without a circular import; a test pins the two tuples together.
# ``triage`` (catalog v3) is the autonomous-classification stage: every
# executable strategy starts there, before research/plan.
STAGES: tuple[str, ...] = (
    "created",
    "triage",
    "research",
    "plan",
    "test",
    "build_gate",
    "review",
    "sealed",
    "done",
)

GATE_MODES = ("tester-red", "contract", "baseline", "none")
TERMINALS = ("merge", "output", "reject")

# Rejection reason taxonomy (closed set). Deterministic codes come from
# the preflight mapping; planner codes escalate to a human decision and
# never produce the terminal reject outcome in v1.
REASON_CODES = (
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

# Planner-layer codes the planner may name on its strategy line.
PLANNER_REASON_CODES = (
    "no_testable_acceptance",
    "scope_too_large",
    "requires_external_state",
    "forbidden_action",
    "ambiguous_ticket",
)

# Deterministic outcomes an explicit operator hint may override. The
# remaining deterministic codes (repo_missing, invalid_contract,
# gate_binary_missing) abort the run regardless of the hint.
HINT_OVERRIDABLE = ("missing_contract", "empty_repo", "stack_mismatch_hint")


@dataclass(frozen=True)
class Strategy:
    id: str
    stages: tuple[str, ...]  # subset of STAGES, in run order
    gate_mode: str  # "tester-red" | "contract" | "baseline" | "none"
    terminal: str  # "merge" | "output" | "reject"
    allow_researcher: bool = False
    allow_repair: bool = True
    allow_apply: bool = True


CATALOG: dict[str, Strategy] = {
    "implement": Strategy(
        id="implement",
        stages=("triage", "plan", "test", "build_gate", "review", "sealed"),
        gate_mode="tester-red",
        terminal="merge",
        allow_researcher=True,
        allow_repair=True,
        allow_apply=True,
    ),
    "research-only": Strategy(
        id="research-only",
        stages=("triage", "research", "plan"),
        gate_mode="none",
        terminal="output",
        allow_researcher=True,
        allow_repair=False,
        allow_apply=False,
    ),
    "docs": Strategy(
        id="docs",
        stages=("triage", "plan", "build_gate", "review", "sealed"),
        gate_mode="contract",
        terminal="merge",
        allow_researcher=True,
        allow_repair=True,
        allow_apply=True,
    ),
    "refactor": Strategy(
        id="refactor",
        stages=("triage", "plan", "build_gate", "review", "sealed"),
        gate_mode="baseline",
        terminal="merge",
        allow_researcher=True,
        allow_repair=True,
        allow_apply=True,
    ),
    "test-only": Strategy(
        id="test-only",
        stages=("triage", "plan", "test"),
        gate_mode="none",
        terminal="output",
        allow_researcher=True,
        allow_repair=False,
        allow_apply=False,
    ),
    "reject": Strategy(
        id="reject",
        stages=(),
        gate_mode="none",
        terminal="reject",
        allow_researcher=False,
        allow_repair=False,
        allow_apply=False,
    ),
}

# The operator may also pass "auto" (the triage agent classifies).
HINT_IDS = ("auto", *CATALOG)

# Researcher automation (catalog v3): ``auto`` follows the triage
# record's needsResearch, ``on`` always runs the researcher, ``off``
# suppresses it except for the research-only workflow.
RESEARCH_MODES = ("auto", "on", "off")


class UnknownStrategyError(ValueError):
    """A strategy id outside the closed catalog."""


def validate_catalog(catalog: dict[str, Strategy] | None = None) -> None:
    """Fail fast on a malformed catalog. Called at import time."""
    entries = CATALOG if catalog is None else catalog
    order = {stage: index for index, stage in enumerate(STAGES)}
    for strategy in entries.values():
        if strategy.id not in entries or entries[strategy.id] is not strategy:
            raise ValueError(f"catalog key mismatch for strategy {strategy.id!r}")
        if strategy.gate_mode not in GATE_MODES:
            raise ValueError(f"strategy {strategy.id}: unknown gate mode {strategy.gate_mode!r}")
        if strategy.terminal not in TERMINALS:
            raise ValueError(f"strategy {strategy.id}: unknown terminal {strategy.terminal!r}")
        indexes = []
        for stage in strategy.stages:
            if stage not in order:
                raise ValueError(f"strategy {strategy.id}: unknown stage {stage!r}")
            if stage in ("created", "done"):
                raise ValueError(f"strategy {strategy.id}: stage {stage!r} is not runnable")
            indexes.append(order[stage])
        if indexes != sorted(indexes) or len(set(indexes)) != len(indexes):
            raise ValueError(f"strategy {strategy.id}: stages out of order or repeated")
        if "review" in strategy.stages:
            gate_index = order["build_gate"]
            review_index = order["review"]
            if "build_gate" not in strategy.stages or indexes.index(gate_index) > indexes.index(review_index):
                raise ValueError(f"strategy {strategy.id}: review needs a gate stage before it")
        if "sealed" in strategy.stages and "review" not in strategy.stages:
            raise ValueError(f"strategy {strategy.id}: sealed needs review")
        if strategy.terminal == "merge" and "sealed" not in strategy.stages:
            raise ValueError(f"strategy {strategy.id}: merge terminal needs the sealed stage")


validate_catalog()


def get_strategy(strategy_id: str) -> Strategy:
    """Return the catalog entry; unknown ids are a contract error."""
    try:
        return CATALOG[strategy_id]
    except (KeyError, TypeError):
        raise UnknownStrategyError(f"unknown strategy: {strategy_id}") from None


def next_stage(strategy: Strategy, checkpoint: str, research_required: bool) -> str | None:
    """First unacknowledged catalog stage, including optional research."""
    for stage in STAGES[STAGES.index(checkpoint) + 1:]:
        if stage in strategy.stages:
            return stage
        if stage == "research" and strategy.allow_researcher and research_required:
            return stage
    return None


def is_valid_strategy_id(strategy_id: object) -> bool:
    return isinstance(strategy_id, str) and strategy_id in CATALOG


def is_valid_hint(hint: object) -> bool:
    return isinstance(hint, str) and hint in HINT_IDS
