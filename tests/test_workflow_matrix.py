"""Catalog v3 transitions, durable checkpoints and CLI verdicts without a bus."""

import json
from unittest.mock import AsyncMock

import pytest

from orchestrator import stages_review, stages_triage
from orchestrator.main import _print_result, main
from orchestrator.pipeline import Pipeline, PipelinePaths, PipelineState
from tests.fakes.fake_triage import build_classification


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    (tmp_path / "test_module.py").write_text("def test_old(): pass")
    ticket = tmp_path / "ticket.md"
    ticket.write_text("# Ticket")
    p = Pipeline(ticket=ticket, repo=tmp_path, worktree_root=tmp_path, task_id="matrix")
    p.worktree = tmp_path
    p.paths = PipelinePaths.for_task(tmp_path, p.task_id)
    p.paths.sidecar.mkdir(parents=True)
    p.js = []
    calls = []

    async def publish(js, event):
        js.append(event)

    async def triage(*args):
        calls.append("triage")
        p.paths.triage.write_text(json.dumps(build_classification()))
        p.js.append({"type": "factory.triage.assessed"})
        return 0, "", False

    monkeypatch.setattr("orchestrator.pipeline.snapshot_changes", lambda _: ())
    monkeypatch.setattr(stages_triage, "_run_process", triage)
    monkeypatch.setattr(stages_triage, "replay_task_events", AsyncMock(return_value=p.js))
    monkeypatch.setattr(stages_triage, "publish_event", publish)
    monkeypatch.setattr("orchestrator.pipeline_setup.publish_event", publish)
    for name in ("research", "plan", "test", "build_gate", "review", "seal_apply"):
        async def record(stage=name):
            calls.append(stage)
            return True

        monkeypatch.setattr(p, "_" + name, record)
    return p, calls


@pytest.mark.parametrize("strategy,tail", [
    ("implement", ["test", "build_gate", "review", "seal_apply"]),
    ("docs", ["build_gate", "review", "seal_apply"]),
    ("refactor", ["build_gate", "review", "seal_apply"]),
    ("research-only", []),
    ("test-only", ["test"]),
])
@pytest.mark.parametrize("mode,need", [("auto", True), ("auto", False), ("on", False), ("off", True)])
async def test_catalog_walk(workflow, monkeypatch, strategy, tail, mode, need):
    p, calls = workflow
    p.research_mode = mode
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", strategy)
    monkeypatch.setenv("FAKE_TRIAGE_NEEDS_RESEARCH", str(need or strategy == "research-only"))
    monkeypatch.setenv("FAKE_TRIAGE_RESEARCH_REASON", "open question")
    await p._run_stages()
    research = strategy == "research-only" or mode == "on" or (mode == "auto" and need)
    assert calls == ["triage", *(["research"] if research else []), "plan", *tail]
    state = PipelineState.load(p.paths.state)
    assert state.stage == "done" and state.strategy_id == strategy
    assert state.effective_timeout == 300 and state.effective_max_repairs == 1
    assert p.js[-1]["payload"]["source"] == state.strategy_source == "triage-agent"


@pytest.mark.parametrize("milestone", ["triage", "research"])
async def test_resume_research_once(workflow, monkeypatch, milestone):
    p, calls = workflow
    p.strategy_hint = "test-only"
    p.research_mode = "on"
    assert await p._triage_stage()
    p._advance(milestone)
    p.state = PipelineState.load(p.paths.state)
    p.research_mode = "auto"
    await p._run_stages()
    assert calls == ["triage", *(["research"] if milestone == "triage" else []), "plan", "test"]
    assert p.state.strategy_source == "operator"
    assert p.state.strategy_id == "test-only"


@pytest.mark.parametrize("intent", ["reject", "invalid"])
async def test_forced_research_stops_on_bad_triage(workflow, monkeypatch, intent):
    p, calls = workflow
    p.research_mode = "on"
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", intent)
    monkeypatch.setenv("FAKE_TRIAGE_REASON_CODE", "scope_too_large")
    await p._run_stages()
    assert calls == ["triage"]
    result = p._result()
    assert result.exit_code == 1 and result.reason
    if intent == "reject":
        assert PipelineState.load(p.paths.state).triage_outcome == "needs_human"


@pytest.mark.parametrize("case,exit_code,allowed,offers_apply", [
    ("output", 0, "no", False),
    ("tester failure", 1, "no", False),
    ("aborted", 1, "no", False),
    ("unsealed", 1, "no", False),
    ("missing review", 1, "no", False),
    ("needs_human", 1, "pending", False),
    ("sealed", 0, "yes", True),
    ("cleanup", 0, "yes", False),
    ("apply conflict", 1, "yes", False),
    ("applied", 0, "yes", False),
    ("invalid apply", 2, None, False),
])
def test_cli_matrix(workflow, capsys, monkeypatch, case, exit_code, allowed, offers_apply):
    p, _ = workflow
    if case == "invalid apply":
        monkeypatch.setattr("orchestrator.main._install_termination_handler", lambda: None)
        monkeypatch.setattr("sys.argv", ["factory", "--ticket", str(p.ticket), "--repo", str(p.repo),
                                        "--strategy", "test-only", "--apply"])
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == exit_code
        assert "--apply is not valid" in capsys.readouterr().err
        return
    p.state.stage = "review" if case == "unsealed" else "done"
    p.state.triage_outcome = "run"
    if case in ("output", "tester failure"):
        p.state.strategy_id = "test-only"
        p.state.output_artifacts = tuple(
            {"role": role, "path": role, "sha256": "a" * 64} for role in ("tester", "tester-lock")
        )
        if case == "tester failure":
            p.state.reason = case
    else:
        p.state.gate = "passed"
        p.state.reason = "gate passed" if case != "unsealed" else "incomplete evidence"
        p.state.review = {"needs_human": case, "missing review": "unavailable"}.get(case, "passed")
        p.state.apply_error = case if case == "apply conflict" else None
        p.state.applied = ("module.py",) if case == "applied" else ()
        p.cleanup = case == "cleanup"
    result = p._result(error=case if case == "aborted" else "")
    if case == "cleanup":
        assert not result.cleaned_up  # Request alone is not evidence of deletion.
        result.worktree = p.repo / "disposable"
        result.worktree.mkdir()
        monkeypatch.setattr("orchestrator.pipeline.remove_worktree", lambda repo, path, task: path.rmdir())
        p._cleanup_completed(result)
        assert result.cleaned_up and not p.paths.sidecar.exists()
    _print_result(result, p.repo)
    output = capsys.readouterr().out
    assert result.exit_code == exit_code
    assert f"Merge allowed: {allowed}" in output
    assert ("orchestrator.apply" in output) == offers_apply
    if case in ("tester failure", "aborted", "apply conflict", "applied"):
        assert case in output


def test_next_stage_is_a_pure_catalog_lookup():
    from orchestrator.strategies import CATALOG, STAGES, next_stage

    for strategy in CATALOG.values():
        for research in (False, True):
            path = list(strategy.stages)
            if research and strategy.allow_researcher and "research" not in path:
                path.insert(path.index("triage") + 1, "research")
            for checkpoint in STAGES:
                expected = next((stage for stage in path if STAGES.index(stage) > STAGES.index(checkpoint)), None)
                assert next_stage(strategy, checkpoint, research) == expected


@pytest.mark.parametrize("role,field,bad", [
    ("tester", "path", " "), ("tester-lock", "sha256", "bad"), ("tester", "action", "delete"),
])
def test_output_requires_meaningful_published_artifacts(workflow, role, field, bad):
    p, _ = workflow
    p.state.stage = "done"
    p.state.strategy_id = "test-only"
    files = {r: {"role": r, "path": r, "sha256": "a" * 64} for r in ("tester", "tester-lock")}
    files[role][field] = bad
    p.state.output_artifacts = tuple(files.values())
    assert p._result().exit_code == 1


async def test_reject_preflight_ends_without_turns_or_leaked_cleanup_paths(tmp_path, monkeypatch, capsys):
    from orchestrator import pipeline_setup

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "factory.toml").write_text("[[[")
    p = Pipeline(repo=repo, ticket=tmp_path / "ticket", worktree_root=tmp_path / "wt",
                 research_mode="on", cleanup=True)
    js = []
    monkeypatch.setattr("orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), js)))
    monkeypatch.setattr(pipeline_setup, "replay_task_events", AsyncMock(return_value=js))
    for module in (stages_triage, pipeline_setup, stages_review):
        monkeypatch.setattr(module, "publish_event", AsyncMock(side_effect=lambda bus, event: bus.append(event)))
    result = await p.execute()
    assert result.exit_code == 1 and not result.worktree.exists()
    assert [e["type"] for e in js] == ["factory.task.created", "factory.triage.rejected",
                                       "factory.task.completed"]
    _print_result(result, repo)
    assert str(result.worktree) not in capsys.readouterr().out


@pytest.mark.parametrize("intent,confidence,expected", [
    ("implement", "low", "Clarify the ticket and restart with a new task ID"),
    ("invalid", "high", "triage classification invalid"),
])
async def test_triage_stops_without_a_monitor_decision(workflow, monkeypatch, capsys, intent, confidence, expected):
    from monitor.dashboard import task_status
    from monitor.status import summarize

    p, calls = workflow
    monkeypatch.setenv("FAKE_TRIAGE_CONFIDENCE", confidence)
    monkeypatch.setenv("FAKE_TRIAGE_WORK_INTENT", intent)
    await p._run_stages()
    result = p._result()
    assert calls == ["triage"]
    _print_result(result, p.repo)
    output = capsys.readouterr().out
    assert result.exit_code == 1 and not result.pending
    assert "Merge allowed: no" in output and expected in output
    assert "decision in the monitor" not in output
    event = p._completion_event()
    assert not event["payload"]["awaitingHuman"]
    summary = summarize(p.task_id, [*p.js, event])
    assert task_status(summary) == "failed"
    assert not summary.awaiting_human and not summary.outcome.pending


@pytest.mark.parametrize("cause", ["apply", "triage", "journal", "failed removal"])
def test_cleanup_preserves_recovery_and_reports_failed_removal(workflow, cause, monkeypatch):
    p, _ = workflow
    p.state.stage = "done"
    p.state.delivered = True
    if cause == "apply":
        p.state.apply_error = "conflict"
    elif cause == "triage":
        p.state.triage_outcome = "needs_human"
    elif cause == "journal":
        (p.repo / ".factory-apply-staging" / p.task_id).mkdir(parents=True)
    remove = []
    monkeypatch.setattr("orchestrator.pipeline.remove_worktree", lambda *_: remove.append(True))
    result = p._result()
    p._cleanup_completed(result)
    assert not result.cleaned_up and p.paths.sidecar.exists()
    assert bool(remove) == (cause == "failed removal")
    assert ("incomplete" if remove else "deferred") in result.cleanup_note
