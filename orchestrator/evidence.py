"""Necessary evidence for a retained task; not a claim of audit completeness."""


def intact_history(events: list[dict], *, require_seal: bool = False) -> bool:
    if not any(row["type"] == "factory.task.created" for row in events):
        return False
    seal = next(
        (row for row in reversed(events) if row["type"] == "factory.run.sealed"), None
    )
    if not seal:
        return not require_seal
    data = seal["payload"]
    gate, review = data.get("gateEventId"), data.get("reviewEventId")
    return bool(
        gate
        and review
        and any(
            row["type"] == "factory.gate.passed" and row.get("eventId") == gate
            for row in events
        )
        and any(
            row["type"] in ("factory.review.passed", "factory.review.needs_human")
            and row.get("eventId") == review
            for row in events
        )
    )
