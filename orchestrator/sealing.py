"""Bind the retained seal to the local receipt and pipeline checkpoint."""

import hashlib
import json
from pathlib import Path

from events.review_pair import proof_hash
from events.schema import valid_acceptance
from orchestrator.acceptance import gate_proof
from orchestrator.apply import ApplyError, Receipt, load_receipt
from orchestrator.changeset import changeset_hash
from orchestrator.evidence import verified_seal
from orchestrator.outcome import acceptance_review
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.review_pair import PROTOCOL, matching_pair


def seal_payload(receipt: Receipt) -> dict:
    baseline = json.dumps(receipt.baseline, sort_keys=True, separators=(",", ":"))
    return {
        "changesetHash": receipt.changeset_hash,
        "gateEventId": receipt.gate_event_id,
        "reviewEventId": receipt.review_event_id,
        "reviewVerdict": receipt.review_verdict,
        "reviewChangesetHash": receipt.review_changeset_hash,
        "awaitingHuman": receipt.review_verdict == "needs_human",
        "baselineHash": hashlib.sha256(baseline.encode()).hexdigest(),
        **({"reviewProtocol": receipt.review_protocol,
            "reviewProofHash": proof_hash(receipt.review_pair or {})}
           if receipt.review_protocol or receipt.review_pair is not None else {}),
    }


def ensure_seal_matches(
    events: list[dict], state: PipelineState, path: Path, repo: Path
) -> None:
    seal = verified_seal(events)
    if seal is None:
        raise StateError(
            "incomplete evidence: missing seal or invalid gate or review references"
        )
    try:
        receipt = load_receipt(path)
    except (ApplyError, KeyError, TypeError, AttributeError) as exc:
        raise StateError(f"incomplete evidence: invalid receipt ({exc})") from exc
    if (
        checked_review(events, state, state.review) != state.review
        or receipt.task_id != state.task_id
        or receipt.target != str(repo)
        or state.gate != "passed"
        or receipt.review_verdict != state.review
        or receipt.review_changeset_hash != state.review_hash
        or receipt.changeset_hash != state.changeset_hash
        or changeset_hash(receipt.files) != receipt.changeset_hash
        or any(seal.get(k) != v for k, v in seal_payload(receipt).items())
    ):
        raise StateError(
            "inconsistent evidence: seal, receipt and checkpoint do not match"
        )


def checked_review(events: list[dict], state: PipelineState, verdict: str) -> str:
    """Use the same gate/review pair for first decision, seal and resume."""
    if verdict not in ("passed", "needs_human", "rejected"):
        return "unavailable"
    contract = state.acceptance
    if not state.order or not contract:
        return "unavailable"
    try:
        proof = gate_proof(contract, events, state.review_hash)
    except ValueError:
        return "unavailable"
    for event in reversed(events):
        if event["type"].startswith("factory.gate."):
            break
        if event["type"].startswith("factory.review."):
            payload = event["payload"]
            result = payload.get("acceptance")
            if (
                event["type"] != "factory.review." + verdict
                or payload.get("changesetHash") != state.review_hash
                or not valid_acceptance(result)
                or result["contractHash"] != proof["contractHash"]
            ):
                break
            pair = payload.get("reviewPair")
            if state.order.get("reviewProtocol") is not None or pair is not None:
                gate = next(e for e in reversed(events) if e["type"] == "factory.gate.passed")
                if (
                    state.order.get("reviewProtocol") != PROTOCOL
                    or not matching_pair(pair, task=state.task_id, gate=gate.get("eventId", ""),
                                      digest=state.review_hash, verdict=verdict)
                    or pair["baseCommit"] != state.order.get("baseCommit")
                    or pair["contractHash"] != proof["contractHash"]
                    or pair["criteria"] != [{k: c[k] for k in ("id", "required")} for c in contract["criteria"]]
                    or pair["reviews"][1]["results"] != result["results"]
                ):
                    return "unavailable"
            return acceptance_review(contract["criteria"], result["results"], verdict)
    return "unavailable"
