"""Gate/review notifications are a best-effort projection of the stream."""

from __future__ import annotations

import io
import json

from events.schema import (
    AGENT_HUMAN,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.notifications import (
    Notification,
    NotificationRouter,
    build_notification,
    log_sender,
    notification_text,
    webhook_sender,
)

TID = "abcdef01-2345-4678-9abc-def012345678"


def _event(type_: str, payload: dict, agent: str = AGENT_VERIFIER) -> dict:
    return make_event(TID, agent, SUBJECTS[type_], payload, event_id=f"evt-{type_}")


def test_build_notification_for_gate_and_review():
    gate = build_notification(
        _event("factory.gate.passed", {"reason": "8 tests green"}),
        base_url="http://127.0.0.1:8765",
    )
    assert gate is not None
    assert gate.title.startswith("Gate passed")
    assert "8 tests green" in gate.body
    assert gate.tone == "ok"
    assert gate.url.endswith(f"/tasks/{TID}")

    review = build_notification(
        _event("factory.review.needs_human", {"reason": "product sign-off"})
    )
    assert review is not None
    assert review.title.startswith("Human decision required")
    assert review.tone == "run"


def test_human_decision_notification_reflects_decision():
    approved = build_notification(
        _event(
            "factory.human.decision",
            {"decision": "approved", "reason": "risk accepted"},
            agent=AGENT_HUMAN,
        )
    )
    assert approved is not None
    assert approved.title.startswith("Human approved")
    assert approved.tone == "ok"
    assert "risk accepted" in approved.body

    rejected = build_notification(
        _event("factory.human.decision", {"decision": "rejected"}, agent=AGENT_HUMAN)
    )
    assert rejected is not None
    assert rejected.tone == "fail"


def test_ignored_event_types_return_none():
    assert build_notification(_event("factory.tool.call", {"tool": "Read"})) is None


def test_router_dedupes_by_event_id_and_keeps_going_after_sender_error():
    delivered: list[Notification] = []

    def broken(_notification):
        raise RuntimeError("webhook down")

    router = NotificationRouter([broken, delivered.append])
    event = _event("factory.gate.rejected", {"reason": "red"})
    first = router.handle(event)
    second = router.handle(event)
    assert first is not None
    assert second is None
    assert len(delivered) == 1


def test_router_limit_evicts_old_ids():
    delivered: list[Notification] = []
    router = NotificationRouter([delivered.append], limit=1)

    def event(event_id: str) -> dict:
        return make_event(
            TID,
            AGENT_VERIFIER,
            SUBJECTS["factory.gate.passed"],
            {},
            event_id=event_id,
        )

    router.handle(event("a"))
    router.handle(event("b"))  # evicts "a"
    router.handle(event("a"))  # treated as new again
    assert len(delivered) == 3


def test_log_sender_and_text():
    stream = io.StringIO()
    notification = Notification(
        task_id=TID,
        event_type="factory.gate.passed",
        event_id="e",
        title="Gate passed",
        body="Gate passed · abcdef01",
        timestamp="2026-12-09T10:00:00+00:00",
        tone="ok",
        url="http://x/tasks/1",
    )
    log_sender(stream)(notification)
    assert "Gate passed" in stream.getvalue()
    assert "http://x/tasks/1" in notification_text(notification)


def test_webhook_sender_posts_json(monkeypatch):
    captured: list[dict] = []

    class Response:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def fake_urlopen(request, timeout):
        captured.append(
            {
                "url": request.full_url,
                "body": json.loads(request.data),
                "timeout": timeout,
                "method": request.get_method(),
            }
        )
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    notification = Notification(
        task_id=TID,
        event_type="factory.gate.passed",
        event_id="e",
        title="Gate passed",
        body="Gate passed",
        timestamp="",
        tone="ok",
    )
    webhook_sender("http://hooks.example/factory", timeout=2)(notification)
    assert captured[0]["url"] == "http://hooks.example/factory"
    assert captured[0]["body"]["taskId"] == TID
    assert captured[0]["method"] == "POST"
    assert captured[0]["timeout"] == 2


async def test_notifier_consumes_gate_and_review_events(nats_url: str):
    import asyncio

    from events.schema import STREAM_NAME
    from monitor.notifications import run_notifier
    from orchestrator.nats_client import connect_js, publish_event

    delivered: list[Notification] = []
    router = NotificationRouter([delivered.append])
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_notifier(nats_url, router, durable="test-notifier", stop=stop)
    )
    nc, js = await connect_js(nats_url)
    try:
        for _ in range(100):
            try:
                await js.consumer_info(STREAM_NAME, "test-notifier")
                break
            except Exception:
                await asyncio.sleep(0.05)
        await publish_event(
            js,
            _event("factory.gate.rejected", {"reason": "red"}, agent=AGENT_VERIFIER),
        )
        await publish_event(
            js,
            _event("factory.review.needs_human", {"reason": "sign-off"}, agent=AGENT_HUMAN),
        )
        await publish_event(js, _event("factory.tool.call", {"tool": "Read"}))
    finally:
        await nc.close()

    for _ in range(100):
        if len(delivered) >= 2:
            break
        await asyncio.sleep(0.05)
    stop.set()
    await task
    assert [item.event_type for item in delivered] == [
        "factory.gate.rejected",
        "factory.review.needs_human",
    ]
