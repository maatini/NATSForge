"""Exercise stage decisions with real checkpoints but no SDK, bus or subprocesses."""

import json
from unittest.mock import AsyncMock

import pytest

from orchestrator import (
    pipeline_setup,
    stages_build,
    stages_plan,
    stages_review,
    stages_triage,
)
from orchestrator.apply import load_receipt
from orchestrator.changeset import changeset_hash
from orchestrator.pipeline import Pipeline, PipelinePaths
from orchestrator.pipeline_state import PipelineState, StateError
from tests.fakes.fake_triage import build_classification


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    ticket = tmp_path / "ticket.md"
    ticket.write_text("Update module")
    (repo / "module.py").touch()
    p = Pipeline(ticket=ticket, repo=repo, worktree_root=tmp_path, task_id="stage-test")
    p.worktree = repo
    p.paths = PipelinePaths.for_task(tmp_path, p.task_id)
    p.paths.sidecar.mkdir(parents=True)
    p.paths.baseline.write_text("{}")
    p._prepare_env()
    events = []
    p.js = events

    async def publish(js, event):
        js.append(event)

    for module in (
        pipeline_setup,
        stages_build,
        stages_plan,
        stages_review,
        stages_triage,
    ):
        if hasattr(module, "publish_event"):
            monkeypatch.setattr(module, "publish_event", publish)
        monkeypatch.setattr(
            module, "replay_task_events", AsyncMock(return_value=events)
        )
        if hasattr(module, "_run_process"):
            monkeypatch.setattr(
                module, "_run_process", AsyncMock(return_value=(0, "", False))
            )
        if hasattr(module, "snapshot_changes"):
            monkeypatch.setattr(module, "snapshot_changes", lambda _: ())
    return p


@pytest.mark.parametrize("budget", [0, 1, 3])
async def test_repair_budget_and_reason(pipeline, budget):
    p = pipeline
    p.state.effective_max_repairs = budget
    p.js.append({"type": "factory.gate.rejected", "payload": {"reason": "red"}})
    assert not await p._build_gate()
    assert p.state.builder_attempts == budget + 1
    assert p.state.repairs == budget
    assert sum(e["type"] == "factory.repair.started" for e in p.js) == budget
    builders = [
        c.args[0]
        for c in stages_build._run_process.await_args_list
        if c.args[-1] == "builder"
    ]
    assert "--repair-reason" not in builders[0]
    assert all(cmd[cmd.index("--repair-reason") + 1] == "red" for cmd in builders[1:])


@pytest.mark.parametrize("exit_code,timeout", [(1, False), (0, True)])
async def test_builder_failure_overrides_gate_pass(pipeline, exit_code, timeout):
    p = pipeline
    p.state.effective_max_repairs = 0
    p.js.append({"type": "factory.gate.passed"})
    stages_build._run_process.side_effect = [(exit_code, "", timeout), (0, "", False)]
    assert not await p._build_gate()
    assert p.js[-1]["type"] == "factory.gate.rejected"
    assert p.state.reason == "builder failed"


@pytest.mark.parametrize("cached", [True, False])
async def test_empty_pytest_baseline_never_resumes_as_green(
    pipeline, monkeypatch, cached
):
    p = pipeline
    p.state.strategy_id = "refactor"
    p.state.baseline_exit_code = 5 if cached else None
    monkeypatch.setattr(stages_build, "run_command", lambda *a, **k: (5, "no tests"))
    assert not await p._build_gate()
    stages_build._run_process.assert_not_awaited()
    assert "baseline suite" in p.state.reason


@pytest.mark.parametrize("review", ["passed", "needs_human", "wrong_hash", "missing"])
async def test_review_and_seal_binding(pipeline, review):
    p = pipeline
    p.state.gate = "passed"
    p.js.append({"type":"factory.task.created"})
    digest = changeset_hash(())
    p.js.append(
        {
            "type": "factory.gate.passed",
            "eventId": "g",
            "payload": {"changesetHash": digest},
        }
    )
    if review != "missing":
        verdict = "passed" if review == "wrong_hash" else review
        p.js.append(
            {
                "type": "factory.review." + verdict,
                "eventId": "r",
                "payload": {
                    "changesetHash": "other" if review == "wrong_hash" else digest
                },
            }
        )
    assert await p._review()
    assert await p._seal_apply()
    await p._publish_completed()
    assert p.js[-1]["payload"]["awaitingHuman"] == (review == "needs_human")
    if review in ("passed", "needs_human"):
        receipt = load_receipt(p.paths.receipt)
        assert receipt.review_verdict == review
        assert receipt.changeset_hash == receipt.review_changeset_hash == digest
        assert receipt.review_event_id == "r"
        assert not p.state.applied
    else:
        assert p.state.review == "unavailable"
        assert not p.paths.receipt.exists()


@pytest.mark.parametrize("classification", [None, {}, "invalid", "valid"])
async def test_triage_requires_consistent_evidence(pipeline, classification):
    p = pipeline
    if classification is not None:
        p.js.append({"type": "factory.triage.assessed"})
        record = build_classification() if classification == "valid" else classification
        p.paths.triage.write_text("{" if record == "invalid" else json.dumps(record))
    assert await p._triage_stage() == (classification == "valid")
    if classification == "valid":
        assert p.paths.architecture.exists()
        assert p._classification_dict()["artifactType"] == "existing-change"
        assert p.state.effective_max_repairs is not None
        assert p.js[-1]["type"] == "factory.triage.decided"
    else:
        assert p.state.gate == "rejected"
        assert p.state.classification is None


async def test_research_and_plan_output(pipeline):
    p = pipeline
    p.state.strategy_id = "research-only"
    p.paths.research.write_text("report")
    p.js.append({"type": "factory.research.published"})
    assert await p._research()
    p.js.append({"type": "factory.plan.published"})
    p.paths.plan.write_text(
        "## Task type\ntask_class: existing-change\narchitecture: existing-tree\n"
        + "".join(
            f"## {name}\ntext\n"
            for name in ("Architecture", "Layers", "Simplicity", "Steps")
        )
    )
    assert await p._plan()
    assert [a["role"] for a in p.state.output_artifacts] == ["research", "plan"]


@pytest.mark.parametrize("role", ["planner", "tester", "researcher"])
async def test_stage_timeout_rejects_and_checkpoints(pipeline, role):
    p = pipeline
    stages_plan._run_process.return_value = (1, "", True)
    stage = {"planner": p._plan, "tester": p._test, "researcher": p._research}[role]
    assert not await stage()
    assert PipelineState.load(p.paths.state).gate == "rejected"
    assert p.state.reason == "timeout"


async def test_resume_from_seal_does_not_repeat_agents(pipeline, monkeypatch):
    p = pipeline
    p.state.stage = "sealed"
    monkeypatch.setattr("orchestrator.pipeline.snapshot_changes", lambda _: ())
    await p._run_stages()
    assert PipelineState.load(p.paths.state).stage == "done"
    for module in (stages_build, stages_review, stages_plan, stages_triage):
        module._run_process.assert_not_awaited()


async def test_resume_without_classification_stops_before_builder(pipeline):
    p = pipeline
    p.state.stage = "plan"
    with pytest.raises(StateError, match="classification"):
        await p._run_stages()
    stages_build._run_process.assert_not_awaited()


@pytest.mark.parametrize(
    "milestone",
    ["created", "triage", "plan", "test", "build_gate", "review", "sealed", "done"],
)
async def test_resume_runs_only_unfinished_stages(pipeline, monkeypatch, milestone):
    p = pipeline
    p.state.stage = milestone
    p.state.classification = build_classification()
    p.state.gate = p.state.review = "passed"
    p.state.save(p.paths.state)
    stages = {
        "triage": "_triage_stage",
        "plan": "_plan",
        "test": "_test",
        "build_gate": "_build_gate",
        "review": "_review",
        "sealed": "_seal_apply",
    }
    calls = []
    for key, method in stages.items():

        async def record(stage=key):
            calls.append(stage)
            return True

        monkeypatch.setattr(p, method, record)
    monkeypatch.setattr("orchestrator.pipeline.snapshot_changes", lambda _: ())
    monkeypatch.setattr(
        "orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), p.js))
    )
    monkeypatch.setattr(p, "_open_worktree", AsyncMock(return_value=p.repo))
    apply = AsyncMock()
    monkeypatch.setattr(p, "_apply_sealed", apply)
    result = await p.execute()
    assert result.exit_code == 0
    order = ["created", *stages, "done"]
    assert calls == order[order.index(milestone) + 1 : -1]
    assert apply.await_count == int(milestone == "sealed")
    assert PipelineState.load(p.paths.state).stage == "done"
    assert len(p.js) == int(milestone != "done")
