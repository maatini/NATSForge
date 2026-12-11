"""Strategy catalog projection for the monitor's read-only views.

The monitor never invents a second strategy list: it maps the closed
catalog (``orchestrator.strategies.CATALOG``) stage ids onto monitor role
names. ``build_gate`` covers tester/builder/gate depending on the
strategy's gate mode, so it expands here rather than in the views.

Legacy runs without a strategy field project as ``implement``; a run
whose strategy id is absent from the catalog keeps the full implement
step list. The stepper decides on the researcher card itself (shown only
when present), while the summary keeps the older researcher handling:
``allow_researcher`` decides which strategies prepend it.
"""

from __future__ import annotations

from orchestrator.strategies import CATALOG, get_strategy

_STAGE_ROLES: dict[str, tuple[str, ...]] = {
    "triage": ("triage",),
    "research": ("researcher",),
    "plan": ("planner",),
    "test": ("tester",),
    "review": ("reviewer",),
    "sealed": (),
}

# tester-red gates run the tester-produced tests (tester, builder,
# gate); contract and baseline gates skip the tester step (builder, gate).
_GATE_STAGES: dict[str, tuple[str, ...]] = {
    "tester-red": ("tester", "builder", "gate"),
    "contract": ("builder", "gate"),
    "baseline": ("builder", "gate"),
    "none": (),
}


def strategy_roles(strategy_id: str) -> tuple[str, ...] | None:
    """Monitor roles for a catalog strategy, or ``None`` when unknown."""
    try:
        strategy = get_strategy(strategy_id)
    except (KeyError, TypeError, ValueError):
        return None
    roles: list[str] = []
    for stage in strategy.stages:
        if stage == "build_gate":
            roles.extend(_GATE_STAGES.get(strategy.gate_mode, ("builder", "gate")))
        else:
            roles.extend(_STAGE_ROLES.get(stage, ()))
    return tuple(roles)


def strategy_includes_researcher(strategy_id: str) -> bool:
    """Whether a catalog strategy may prepend a researcher step."""
    try:
        return get_strategy(strategy_id).allow_researcher
    except (KeyError, TypeError, ValueError):
        return False


def strategy_allows_apply(strategy_id: str) -> bool:
    """Whether the stepper shows an Apply step for a catalog strategy."""
    try:
        return get_strategy(strategy_id).allow_apply
    except (KeyError, TypeError, ValueError):
        return False


def strategy_output_terminal(strategy_id: str) -> bool:
    """Whether the strategy ends at the ``output`` terminal (no merge)."""
    try:
        return get_strategy(strategy_id).terminal == "output"
    except (KeyError, TypeError, ValueError):
        return False


def known_strategy_ids() -> tuple[str, ...]:
    """Catalog strategy ids, in catalog order."""
    return tuple(CATALOG)
