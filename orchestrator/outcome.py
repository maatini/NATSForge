"""Pure verdict shared by CLI checkpoints and monitor event projections."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from orchestrator.strategies import get_strategy


@dataclass(frozen=True)
class Outcome:
    success: bool = False
    merge_allowed: bool = False
    pending: bool = False


_REQUIRED_ROLES = {
    "research-only": {"research", "plan"},
    "test-only": {"tester", "tester-lock"},
}


def _artifact_roles(artifacts: Iterable[Mapping[str, Any]]) -> set[str]:
    roles = set()
    for item in artifacts:
        if not isinstance(item, Mapping):
            continue
        role, path, digest = item.get("role"), item.get("path"), item.get("sha256")
        if (
            isinstance(role, str)
            and isinstance(path, str) and path.strip()
            and isinstance(digest, str) and re.fullmatch(r"[a-fA-F0-9]{64}", digest)
            and item.get("action", "write") == "write"
        ):
            roles.add(role)
    return roles


def decide_outcome(
    *,
    strategy_id: str,
    completed: bool,
    gate: str,
    review: str,
    sealed: bool,
    triage_outcome: str = "",
    artifacts: Iterable[Mapping[str, Any]] = (),
    reason: str = "",
    aborted: bool = False,
    human_approved: bool = False,
    apply_error: str | None = None,
) -> Outcome:
    """Callers validate seal references and any human approval against their evidence."""
    terminal = get_strategy(strategy_id).terminal
    if aborted or terminal == "reject":
        return Outcome()
    if triage_outcome not in ("", "run"):
        return Outcome(pending=triage_outcome == "needs_human")
    if terminal == "output":
        # Gate defaults to "rejected" in checkpoints even when no gate ran.
        return Outcome(
            success=completed and not reason and apply_error is None
            and _REQUIRED_ROLES[strategy_id] <= _artifact_roles(artifacts)
        )
    if not sealed or gate != "passed":
        return Outcome()
    pending = review == "needs_human" and not human_approved
    allowed = completed and (review == "passed" or (review == "needs_human" and human_approved))
    return Outcome(success=allowed and apply_error is None, merge_allowed=allowed, pending=pending)
