"""Fresh and retryable checkpoints over a local transport."""

import json
from unittest.mock import AsyncMock

import pytest

from orchestrator.pipeline import Pipeline, StateError
from tests.test_pipeline_resume import (
    SAMPLE_TICKET,
    StopRun,
    _classification_dict,
    _copy_target,
    _fakes,
    _pipeline,
)


@pytest.fixture
def local_bus(monkeypatch):
    events = []
    monkeypatch.setattr("orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), events)))
    for module in ("pipeline_setup", "stages_review", "stages_triage"):
        monkeypatch.setattr(f"orchestrator.{module}.publish_event",
                            AsyncMock(side_effect=lambda bus, event: bus.append(event)))
        monkeypatch.setattr(f"orchestrator.{module}.replay_task_events", AsyncMock(return_value=events))
    return events


async def test_model_route_stays_bound_in_agent_worktree(tmp_path, local_bus, monkeypatch):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "models")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FACTORY_ROOT", raising=False)
    monkeypatch.setenv("FACTORY_MODELS", "routing.toml")
    config = tmp_path / "routing.toml"
    config.write_text('[roles.builder]\nmodel="original"\n')
    monkeypatch.setattr(p, "_triage_stage", AsyncMock(side_effect=StopRun))
    with pytest.raises(StopRun):
        await p.execute()
    assert p.env["FACTORY_MODELS"] == str(config)
    p._effort_flag("builder")
    config.write_text('[roles.builder]\nmodel="replacement"\n')
    with pytest.raises(StateError, match="models"):
        p._effort_flag("builder")


async def test_retryable_exception_is_a_distinct_completed_attempt(tmp_path, local_bus, monkeypatch):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "two-attempts")
    failure = AsyncMock(side_effect=RuntimeError("agent unavailable"))
    monkeypatch.setattr(p, "_triage_stage", failure)
    for expected in (1, 2):
        result = await p.execute()
        assert result.exit_code == 1 and "agent unavailable" in result.reason
        assert p.state.stage == "created" and p.state.delivered
        assert failure.await_count == expected
        assert local_bus[-1]["payload"]["retryable"]
    assert len({e["eventId"] for e in local_bus if e["type"] == "factory.task.completed"}) == 2


async def test_missing_repository_still_delivers_preflight(tmp_path, local_bus):
    p = _pipeline(tmp_path / "missing", tmp_path / "wt", "absent")
    for _ in range(2):
        result = await p.execute()
        assert result.exit_code == 1 and result.triage_reason_code == "repo_missing"
        assert not p.repo.exists()
    assert [e["type"] for e in local_bus] == [
        "factory.task.created", "factory.triage.rejected", "factory.task.completed"
    ]


@pytest.mark.parametrize("field", ["contract", "ticket.md", "models", "baseline.json"])
async def test_created_checkpoint_rejects_input_drift(tmp_path, local_bus, monkeypatch, field):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "created")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-in-checkpoint")
    stop = AsyncMock(side_effect=StopRun)
    monkeypatch.setattr(p, "_triage_stage", stop)
    with pytest.raises(StopRun):
        await p.execute()
    before = p.paths.state.read_text()
    assert "not-in-checkpoint" not in before and p.nats_url not in before
    if field == "contract":
        (p.repo / "factory.toml").write_text('[gate]\ncommand = ["true"]\n[tester]\nwrite_roots = ["."]\n')
    elif field == "models":
        monkeypatch.setenv("FACTORY_MODEL_BUILDER", "replacement")
    else:
        (p.paths.sidecar / field).unlink()
    result = await p.execute()
    assert result.exit_code == 1 and field in result.reason
    assert p.paths.state.read_text() == before and len(local_bus) == 1
    stop.assert_awaited_once()


async def test_pending_delivery_checks_outputs_before_republish(tmp_path, local_bus, monkeypatch):
    p = Pipeline(ticket=SAMPLE_TICKET, repo=_copy_target(tmp_path), worktree_root=tmp_path / "wt",
                 task_id="pending-output", strategy="research-only", **_fakes())
    monkeypatch.setattr(p, "_publish_completed", AsyncMock(side_effect=StopRun))

    async def research():
        p.paths.research.write_text("report")
        return True

    async def plan():
        p.paths.plan.write_text("accepted plan")
        p._collect_output_artifacts()
        return True

    async def triage():
        p.paths.triage.write_text(json.dumps(_classification_dict()))
        p.paths.architecture.write_text("architecture")
        p.state.classification = _classification_dict()
        p.state.research_required = True
        return True

    monkeypatch.setattr(p, "_triage_stage", triage)
    monkeypatch.setattr(p, "_research", research)
    monkeypatch.setattr(p, "_plan", plan)
    with pytest.raises(StopRun):
        await p.execute()
    before = p.paths.state.read_bytes()
    p.paths.plan.unlink()
    p.cleanup = True
    again = await p.execute()
    assert again.exit_code == 1 and "plan.md" in again.reason
    assert not again.output_artifacts and not again.cleaned_up
    assert p.paths.state.read_bytes() == before and not p.state.delivered
    p._publish_completed.assert_awaited_once()


async def test_failed_attempt_cannot_lend_its_assessment_to_the_next(tmp_path, local_bus, monkeypatch):
    from orchestrator import stages_triage

    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "failed-assessment")

    async def report(*_args):
        p.paths.triage.write_text(json.dumps(_classification_dict()))
        if len(local_bus) == 1:
            local_bus.append({"type": "factory.triage.assessed"})
            return 1, "", False
        return 0, "", False

    monkeypatch.setattr(stages_triage, "_run_process", report)
    monkeypatch.setattr(p, "_plan", AsyncMock(side_effect=AssertionError("unexpected planner")))
    assert (await p.execute()).exit_code == 1
    result = await p.execute()
    assert "unresolved recovery reservation" in result.reason
    p._plan.assert_not_awaited()
