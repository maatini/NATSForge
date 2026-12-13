"""Replay the actual fake-agent pipeline into both monitor views."""

import pytest
from fastapi.testclient import TestClient

from monitor.app import create_app
from monitor.dashboard import task_status
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view
from orchestrator.main import _print_result
from orchestrator.target_contract import run_command
from tests.test_triage import FAKE_RESEARCHER, _copy_target, _events, _run


@pytest.mark.parametrize("intent,mode,failed", [
    ("test-only", "on", False),
    ("research-only", "off", False),
    ("implement", "auto", False),
    ("test-only", "auto", True),
])
async def test_pipeline_evidence_in_monitor(nats_url, tmp_path, monkeypatch, capsys, intent, mode, failed):
    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", intent)
    if intent == "research-only":
        monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
        monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "investigate first")
    if failed:
        # Simulate the test binary disappearing after preflight and tester success.
        def missing(worktree, command, timeout):
            return run_command(worktree, [str(tmp_path / "missing")], timeout, sandbox_mode="process")

        monkeypatch.setattr("orchestrator.stages_plan.run_command", missing)
    result = await _run(nats_url, tmp_path, "projected", repo=repo, cleanup=False,
                        strategy="auto", research_mode=mode, researcher=str(FAKE_RESEARCHER))
    events = await _events(nats_url, result.task_id)
    assert result.strategy_id == intent
    assert result.exit_code == int(failed)
    assert events[-1]["type"] == "factory.task.completed"
    assert events[-1]["payload"]["classification"] == result.classification
    assert any(e["type"] == "factory.triage.decided" and e["payload"]["outcome"] == "run"
               for e in events)
    _print_result(result, repo)
    output = capsys.readouterr().out
    index = EventIndex()
    for event in events:
        index.ingest(event)
    summary = index.summary(result.task_id)
    view = flow_view(build_flow(events))
    assert task_status(summary) == ("failed" if failed else "done")
    assert view["outcome"]["tone"] == ("fail" if failed else "ok")
    assert summary.merge_allowed == view["outcome"]["merge_allowed"] == (intent == "implement")
    assert ("orchestrator.apply" in output) == summary.merge_allowed
    with TestClient(create_app(index=index, worktree_root=tmp_path / "wt")) as client:
        listing = client.get("/")
        detail = client.get("/tasks/projected")
        assert listing.status_code == detail.status_code == 200
        assert 'href="/tasks/projected"' in listing.text
        if failed:
            assert not result.output_artifacts
            assert "missing" in result.reason and "missing" in output
            assert "result-failed" in listing.text and "diagnosis panel" in detail.text
        else:
            label = "Checks passed" if summary.merge_allowed else "Output ready"
            assert label in listing.text and label in detail.text


@pytest.mark.parametrize("strategy", ["test-only", "implement"])
async def test_invalid_pytest_settings_stop_before_delivery(nats_url, tmp_path, capsys, strategy):
    repo = _copy_target(tmp_path)
    (repo / "pytest.ini").write_text("[pytest]\naddopts = --unknown-project-setting\n")
    result = await _run(nats_url, tmp_path, "bad-addopts", repo=repo, cleanup=False, strategy=strategy)
    assert result.exit_code == 1
    assert "pytest exit 4" in result.reason
    assert not result.output_artifacts
    assert not (tmp_path / "wt/_meta/bad-addopts/tester.lock.json").exists()
    _print_result(result, repo)
    output = capsys.readouterr().out
    assert result.reason in output and "Merge allowed: no" in output

    events = await _events(nats_url, result.task_id)
    index = EventIndex()
    for event in events:
        index.ingest(event)
        assert event["type"] != "factory.changeset"
        assert event["payload"].get("role") != "builder"
    assert events[-1]["type"] == "factory.task.completed"
    assert events[-1]["payload"]["reason"] == result.reason
    assert not events[-1]["payload"].get("outputArtifacts")
    summary = index.summary(result.task_id)
    assert task_status(summary) == "failed"
    assert not summary.merge_allowed
    with TestClient(create_app(index=index, worktree_root=tmp_path / "wt")) as client:
        detail = client.get("/tasks/bad-addopts")
        assert "pytest exit 4" in detail.text and "Output ready" not in detail.text


def test_repeated_completion_ids_do_not_replace_later_attempts():
    from events.schema import make_event

    failed = make_event("retry", "orchestrator", "factory.task.completed", {
        "strategyId": "research-only", "reason": "planner crashed", "retryable": True,
    })
    ready = make_event("retry", "orchestrator", "factory.task.completed", {
        "strategyId": "research-only", "outputArtifacts": [
            {"role": role, "path": role, "sha256": "a" * 64} for role in ("plan", "research")
        ],
    })
    index = EventIndex()
    events = [failed, ready, dict(failed)]
    for event in events:
        index.ingest(event)
    assert index.summary("retry").event_count == 2
    assert index.summary("retry").output_terminal
    assert build_flow(events).summary.output_terminal
    index.ingest({**ready, "payload": {"reason": "conflict"}})
    assert not index.summary("retry").outcome.success


def test_apply_failure_keeps_approval_but_fails_projection():
    from events.schema import make_event

    def event(kind, **payload):
        return make_event("conflict", "orchestrator", "factory." + kind, payload)

    gate = event("gate.passed", changesetHash="digest")
    review = event("review.passed", changesetHash="digest")
    seal = event("run.sealed", changesetHash="digest", reviewChangesetHash="digest",
                 reviewVerdict="passed", gateEventId=gate["eventId"], reviewEventId=review["eventId"])
    ended = event("task.completed", gate="passed", review="passed", applyError="target conflict")
    flow = build_flow([event("task.created"), gate, review, seal, ended])
    assert flow.summary.merge_allowed and not flow.summary.outcome.success
    assert task_status(flow.summary) == "failed"
    assert flow_view(flow)["outcome"]["tone"] == "fail"
    assert "target conflict" in flow.summary.reason
