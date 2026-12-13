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
