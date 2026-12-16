"""Deterministic, descriptive completion text. Never parse this for authority."""

from __future__ import annotations

from orchestrator.diagnosis import describe
from orchestrator.outcome import Outcome, triage_guidance
from orchestrator.pipeline_state import PipelineState

_ACTIONS = {
    "cycle": "Developer: compare the repeated failing snapshots; investigate the caller before a new order.",
    "stagnation": "Developer: reproduce the unchanged finding and check the requirement before a new order.",
    "budget": "Developer: reproduce the last finding and narrow the ticket before a new order.",
    "test-conflict": "Owner: check the reported test contract and clarify expected behaviour. Never unlock tests.",
    "test-unavailable": "Developer: check contract readability before a new order. Never bypass the lock.",
    "red": "Developer: check the RED evidence and test command before a new order.",
    "baseline": "Developer: restore a green baseline outside this run before a new order.",
    "protection": "Operator: inspect protected paths, lock and task evidence. Do not retry.",
    "builder": "Operator: check the builder process and worktree for partial writes.",
    "verifier": "Operator: check the frozen command, exit status and verifier evidence.",
    "review": "Owner: inspect both review verdicts and unresolved criteria before a new order.",
    "deadline": "Operator: check elapsed time and outstanding work; do not extend this order.",
}


def _decision(
    state: PipelineState, outcome: Outcome, retryable: bool, stage: str
) -> tuple[str, str]:
    if state.apply_error is not None:
        return (
            "apply failed",
            "Operator: reconcile target, receipt and apply journal. Do not repeat apply.",
        )
    if outcome.success:
        if state.output_artifacts:
            return "output delivered", "Owner: inspect the listed output artifacts."
        return (
            "resolved after repair" if state.repairs else "passed",
            "Owner: inspect the sealed changeset and recorded apply status.",
        )
    if outcome.pending:
        return (
            "decision pending",
            "Reviewer: decide on the sealed review in the monitor.",
        )
    if state.triage_outcome == "needs_human":
        return "clarification", "Owner: " + triage_guidance(
            "needs_human", state.triage_reason_code
        )
    if state.triage_outcome == "reject":
        return (
            "preflight rejected",
            "Owner: check repository, ticket and test contract before a new order.",
        )
    if not state.recovery.get("stop") and state.recovery["active"]:
        return (
            "interrupted",
            "Operator: inspect the open reservation and processes. Do not retry.",
        )
    if retryable:
        return (
            "interrupted",
            "Operator: verify the last milestone before a manual resume.",
        )
    stop = state.recovery.get("stop") or "rejected"
    return stop, _ACTIONS.get(
        stop, f"Operator: inspect {stage} evidence and inputs before a new order."
    )


def handoff(state: PipelineState, stage: str, retryable: bool) -> str:
    record = state.recovery
    outcome = state.outcome()
    status, action = _decision(state, outcome, retryable, stage)
    applied = (
        "failed"
        if state.apply_error is not None
        else "applied"
        if state.applied
        else "not applied"
    )
    limit = (
        state.effective_max_repairs
        if state.effective_max_repairs is not None
        else "unresolved"
    )
    gate = state.gate if record.get("gateRef") else "not verified"
    review = state.review if state.review != "missing" else "not reached"
    lines = [
        f"{state.task_id} | {state.strategy_id} | {status} | stage={stage} | milestone={record['milestone']}",
        f"Gate={gate} {record['gateRef']} | review={review} {record['reviewRef']} | "
        f"release={'yes' if outcome.merge_allowed else 'no'} | apply={applied}",
        f"Repairs reserved: {state.repairs}/{limit}. Next: {action}",
    ]
    ticket = state.order.get("ticketSha256")
    if ticket:
        lines.append("Ticket SHA-256: " + ticket)
    if state.triage_reason_code:
        lines.append("Triage: " + state.triage_reason_code)
    if state.output_artifacts:
        lines.append(
            "Outputs: " + ", ".join(sorted({a["role"] for a in state.output_artifacts}))
        )
    attempts = record["history"]
    for i, row in enumerate(attempts):
        label = f"Repair {i}" if i else "Initial build"
        paths = ", ".join(row["paths"]) or "unknown"
        target = describe(attempts[i - 1]) if i else "ticket"
        lines.append(
            f"{label} target={target} [{row['digest'][:12]}] diff={paths}; failed {describe(row)}; event={row['event']}"
        )
    if state.builder_attempts > len(attempts):
        target = describe(attempts[-1]) if attempts else "ticket"
        lines.append(
            f"Build reservation {state.builder_attempts} target={target}: gate={gate}, review={review}."
        )
    if record.get("active"):
        active = record["active"]
        lines.append(
            f"Last reservation: {active['role']} #{active['number']}; reservation alone does not prove execution."
        )
    text = "\n".join(lines)
    if len(text) > 8192:
        text = text[:3500] + "\n... see task events ...\n" + text[-4500:]
    return text


def local_handoff(task: str, state: PipelineState, stage: str) -> str:
    if state.applying:
        action = (
            "Inspect the target, receipt and apply journal. Never repeat apply blindly."
        )
    elif state.completion and not state.delivered:
        action = (
            "Reconcile only the saved completion with JetStream using the same task ID."
        )
    else:
        action = "Check JetStream, task ownership, checkpoint and processes before any new work."
    return f"{task} | unconfirmed | stage={stage}. Operator: {action}"
