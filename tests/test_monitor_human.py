"""Human-in-the-loop: reviewer request, human decision, bound apply."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from events.schema import (
    AGENT_HUMAN,
    AGENT_ORCHESTRATOR,
    AGENT_REVIEWER,
    AGENT_VERIFIER,
    SUBJECTS,
    make_event,
)
from monitor.app import create_app
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view, role_label
from monitor.status import summarize
from orchestrator.apply import Receipt
from orchestrator.changeset import changeset_hash, snapshot_baseline, snapshot_changes
from orchestrator.worktree import ensure_git_repo
from tests.monitor_events import seal_events

TASK_ID = "human-task"
REVIEW_EVENT_ID = "review-human-1"


def _events(*, decision: str | None = None, decision_hash: str = "a" * 64) -> list[dict]:
    events = [
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.created"],
            {"ticketPath": "/tickets/t.md", "repo": "/repos/alpha", "worktree": "/wt"},
        ),
        make_event(TASK_ID, AGENT_VERIFIER, SUBJECTS["factory.verifier.started"], {}),
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.gate.passed"],
            {"reason": "tests green"},
            event_id="gate-1",
        ),
        make_event(
            TASK_ID,
            AGENT_REVIEWER,
            SUBJECTS["factory.agent.started"],
            {"role": "reviewer"},
        ),
        make_event(
            TASK_ID,
            AGENT_REVIEWER,
            SUBJECTS["factory.review.needs_human"],
            {"reason": "needs product sign-off", "requiresDecision": True},
            event_id=REVIEW_EVENT_ID,
        ),
        make_event(
            TASK_ID,
            AGENT_ORCHESTRATOR,
            SUBJECTS["factory.task.completed"],
            {"gate": "passed", "review": "needs_human", "awaitingHuman": True},
        ),
    ]
    events = seal_events(events, decision_hash)
    if decision is not None:
        events.append(
            make_event(
                TASK_ID,
                AGENT_HUMAN,
                SUBJECTS["factory.human.decision"],
                {
                    "decision": decision,
                    "reason": "reviewed by a human",
                    "reviewEventId": REVIEW_EVENT_ID,
                    "changesetHash": decision_hash,
                },
                event_id="human-1",
            )
        )
    return events


def _summarize(events):
    return summarize(TASK_ID, events)


def test_needs_human_waits_and_blocks_merge():
    summary = _summarize(_events())
    assert summary.review == "needs_human"
    assert summary.human == "missing"
    assert summary.stage == "human"
    assert summary.completed is True
    assert summary.awaiting_human is True
    assert summary.merge_allowed is False


def test_approved_decision_releases_merge():
    summary = _summarize(_events(decision="approved"))
    assert summary.human == "approved"
    assert summary.stage == "done"
    assert summary.awaiting_human is False
    assert summary.merge_allowed is True


def test_rejected_decision_keeps_merge_blocked():
    summary = _summarize(_events(decision="rejected"))
    assert summary.human == "rejected"
    assert summary.merge_allowed is False
    assert not summary.outcome.pending
    assert not summary.awaiting_human
    assert summary.stage == "done"


def test_no_human_prompt_without_verified_seal(tmp_path):
    events = [event for event in _events() if event["type"] != "factory.run.sealed"]
    index = EventIndex()
    for event in events:
        index.ingest(event)
    summary = index.summary(TASK_ID)
    assert not summary.awaiting_human and not summary.merge_allowed
    client = TestClient(create_app(index=index, worktree_root=tmp_path))
    for path in ("/", f"/tasks/{TASK_ID}"):
        html = client.get(path).text
        assert "Seal missing or invalid" in html
        assert "Decide now" not in html and "Needs decision" not in html
        assert 'class="decision-form"' not in html


def test_flow_records_reviewer_request_and_human_stage():
    flow = build_flow(_events(decision="approved"))
    reviewer = [run for run in flow.runs if run.role == "reviewer"][-1]
    human = [run for run in flow.runs if run.role == "human"][-1]
    assert reviewer.status == "needs_human"
    assert human.status == "approved"
    assert flow.outcome.human == "approved"
    assert flow.outcome.merge_allowed is True

    view = flow_view(flow)
    assert view["outcome"]["human_label"] == "approved"
    assert view["outcome"]["merge_label"] == "YES"
    assert any(card["role"] == "Human" for card in view["cards"])


def test_flow_waits_without_decision():
    flow = build_flow(_events())
    assert flow.outcome.human == "missing"
    assert flow.outcome.merge_allowed is False
    assert "waiting for a human decision" in flow_view(flow)["outcome"]["reason_detail"]
    assert role_label("human") == "Human"


def _sealed(tmp_path: Path) -> tuple[Path, Path, Path, EventIndex, Receipt]:
    root = tmp_path / "worktrees"
    root.mkdir()
    worktree = root / TASK_ID
    worktree.mkdir()
    (worktree / "mod.txt").write_text("old\n")
    ensure_git_repo(worktree)
    baseline = snapshot_baseline(worktree)
    (worktree / "mod.txt").write_text("new\n")
    target = tmp_path / "target"
    target.mkdir()
    (target / "mod.txt").write_text("old\n")
    entries = snapshot_changes(worktree)
    receipt = Receipt(
        task_id=TASK_ID,
        changeset_hash=changeset_hash(entries),
        files=entries,
        baseline=baseline,
        gate_event_id="gate-1",
        review_event_id=REVIEW_EVENT_ID,
        review_verdict="needs_human",
        target=str(target.resolve()),
        review_changeset_hash=changeset_hash(entries),
    )
    receipt_file = root / "_meta" / TASK_ID / "receipt.json"
    receipt_file.parent.mkdir(parents=True)
    receipt_file.write_text(json.dumps(receipt.to_dict(), indent=2) + "\n")

    index = EventIndex()
    events = _events(decision_hash=receipt.changeset_hash)
    # The monitor needs the real worktree to show the diff.
    events[0]["payload"]["worktree"] = str(worktree)
    events[0]["payload"]["repo"] = str(target)
    for event in events:
        index.ingest(event)
    return root, target, worktree, index, receipt


def test_changes_wait_for_human_then_allow_bound_apply(tmp_path: Path):
    root, target, _worktree, index, receipt = _sealed(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))

    before = client.get(f"/tasks/{TASK_ID}/changes").text
    assert "Waiting for a human decision" in before
    assert "Dry run" not in before

    index.ingest(
        make_event(
            TASK_ID,
            AGENT_HUMAN,
            SUBJECTS["factory.human.decision"],
            {
                "decision": "approved",
                "reason": "risk accepted",
                "reviewEventId": REVIEW_EVENT_ID,
                "changesetHash": receipt.changeset_hash,
            },
            event_id="human-1",
        )
    )
    after = client.get(f"/tasks/{TASK_ID}/changes").text
    assert "Waiting for a human decision" not in after
    assert "Dry run" in after

    token = client.app.state.apply_token
    dry = client.post(f"/tasks/{TASK_ID}/apply/dry-run", data={"token": token})
    assert dry.status_code == 200
    assert "Dry run ok" in dry.text
    assert (target / "mod.txt").read_text() == "old\n"


def test_status_marks_forged_decision_invalid():
    events = _events()
    events.append(
        make_event(
            TASK_ID,
            AGENT_HUMAN,
            SUBJECTS["factory.human.decision"],
            {
                "decision": "approved",
                "reason": "forged",
                "reviewEventId": REVIEW_EVENT_ID,
                "changesetHash": "other-hash",
            },
            event_id="human-1",
        )
    )
    summary = _summarize(events)
    assert summary.human == "invalid"
    assert summary.merge_allowed is False
    flow = build_flow(events)
    assert flow.outcome.human == "invalid"
    assert flow.outcome.merge_allowed is False


def test_forged_binding_blocks_apply_even_when_approved(tmp_path: Path):
    root, target, _worktree, index, _receipt = _sealed(tmp_path)
    index.ingest(
        make_event(
            TASK_ID,
            AGENT_HUMAN,
            SUBJECTS["factory.human.decision"],
            {
                "decision": "approved",
                "reason": "rubber stamp",
                "reviewEventId": REVIEW_EVENT_ID,
                "changesetHash": "0" * 64,
            },
            event_id="human-1",
        )
    )
    client = TestClient(create_app(index=index, worktree_root=root))
    changes = client.get(f"/tasks/{TASK_ID}/changes").text
    assert "does not match the sealed changeset" in changes
    assert "Dry run" not in changes

    token = client.app.state.apply_token
    dry = client.post(f"/tasks/{TASK_ID}/apply/dry-run", data={"token": token})
    assert "Cannot apply" in dry.text
    assert (target / "mod.txt").read_text() == "old\n"


def _capture_publish(monkeypatch):
    captured: list[dict] = []

    class FakeNC:
        async def close(self):
            return None

    async def fake_connect(_url):
        return FakeNC(), object()

    async def fake_publish(_js, event):
        captured.append(event)

    monkeypatch.setattr("monitor.deps.connect_js", fake_connect)
    monkeypatch.setattr("monitor.deps.publish_event", fake_publish)
    return captured


def test_decision_endpoint_publishes_bound_human_event(tmp_path: Path, monkeypatch):
    root, _target, _worktree, index, receipt = _sealed(tmp_path)
    captured = _capture_publish(monkeypatch)
    client = TestClient(create_app(index=index, worktree_root=root))
    token = client.app.state.control_token

    missing_reason = client.post(
        f"/tasks/{TASK_ID}/decision",
        data={"token": token, "decision": "approved"},
    )
    assert missing_reason.status_code == 200
    assert "reason is required" in missing_reason.text

    response = client.post(
        f"/tasks/{TASK_ID}/decision",
        data={"token": token, "decision": "approved", "reason": "risk accepted",
              "reviewEventId": REVIEW_EVENT_ID, "changesetHash": receipt.changeset_hash},
    )
    assert response.status_code == 204
    event = captured[0]
    assert event["agentId"] == "human"
    assert event["type"] == SUBJECTS["factory.human.decision"]
    assert event["payload"]["decision"] == "approved"
    assert event["payload"]["reviewEventId"] == REVIEW_EVENT_ID
    assert event["payload"]["changesetHash"] == receipt.changeset_hash


def test_decision_endpoint_requires_seal_even_when_receipt_exists(tmp_path, monkeypatch):
    root, _, _, sealed, _ = _sealed(tmp_path)
    index = EventIndex()
    for event in sealed.events(TASK_ID):
        if event["type"] != "factory.run.sealed":
            index.ingest(event)
    captured = _capture_publish(monkeypatch)
    client = TestClient(create_app(index=index, worktree_root=root))
    response = client.post(
        f"/tasks/{TASK_ID}/decision",
        data={"token": client.app.state.control_token, "decision": "approved", "reason": "checked"},
    )
    assert not captured
    assert "no open human decision request" in response.text


def test_decision_endpoint_rejects_duplicates_and_bad_tokens(tmp_path: Path, monkeypatch):
    root, _target, _worktree, index, _receipt = _sealed(tmp_path)
    _capture_publish(monkeypatch)
    client = TestClient(create_app(index=index, worktree_root=root))
    token = client.app.state.control_token

    bad = client.post(f"/tasks/{TASK_ID}/decision", data={"decision": "approved"})
    assert bad.status_code == 400

    index.ingest(
        make_event(
            TASK_ID,
            AGENT_HUMAN,
            SUBJECTS["factory.human.decision"],
            {
                "decision": "approved",
                "reason": "done",
                "reviewEventId": REVIEW_EVENT_ID,
                "changesetHash": "x",
            },
            event_id="human-1",
        )
    )
    duplicate = client.post(
        f"/tasks/{TASK_ID}/decision",
        data={"token": token, "decision": "rejected", "reason": "again"},
    )
    assert duplicate.status_code == 200
    assert "already recorded" in duplicate.text


def test_task_page_shows_decision_form_and_recorded_decision(tmp_path: Path):
    root, _target, _worktree, index, receipt = _sealed(tmp_path)
    client = TestClient(create_app(index=index, worktree_root=root))

    page = client.get(f"/tasks/{TASK_ID}").text
    assert "Human decision" in page
    assert "Waiting for your decision" in page
    assert 'href="#human-decision"' in page
    assert "needs product sign-off" in page
    assert 'value="approved"' in page
    assert 'value="rejected"' in page
    assert "Approve" in page
    assert f'name="reviewEventId" value="{REVIEW_EVENT_ID}"' in page
    assert f'name="changesetHash" value="{receipt.changeset_hash}"' in page

    index.ingest(
        make_event(
            TASK_ID,
            AGENT_HUMAN,
            SUBJECTS["factory.human.decision"],
            {
                "decision": "approved",
                "reason": "risk accepted",
                "reviewEventId": REVIEW_EVENT_ID,
                "changesetHash": receipt.changeset_hash,
            },
            event_id="human-1",
        )
    )
    page = client.get(f"/tasks/{TASK_ID}").text
    assert "Recorded by a human" in page
    assert "risk accepted" in page
    assert "Approve" not in page


@pytest.mark.parametrize("field", ["reviewEventId", "changesetHash"])
@pytest.mark.parametrize("source", ["receipt", "form"])
def test_decision_rejects_mismatched_review_or_hash(tmp_path, monkeypatch, source, field):
    root, _, _, index, receipt = _sealed(tmp_path)
    captured = _capture_publish(monkeypatch)
    client = TestClient(create_app(index=index, worktree_root=root))
    data = {"token": client.app.state.control_token, "decision": "approved", "reason": "checked",
            "reviewEventId": REVIEW_EVENT_ID, "changesetHash": receipt.changeset_hash}
    if source == "receipt":
        path = root / "_meta" / TASK_ID / "receipt.json"
        path.write_text(json.dumps({**receipt.to_dict(), field: "stale"}))
        page = client.get(f"/tasks/{TASK_ID}").text
        assert 'class="decision-form"' not in page and "Decide now" not in page
    else:
        data[field] = "stale"
    response = client.post(f"/tasks/{TASK_ID}/decision", data=data)
    assert not captured
    assert "Cannot bind a decision" in response.text
