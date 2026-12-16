"""Exercise stage decisions with real checkpoints but no SDK, bus or subprocesses."""

import hashlib
import json
import os
import sys
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from events.schema import make_event
from orchestrator import (
    pipeline_setup,
    stages_build,
    stages_plan,
    stages_review,
    stages_triage,
)
from orchestrator.apply import load_receipt
from orchestrator.changeset import FileEntry, changeset_hash
from orchestrator.pipeline import Pipeline, PipelinePaths
from orchestrator.pipeline_state import PipelineState, StateError
from orchestrator.sandbox import CommandResult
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
    p.paths.lock.write_text("{}")
    p.state.effective_max_repairs = budget
    async def run(*args):
        if args[-1] == "verifier":
            p.js.append(make_event(p.task_id, "verifier", "factory.gate.rejected", dict(
                changesetHash=changeset_hash(()), failureCode="tests", reason="red",
                exitCode=1, testCommand=list(p.contract.command))))
            return 1, "", False
        return 0, "", False

    stages_build._run_process.side_effect = run
    assert not await p._build_gate()
    assert p.state.builder_attempts == min(budget + 1, 2)
    assert p.state.repairs == min(budget, 1)
    assert sum(e["type"] == "factory.repair.started" for e in p.js) == min(budget, 1)
    builders = [
        c.args[0]
        for c in stages_build._run_process.await_args_list
        if c.args[-1] == "builder"
    ]
    assert "--repair-reason" not in builders[0]
    assert all(cmd[cmd.index("--repair-reason") + 1].startswith("pytest failed") for cmd in builders[1:])


@pytest.mark.parametrize("exit_code,timeout", [(1, False), (0, True)])
async def test_builder_failure_overrides_gate_pass(pipeline, exit_code, timeout):
    p = pipeline
    p.paths.lock.write_text("{}")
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
    monkeypatch.setattr(stages_build, "run_command", lambda *a, **k: CommandResult(5, "no tests"))
    assert not await p._build_gate()
    stages_build._run_process.assert_not_awaited()
    assert "baseline suite" in p.state.reason


@pytest.mark.parametrize("strategy", ["test-only", "implement"])
@pytest.mark.parametrize(
    ("command", "diagnostic"),
    [
        ((sys.executable, "-c", "import time; time.sleep(30)"), "timeout"),
        (("natsforge-no-such-test-command",), "command not found"),
        pytest.param(
            (sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"),
            "signal",
            marks=pytest.mark.skipif(os.name == "nt", reason="POSIX signal exit status"),
        ),
        ((sys.executable, "-c", "raise SystemExit(1)"), None),
        pytest.param(None, "pytest exit 4", id="invalid-addopts"),
        pytest.param(None, None, id="failed-test"),
        pytest.param(None, "pytest exit 2", id="unrelated-collection-error"),
        pytest.param(None, "pytest exit 5", id="empty-suite"),
        pytest.param(None, "pytest exit 0", id="green-suite"),
    ],
)
async def test_tester_command_must_confirm_red(
    pipeline, monkeypatch, strategy, command, diagnostic
):
    p = pipeline
    p.state.stage = "plan"
    p.state.strategy_id = strategy
    p.state.classification = build_classification()
    p.state.effective_max_repairs = 0
    if command is not None:
        p.contract = replace(p.contract, command=command, builtin_pytest=False)
    if diagnostic == "pytest exit 4":
        (p.repo / "pytest.ini").write_text("[pytest]\naddopts = --unknown-project-setting\n")
    monkeypatch.setenv("FACTORY_SANDBOX", "process")
    if diagnostic == "timeout":
        monkeypatch.setattr(p, "_stage_timeout", lambda: 0)
    monkeypatch.setattr(
        "orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), p.js))
    )
    monkeypatch.setattr(p, "_open_worktree", AsyncMock(return_value=p.repo))
    entries = []

    async def write_test(*_args):
        test = p.repo / "tests" / "test_new.py"
        test.parent.mkdir()
        source = {
            "pytest exit 2": "import missing_dependency\n",
            "pytest exit 5": "# no test\n",
            "pytest exit 0": "def test_new(): assert True\n",
        }.get(diagnostic, "def test_new():\n    assert False\n")
        test.write_text(source)
        digest = hashlib.sha256(test.read_bytes()).hexdigest()
        entries.append(FileEntry("tests/test_new.py", digest, "write"))
        return 0, "", False

    stages_plan._run_process.side_effect = write_test
    for module in (stages_plan, pipeline_setup, stages_review):
        monkeypatch.setattr(module, "snapshot_changes", lambda _: tuple(entries))
    monkeypatch.setattr("orchestrator.pipeline.snapshot_changes", lambda _: tuple(entries))
    # Reach a real tester stage, with the agent and its command independently controlled.
    result = await p.execute()
    assert stages_plan._run_process.await_args.args[-1] == "tester"
    stage_roles = [call.args[-1] for call in stages_build._run_process.await_args_list]
    if diagnostic is not None:
        assert result.exit_code == 1
        assert diagnostic in result.reason
        assert not result.output_artifacts
        assert not p.paths.lock.exists()
        assert stage_roles == []
        assert not any(e["type"] == "factory.changeset" for e in p.js)
        assert PipelineState.load(p.paths.state).reason == result.reason
    elif strategy == "test-only":
        assert result.exit_code == 0
        assert stage_roles == []
        assert {"tester", "tester-lock"} <= {item["role"] for item in result.output_artifacts}
    else:
        assert stage_roles == ["builder", "verifier"]
        assert p.paths.lock.exists()


@pytest.mark.parametrize(
    ("plan_mentions_module", "builder_started"),
    [
        ("1. Create `pomodoro/timer.py` first.\n", True),
        ("1. Implement the app without naming a source path.\n", False),
    ],
)
async def test_greenfield_red_requires_planned_module(
    pipeline, monkeypatch, plan_mentions_module, builder_started
):
    p = pipeline
    p.state.stage = "plan"
    p.state.strategy_id = "implement"
    p.state.classification = build_classification()
    p.state.effective_max_repairs = 0
    p.paths.plan.write_text(plan_mentions_module)
    monkeypatch.setenv("FACTORY_SANDBOX", "process")
    monkeypatch.setattr(
        "orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), p.js))
    )
    monkeypatch.setattr(p, "_open_worktree", AsyncMock(return_value=p.repo))
    entries = []

    async def write_test(*_args):
        test = p.repo / "tests" / "test_timer.py"
        test.parent.mkdir(parents=True, exist_ok=True)
        test.write_text(
            "from pomodoro.timer import PomodoroTimer\n"
            "def test_timer(): assert PomodoroTimer()\n"
        )
        digest = hashlib.sha256(test.read_bytes()).hexdigest()
        entries.append(FileEntry("tests/test_timer.py", digest, "write"))
        return 0, "", False

    stages_plan._run_process.side_effect = write_test
    for module in (stages_plan, pipeline_setup, stages_review):
        monkeypatch.setattr(module, "snapshot_changes", lambda _: tuple(entries))
    monkeypatch.setattr("orchestrator.pipeline.snapshot_changes", lambda _: tuple(entries))
    result = await p.execute()
    assert stages_plan._run_process.await_args.args[-1] == "tester"
    stage_roles = [call.args[-1] for call in stages_build._run_process.await_args_list]
    if builder_started:
        assert stage_roles == ["builder", "verifier"]
        assert p.paths.lock.exists()
    else:
        assert result.exit_code == 1
        assert "pytest exit 2" in result.reason
        assert stage_roles == []
        assert not p.paths.lock.exists()


@pytest.mark.parametrize("exit_code", [124, 127])
async def test_refactor_baseline_does_not_accept_execution_errors(
    pipeline, monkeypatch, exit_code
):
    p = pipeline
    p.state.strategy_id = "refactor"
    p.state.effective_max_repairs = 0
    monkeypatch.setenv("FACTORY_SANDBOX", "process")
    if exit_code == 124:
        command = (sys.executable, "-c", "import time; time.sleep(30)")
        monkeypatch.setattr(p, "_stage_timeout", lambda: 0)
    else:
        command = ("natsforge-no-such-test-command",)
    p.contract = replace(p.contract, command=command, green_exit_codes=(exit_code,))
    assert not await p._build_gate()
    stages_build._run_process.assert_not_awaited()
    assert "baseline test command" in p.state.reason
    assert PipelineState.load(p.paths.state).baseline_exit_code is None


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
    from orchestrator.acceptance import contract_for, contract_hash

    p.state.order = {'acceptanceVersion': 1}
    contract = p.state.acceptance = contract_for(p.ticket.read_bytes(), 'implement')
    proof = dict(contractHash=contract_hash(contract), results={})
    p.js[1]['payload']['acceptance'] = proof
    if review != 'missing':
        p.js[2]['payload']['acceptance'] = proof | {'results': {'line-1': 'VERIFIED'}}
    if review == 'needs_human':
        stages_review._run_process.return_value = (1, '', False)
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


@pytest.mark.parametrize("missing", ["task.created", "gate.passed", "review.passed"])
async def test_missing_evidence_stops_before_apply_and_denies_merge(
    pipeline, monkeypatch, capsys, missing
):
    from orchestrator.main import _print_result

    p = pipeline
    p.apply = True
    p.state.stage = "review"
    p.state.classification = build_classification()
    p.state.gate = p.state.review = "passed"
    p.state.reason = "tests passed"
    p.state.review_hash = p.state.changeset_hash = changeset_hash(())
    for kind in ("task.created", "gate.passed", "review.passed"):
        if missing == kind == "task.created":
            continue
        event = {"type": f"factory.{kind}", "payload": {"changesetHash": p.state.review_hash}}
        if kind != missing:
            event["eventId"] = kind
        p.js.append(event)
    apply = AsyncMock()
    monkeypatch.setattr(p, "_apply_sealed", apply)
    await p._run_stages()
    await p._publish_completed()
    result = p._result()
    _print_result(result, p.repo)
    output = capsys.readouterr().out
    assert result.exit_code == 1, output
    assert "incomplete evidence" in result.reason
    assert p.js[-1]["payload"]["reason"] == result.reason
    assert "Merge allowed: no" in output and "orchestrator.apply" not in output
    assert p.state.stage == "review"
    assert not p.paths.receipt.exists()
    assert all(e["type"] != "factory.run.sealed" for e in p.js)
    apply.assert_not_awaited()


async def test_later_gate_rejection_prevents_new_seal(pipeline):
    p = pipeline
    digest = changeset_hash(())
    p.state.gate = p.state.review = "passed"
    p.state.review_hash = digest
    p.js.extend([
        {"type": "factory.task.created"},
        {"type": "factory.gate.passed", "eventId": "g", "payload": {"changesetHash": digest}},
        {"type": "factory.review.passed", "eventId": "r", "payload": {"changesetHash": digest}},
        {"type": "factory.gate.rejected", "payload": {"reason": "withdrawn"}},
    ])
    assert not await p._seal_apply()
    assert not p.paths.receipt.exists()


@pytest.mark.parametrize("stale", [None, "hash", "attempt", "result", "timeout"])
async def test_attempt_must_prove_current_change(pipeline, stale):
    from agents.verifier import parse_args
    from orchestrator.acceptance import contract_for, contract_hash

    p = pipeline
    p.state.acceptance = contract = contract_for(b"Implement add", "implement")
    digest = changeset_hash(())
    proof = dict(contractHash=contract_hash(contract), results={})
    if stale == "result":
        proof["results"]["unknown"] = "VERIFIED"
    if stale == "timeout":
        stages_build._run_process.return_value = (1, "", True)
    async def report(*args):
        p.js.append(make_event(p.task_id, "verifier", "factory.gate.passed", dict(
            acceptance=proof, changesetHash="other" if stale == "hash" else digest,
            testCommand=list(p.contract.command), exitCode=0)))
        if stale == "attempt":
            p.js.append({"type": "factory.repair.started"})
        return 0, "", stale == "timeout"

    stages_build._run_process.side_effect = report
    await p._verify_attempt(None, False)
    assert p.state.gate == ("passed" if stale is None else "rejected")
    cmd = stages_build._run_process.await_args.args[0]
    parsed = parse_args(cmd[cmd.index("--task-id") :])
    assert parsed.acceptance["contractHash"] == contract_hash(contract)
    assert "Implement add" not in str(parsed.acceptance)
