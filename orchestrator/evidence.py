"""Necessary evidence for a retained task, without claiming audit completeness."""

from orchestrator.review_pair import verified_pair_seal


def _last_seal(events: list[dict]) -> dict | None:
    return next(
        (row["payload"] for row in reversed(events) if row["type"] == "factory.run.sealed"),
        None,
    )


def intact_history(events: list[dict], *, require_seal: bool = False) -> bool:
    if not any(row["type"] == "factory.task.created" for row in events):
        return False
    data = _last_seal(events)
    if data is None:
        return not require_seal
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


def verified_seal(events: list[dict]) -> dict | None:
    """Return the seal only if its referenced gate and review approved this hash."""
    if not intact_history(events, require_seal=True):
        return None
    data = _last_seal(events)
    assert data is not None
    # No gate or review from before the latest repair can authorize a seal.
    boundary = next((i + 1 for i in reversed(range(len(events)))
                     if events[i]["type"] == "factory.repair.started"), 0)
    current = events[boundary:]
    if boundary and _last_seal(current) is None:
        return None
    digest = data.get("changesetHash")
    verdict = data.get("reviewVerdict")
    if (
        not isinstance(digest, str)
        or not digest
        or digest != data.get("reviewChangesetHash")
        or verdict not in ("passed", "needs_human")
    ):
        return None
    for prefix, kind, ref in (
        ("factory.gate.", "factory.gate.passed", data["gateEventId"]),
        ("factory.review.", f"factory.review.{verdict}", data["reviewEventId"]),
    ):
        if not any(
            row["type"] == kind
            and row.get("eventId") == ref
            and row["payload"].get("changesetHash") == digest
            for row in current
        ):
            return None
        # A replay can repeat a verdict with another ID. A different digest,
        # a rejection or a new human request supersedes the earlier decision.
        latest = next(row for row in reversed(events) if row["type"].startswith(prefix))
        if latest["type"] != kind or latest["payload"].get("changesetHash") != digest:
            return None
        if verdict == "needs_human" and prefix == "factory.review." and latest.get("eventId") != ref:
            return None
    return data if verified_pair_seal(events, data) else None
