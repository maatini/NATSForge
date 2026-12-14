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


def triage_guidance(outcome: str, reason_code: str) -> str:
    """A stopped triage has no review, seal or decision to approve."""
    if outcome != "needs_human":
        return ""
    if reason_code == "stack_mismatch_hint":
        return (
            "The ticket mentions another stack. If Python and pytest are correct, "
            "select strategy implement for an implementation task. Otherwise, "
            "declare the test command in factory.toml. Restart with a new task ID."
        )
    action = {
        "empty_repo": "Check the target repository and test contract",
        "scope_too_large": "Split the ticket into smaller tasks",
        "no_testable_acceptance": "Add testable acceptance criteria",
        "requires_external_state": "Specify the required external inputs",
        "forbidden_action": "Remove the unsupported action",
    }.get(reason_code, "Clarify the ticket")
    return f"{action} and restart with a new task ID."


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
    if aborted or terminal == "reject" or triage_outcome not in ("", "run"):
        return Outcome()
    if terminal == "output":
        # Gate defaults to "rejected" in checkpoints even when no gate ran.
        return Outcome(
            success=completed and not reason and apply_error is None
            and _REQUIRED_ROLES[strategy_id] <= _artifact_roles(artifacts)
        )
    if not sealed or gate != "passed":
        return Outcome()
    pending = completed and review == "needs_human" and not human_approved
    allowed = completed and (review == "passed" or (review == "needs_human" and human_approved))
    return Outcome(success=allowed and apply_error is None, merge_allowed=allowed, pending=pending)


def acceptance_review(criteria: list[dict], results: Any, verdict: str) -> str:
    """A semantic assessment may downgrade a verdict, never promote it."""
    if verdict not in ("passed", "needs_human"):
        return "rejected" if verdict == "rejected" else "unavailable"
    if (
        not isinstance(results, dict)
        or set(results) != {c["id"] for c in criteria}
        or any(
            v not in ("VERIFIED", "FAILED", "NOT_VERIFIED") for v in results.values()
        )
    ):
        return "unavailable"
    required = {results[c["id"]] for c in criteria if c["required"]}
    if not required or "FAILED" in required:
        return "rejected"
    return "needs_human" if "NOT_VERIFIED" in required else verdict
