"""Replay the actual fake-agent pipeline into both monitor views."""

import hashlib

import pytest
from fastapi.testclient import TestClient

from monitor.app import create_app
from monitor.dashboard import task_status
from monitor.flow import build_flow
from monitor.index import EventIndex
from monitor.render import flow_view
from monitor.scaffolding import scaffold_target_repo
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
@pytest.mark.parametrize("scaffold", [False, True])
async def test_invalid_pytest_settings_stop_before_delivery(nats_url, tmp_path, capsys, strategy, scaffold):
    repo = scaffold_target_repo(tmp_path, "target-test") if scaffold else _copy_target(tmp_path)
    (repo / "utils.py").touch()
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


@pytest.mark.parametrize("strategy", ["research-only", "test-only", "implement"])
async def test_cleanup_keeps_deliveries_and_decisions(nats_url, tmp_path, monkeypatch, capsys, strategy):
    from monitor.deps import decision_receipt
    from tests.test_monitor_human import _capture_publish

    repo = _copy_target(tmp_path)
    monkeypatch.setenv("FAKE_REVIEW", "needs_human")
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", strategy)
    if strategy == "research-only":
        monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", "1")
        monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "investigate")
    for _ in range(2):
        result = await _run(nats_url, tmp_path, "keep", repo=repo, cleanup=True,
                            strategy="auto", researcher=str(FAKE_RESEARCHER))
        assert result.pending == (strategy == "implement"), result.reason
        assert not result.cleaned_up and result.worktree.is_dir(), result.reason
        assert (tmp_path / "wt/_meta/keep/state.json").is_file()
        _print_result(result, repo)
        assert "cleanup deferred" in capsys.readouterr().out
        if not result.pending:
            assert result.exit_code == 0 and result.output_artifacts
            for item in result.output_artifacts:
                path = result.worktree / item["path"]
                assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
    events = await _events(nats_url, "keep")
    assert sum(e["type"] == "factory.task.completed" for e in events) == 1
    if result.pending:
        root = tmp_path / "wt"
        receipt = decision_receipt(root, "keep", events)
        index = EventIndex()
        for event in events:
            index.ingest(event)
        published = _capture_publish(monkeypatch)
        with TestClient(create_app(index=index, worktree_root=root)) as client:
            response = client.post("/tasks/keep/decision", data={
                "token": client.app.state.control_token, "decision": "approved", "reason": "verified",
                "reviewEventId": receipt.review_event_id, "changesetHash": receipt.changeset_hash,
            })
            assert response.status_code == 204
            assert published[0]["payload"]["changesetHash"] == receipt.changeset_hash


@pytest.mark.parametrize("strategy", ["auto", "docs"])
async def test_docs_gate_rejects_code(nats_url, tmp_path, monkeypatch, strategy):
    repo = _copy_target(tmp_path)
    (repo / "tests/test_old.py").write_text("def test_old(): pass\n")
    ticket = tmp_path / "docs.md"
    ticket.write_text("Update README.md only.")
    monkeypatch.setenv("FAKE_DOCS_CODE", "1")
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", "docs" if strategy == "auto" else "implement")
    result = await _run(nats_url, tmp_path, "scope", repo=repo, cleanup=False, ticket=ticket,
                        verifier="agents.verifier", strategy=strategy, max_repairs=0)
    assert result.strategy_id == "docs" and result.gate == "rejected", result.reason
    assert "utils.py" in result.reason and not result.merge_allowed
    assert not (tmp_path / "wt/_meta/scope/receipt.json").exists()


async def test_docs_scope_persists_through_repair_and_resume(nats_url, tmp_path, monkeypatch):
    repo = _copy_target(tmp_path)
    (repo / 'tests/test_old.py').write_text('def test_old(): pass\n')
    ticket = tmp_path / 'docs.md'
    ticket.write_text('Update README.md only.')
    monkeypatch.setenv('FAKE_DOCS_EXTRA', '1')
    for _ in range(2):
        result = await _run(nats_url, tmp_path, 'repair-docs', repo=repo, cleanup=False,
                            ticket=ticket, verifier='agents.verifier', strategy='docs', max_repairs=1)
        assert result.exit_code == 0 and result.repairs == 1, result.reason
        assert (result.worktree / 'README.md').exists()
        assert not (result.worktree / 'docs/extra.md').exists()
    events = await _events(nats_url, 'repair-docs')
    rejected = [e for e in events if e['type'] == 'factory.gate.rejected']
    assert len(rejected) == 1 and 'docs/extra.md' in rejected[0]['payload']['reason']
    assert sum(e['type'] == 'factory.gate.passed' for e in events) == 1
    ticket.write_text('Update documentation.')
    result = await _run(nats_url, tmp_path, 'repair-docs', repo=repo, cleanup=False,
                        ticket=ticket, verifier='agents.verifier', strategy='docs', max_repairs=1)
    assert result.exit_code == 1 and 'differs from checkpoint' in result.reason


async def test_docs_unclear_restriction_stops_at_triage(nats_url, tmp_path):
    ticket = tmp_path / 'docs.md'
    ticket.write_text('Only update the release folder.')
    result = await _run(nats_url, tmp_path, 'unclear', repo=_copy_target(tmp_path),
                        ticket=ticket, strategy='docs')
    assert result.triage_outcome == 'needs_human' and result.worktree.exists()
    assert result.triage_reason_code == 'ambiguous_ticket'
