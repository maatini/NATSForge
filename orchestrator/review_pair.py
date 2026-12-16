"""Pure split-review aggregation used by agent, seal, replay and standalone apply."""

import uuid

from events.review_pair import PROTOCOL, part_binding, valid_review_pair
from orchestrator.outcome import acceptance_review


def pair_context(
    task: str, gate: str, base: str, digest: str, acceptance: dict
) -> dict:
    return dict(
        protocol=PROTOCOL,
        taskId=task,
        roundId=uuid.uuid4().hex,
        gateEventId=gate,
        baseCommit=base,
        changesetHash=digest,
        contractHash=acceptance["contractHash"],
        criteria=[
            {k: c[k] for k in ("id", "required")} for c in acceptance["criteria"]
        ],
    )


def review_part(context: dict, perspective: str, parsed: dict) -> dict:
    return dict(
        **({"finding": parsed["finding"]} if "finding" in parsed else {}),
        perspective=perspective,
        binding=part_binding(context, perspective),
        verdict=parsed.get("verdict"),
        reason=parsed.get("reason"),
        changesetHash=parsed.get("changesetHash"),
        results=parsed.get("results") if perspective == "acceptance" else {},
    )


def aggregate_pair(pair: object) -> str:
    """Invalid/missing outranks rejection, which outranks human escalation."""
    if not valid_review_pair(pair):
        return "unavailable"
    assert isinstance(pair, dict)
    code, acceptance = pair["reviews"]
    assessed = acceptance_review(pair["criteria"], acceptance["results"], "passed")
    if assessed == "unavailable":
        return assessed
    verdicts = (code["verdict"], acceptance["verdict"], assessed)
    if "rejected" in verdicts:
        return "rejected"
    return "needs_human" if "needs_human" in verdicts else "passed"


def matching_pair(
    pair: object, *, task: str, gate: str, digest: str, verdict: str
) -> bool:
    return bool(
        isinstance(pair, dict)
        and aggregate_pair(pair) == verdict
        and verdict in ("passed", "needs_human", "rejected")
        and pair["taskId"] == task
        and pair["gateEventId"] == gate
        and pair["changesetHash"] == digest
    )


def bound_pair(
    pair: object, *, task: str, gate: str, digest: str, verdict: str
) -> bool:
    """Only release-capable pairs may be sealed or applied."""
    return verdict in ("passed", "needs_human") and matching_pair(
        pair, task=task, gate=gate, digest=digest, verdict=verdict
    )


def verified_pair_seal(events: list[dict], seal: dict) -> bool:
    """Legacy evidence stays legacy; new origins cannot downgrade to one review."""
    from events.review_pair import proof_hash

    origins = [e for e in events if e["type"] == "factory.task.created"]
    review = next(
        (e for e in reversed(events) if e["type"].startswith("factory.review.")), None
    )
    gate = next(
        (e for e in reversed(events) if e["type"].startswith("factory.gate.")), None
    )
    pair = review.get("payload", {}).get("reviewPair") if review else None
    protocols = [e.get("payload", {}).get("reviewProtocol") for e in origins]
    if not any(protocols) and not seal.get("reviewProtocol") and pair is None:
        return True
    if not gate or not review or not origins:
        return False
    if (
        seal.get("reviewProtocol") != PROTOCOL
        or any(p != PROTOCOL for p in protocols)
        or gate.get("eventId") != seal.get("gateEventId")
        or review.get("eventId") != seal.get("reviewEventId")
        or not bound_pair(
            pair,
            task=review.get("taskId", ""),
            gate=gate.get("eventId", ""),
            digest=seal.get("changesetHash", ""),
            verdict=seal.get("reviewVerdict", ""),
        )
    ):
        return False
    assert isinstance(pair, dict)
    gate_acceptance = gate["payload"].get("acceptance")
    if not isinstance(gate_acceptance, dict):
        return False
    if (
        seal.get("reviewProofHash") != proof_hash(pair)
        or any(e.get("taskId") != pair["taskId"] for e in [gate, *origins])
        or gate_acceptance.get("contractHash") != pair["contractHash"]
        or review["payload"].get("acceptance")
        != dict(
            contractHash=pair["contractHash"], results=pair["reviews"][1]["results"]
        )
    ):
        return False
    gate_index = events.index(gate)
    return not any(
        e["type"] in ("factory.repair.started", "factory.changeset")
        for e in events[gate_index + 1 :]
    )
