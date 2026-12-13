"""Build a seal that references the actual verdicts in a monitor fixture."""

from events.schema import AGENT_ORCHESTRATOR, make_event


def seal_events(events: list[dict], digest: str = "a" * 64) -> list[dict]:
    """Return a copy with hashes on gate and review and a seal before completion."""
    rows = list(events)
    gate = next(e for e in reversed(rows) if e["type"] == "factory.gate.passed")
    review = next(e for e in reversed(rows) if e["type"].startswith("factory.review."))
    for event in (gate, review):
        rows[rows.index(event)] = dict(event, payload={**event["payload"], "changesetHash": digest})
    verdict = review["type"].split(".")[-1]
    seal = make_event(
        gate["taskId"], AGENT_ORCHESTRATOR, "factory.run.sealed",
        {
            "changesetHash": digest,
            "gateEventId": gate["eventId"],
            "reviewEventId": review["eventId"],
            "reviewVerdict": verdict,
            "reviewChangesetHash": digest,
            "awaitingHuman": verdict == "needs_human",
        },
        timestamp=review["timestamp"],
    )
    assert rows[-1]["type"] == "factory.task.completed"
    rows.insert(-1, seal)
    return rows
