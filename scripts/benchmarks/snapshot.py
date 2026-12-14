"""Read-only export in the factory sandbox; evidence replay on the operator side."""

import subprocess
from pathlib import Path

from events.schema import AGENT_REVIEWER, AGENT_VERIFIER, validate_event
from orchestrator.acceptance import gate_proof
from orchestrator.changeset import changeset_hash, ignored_paths, snapshot_changes
from orchestrator.evidence import intact_history
from orchestrator.nats_client import completion_present, verify_history
from orchestrator.outcome import decide_outcome
from orchestrator.pipeline_state import PipelineState
from orchestrator.sealing import ensure_seal_matches
from scripts.benchmarks import lite


def export(worktree: Path, base: str, expected: str) -> str:
    """Never stage files. Include untracked files that a plain git diff would omit."""

    def git(*args, no_index=False):
        proc = subprocess.run(
            ["git", *args], cwd=worktree, capture_output=True, timeout=30
        )
        if proc.returncode != (1 if no_index else 0):
            raise ValueError("git snapshot failed")
        return proc.stdout.decode("utf-8")

    if not (worktree / ".git").exists() or git("rev-parse", "HEAD").strip() != base:
        raise ValueError("wrong repository base")
    entries = snapshot_changes(worktree)
    if changeset_hash(entries) != expected or ignored_paths(worktree):
        raise ValueError("snapshot mismatch or unexpected ignored files")
    if any(entry.action == "symlink" for entry in entries):
        raise ValueError("symlink not supported by pilot")
    flags = ("diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames")
    patch = git(*flags, "HEAD", "--")
    for name in git("ls-files", "-z", "--others", "--exclude-standard").split("\0"):
        if name:
            patch += git(*flags, "--no-index", "--", "/dev/null", name, no_index=True)
    if (
        not patch
        or snapshot_changes(worktree) != entries
        or git("rev-parse", "HEAD").strip() != base
    ):
        raise ValueError("empty or mutated snapshot")
    return patch


def _latest(events, prefix):
    return next((e for e in reversed(events) if e["type"].startswith(prefix)), None)


def decisions(events: list, state: PipelineState, receipt: Path) -> dict:
    for event in events:
        validate_event(event)
        if event["taskId"] != state.task_id or not event.get("eventId"):
            raise ValueError("foreign or unbound evidence")
    if not (
        state.delivered
        and state.completion
        and completion_present(events, state.completion)
        and intact_history(events)
        and state.strategy_id == "implement"
    ):
        raise ValueError("missing completion, origin or wrong strategy")
    verify_history(events, state.evidence)
    origin = _latest(events, "factory.task.created")
    if origin["payload"].get("orderHash") != lite.digest(state.order) or events[
        len(state.evidence) :
    ] != [state.completion]:
        raise ValueError("unexpected order or evidence after checkpoint")
    done = state.completion["payload"]
    if (
        done["strategyId"] != "implement"
        or done["gate"] != state.gate
        or done["review"] != state.review
        or done["retryable"]
        or state.applied
        or state.apply_error
    ):
        raise ValueError("inconsistent completion")
    last_gate = _latest(events, "factory.gate.")
    change = state.changeset_hash
    if (
        not last_gate
        or last_gate["agentId"] != AGENT_VERIFIER
        or not change
        or last_gate["type"] != "factory.gate." + state.gate
        or last_gate["payload"].get("changesetHash") != change
    ):
        raise ValueError("no bound verifier decision")
    review = "not_reached"
    sealed = False
    if state.gate == "passed":
        gate_proof(state.acceptance, events, change)
        latest = _latest(events[events.index(last_gate) + 1 :], "factory.review.")
        review = state.review
        if review in ("passed", "needs_human", "rejected"):
            if (
                not latest
                or latest["agentId"] != AGENT_REVIEWER
                or latest["type"] != "factory.review." + review
                or latest["payload"].get("changesetHash") != change
                or state.review_hash != change
            ):
                raise ValueError("unbound review")
        else:
            review = "unavailable"
        if review in ("passed", "needs_human"):
            ensure_seal_matches(events, state, receipt, Path(state.order["repo"]))
            sealed = True
    outcome = decide_outcome(
        strategy_id="implement",
        completed=True,
        gate=state.gate,
        review=review,
        sealed=sealed,
        triage_outcome=state.triage_outcome,
    )
    if outcome.merge_allowed:
        decision = "passed"
    elif state.gate == "rejected" or review == "rejected":
        decision = "rejected"
    else:
        decision = "needs_human" if outcome.pending else "unavailable"
    return dict(
        gate=state.gate,
        review=review,
        decision=decision,
        evidence=True,
        repairs=state.repairs,
    )


def recheck(worktree, job, protected):
    """In the isolated evaluator, after applying the diff and before the test patch."""
    if job["kind"] != "candidate":
        raise ValueError("expected a candidate job")
    if any(entry.path in protected for entry in snapshot_changes(worktree)):
        raise ValueError("candidate collides with hidden tests")
    patch = export(worktree, job["base_commit"], job["changeset_hash"])
    if lite.sha(patch) != job["patch_sha256"]:
        raise ValueError("reconstructed diff mismatch")
    return job["changeset_hash"]
