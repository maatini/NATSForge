"""Failure injection without a broker, provider, or target project."""

from unittest.mock import AsyncMock

import pytest

from agents import harness
from events.schema import make_event
from orchestrator import stages_build, stages_plan, stages_triage
from orchestrator.changeset import changeset_hash
from orchestrator.pipeline_state import PipelineState, StateError
from tests.test_checkpoint_integrity import local_bus as local_bus
from tests.test_pipeline_resume import StopRun, _copy_target, _pipeline
from tests.test_pipeline_stages import pipeline as pipeline


async def test_crash_before_ack_never_relaunches_reserved_agent(
    tmp_path, local_bus, monkeypatch
):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "reserve")
    crash = AsyncMock(side_effect=StopRun)
    monkeypatch.setattr(stages_triage, "_run_process", crash)
    with pytest.raises(StopRun):
        await p.execute()
    saved = PipelineState.load(p.paths.state)
    assert saved.order["recovery"]["version"] == 2
    assert saved.stage == "created" and saved.recovery["active"]["role"] == "triage"
    result = await p.execute()
    assert "reservation" in result.reason and result.exit_code == 1
    crash.assert_awaited_once()


def test_ownership_is_exclusive_and_released(tmp_path):
    from orchestrator.recovery import task_owner

    with task_owner(tmp_path, "a"):
        with task_owner(tmp_path, "b"):
            with pytest.raises(StateError, match="owner"):
                with task_owner(tmp_path, "a"):
                    pytest.fail("duplicate owner")
    with task_owner(tmp_path, "a"):
        pass


async def test_old_gate_does_not_authorize_new_verifier(pipeline):
    p = pipeline
    p.paths.lock.write_text("{}")
    p.js.append(make_event(p.task_id, "verifier", "factory.gate.passed", {}))
    assert not await p._build_gate()
    assert not p.state.repairs and p.state.gate == "rejected"


@pytest.mark.parametrize("code", [1, 5])
async def test_untyped_or_empty_suite_never_repairs(pipeline, code):
    p = pipeline
    p.paths.lock.write_text("{}")

    async def run(*args):
        if args[-1] == "verifier":
            p.js.append(
                make_event(
                    p.task_id,
                    "verifier",
                    "factory.gate.rejected",
                    dict(
                        changesetHash=changeset_hash(()),
                        reason="tests failed",
                        exitCode=code,
                        testCommand=list(p.contract.command),
                        **({"failureCode": "tests"} if code == 5 else {}),
                    ),
                )
            )
            return 1, "", False
        return 0, "", False

    stages_build._run_process.side_effect = run
    assert not await p._build_gate()
    assert p.state.builder_attempts == 1 and not p.state.repairs


async def test_cyclic_failure_stops_before_budget(pipeline):
    p = pipeline
    p.paths.lock.write_text("{}")
    p.state.effective_max_repairs = 5

    async def run(*args):
        if args[-1] == "verifier":
            p.js.append(
                make_event(
                    p.task_id,
                    "verifier",
                    "factory.gate.rejected",
                    dict(
                        changesetHash=changeset_hash(()),
                        reason="AB"[p.state.repairs % 2],
                        exitCode=1,
                        testCommand=list(p.contract.command),
                        failureCode="tests",
                    ),
                )
            )
            return 1, "", False
        return 0, "", False

    stages_build._run_process.side_effect = run
    assert not await p._build_gate()
    assert p.state.repairs == 2 and "no progress" in p.state.reason


async def test_outside_write_stops_before_red_even_with_conflict(pipeline, monkeypatch):
    p = pipeline
    red = AsyncMock()
    monkeypatch.setattr(stages_plan, "run_command", red)
    monkeypatch.setattr(p, "_test_contract_rejection", lambda: "test contract conflict")

    async def write(*args):
        (p.repo / "module.py").write_text("changed")
        return 0, "", False

    stages_plan._run_process.side_effect = write
    assert not await p._test()
    assert "outside write_roots" in p.state.reason
    red.assert_not_called()


async def test_existing_unbound_lock_never_launches_tester(pipeline):
    p = pipeline
    p.paths.lock.write_text("{}")
    assert not await p._test()
    stages_plan._run_process.assert_not_called()


async def test_provider_error_after_tool_never_replays(monkeypatch, tmp_path):
    from tests.test_harness import _install_fallback, _Opts

    _install_fallback(monkeypatch, ("other", {}))
    monkeypatch.setattr(harness, "publish_event", AsyncMock())
    hook = harness.make_pre_tool_hook(None, "t", "builder")
    calls = []

    async def query(**kwargs):
        calls.append(kwargs)
        await hook({"tool_name": "Bash"}, "id", None)
        raise RuntimeError("API Error: 503")
        yield

    with pytest.raises(RuntimeError, match="503"):
        await harness.run_query_with_fallback(
            query, prompt="", options=_Opts(model="a"), role="builder"
        )
    assert len(calls) == 1


@pytest.mark.parametrize("budget", [0, 1])
async def test_bound_finding_reopens_gate_and_both_reviews(
    nats_url, tmp_path, monkeypatch, budget
):
    from orchestrator.evidence import verified_seal
    from tests.test_orchestrator import _events, _run

    monkeypatch.setenv("FAKE_PRODUCT_FINDING", "1")
    result = await _run(
        repo=_copy_target(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url=nats_url,
        max_repairs=budget,
        cleanup=False,
    )
    history = await _events(nats_url, result.task_id)
    reviews = [e for e in history if e["type"].startswith("factory.review.")]
    gates = [e for e in history if e["type"] == "factory.gate.passed"]
    assert reviews[0]["type"] == "factory.review.rejected", result.reason
    assert len(reviews) == len(gates) == budget + 1 and result.repairs == budget
    seals = [e for e in history if e["type"] == "factory.run.sealed"]
    assert len(seals) == budget
    assert history[-1]["payload"]["handoff"] == result.handoff
    assert reviews[0]["eventId"] in result.handoff
    assert ("resolved after repair" if budget else "budget") in result.handoff
    if budget:
        assert verified_seal(history) == seals[0]["payload"]
        late_repair = make_event(result.task_id, "orchestrator", "factory.repair.started", {"attempt": 2})
        assert verified_seal([*history, late_repair]) is None
        pairs = [e["payload"]["reviewPair"] for e in reviews]
        assert pairs[0]["roundId"] != pairs[1]["roundId"]
        assert (
            gates[0]["eventId"]
            != gates[1]["eventId"]
            == seals[0]["payload"]["gateEventId"]
        )
        assert result.exit_code == 0
    else:
        assert result.exit_code == 1


def test_ledger_claim_is_atomic_across_workers(tmp_path):
    from orchestrator.command_ledger import CommandLedger

    first, second = CommandLedger(tmp_path), CommandLedger(tmp_path)
    assert first.claim("cmd", "one")
    assert not second.claim("cmd", "two")
    assert not second.claim("other", "one")
    assert first.seen("cmd")["outcome"] == "reserved"


def test_apply_and_recovery_cannot_race(tmp_path):
    from orchestrator.apply import ApplyError, recover_apply, target_owner

    with target_owner(tmp_path):
        with pytest.raises(ApplyError, match="owner"):
            recover_apply(tmp_path)
    assert recover_apply(tmp_path) == []


def test_recovery_expiry_and_budget_tampering(monkeypatch):
    from orchestrator import recovery

    s = PipelineState(task_id="time", order={"recovery": recovery.policy(10, 0)})
    s.recovery = recovery.initial()
    start = s.recovery["started"]
    monkeypatch.setattr(recovery.time, "time", lambda: start + 89)
    assert recovery.remaining(s, 10) == 1
    monkeypatch.setattr(recovery.time, "time", lambda: start + 90)
    with pytest.raises(StateError, match="deadline"):
        recovery.remaining(s, 10)
    s.recovery["counts"]["builder"] = 2
    with pytest.raises(StateError, match="counters"):
        recovery.check_recovery(s)


@pytest.mark.parametrize(
    "fault", ["missing", "mixed", "path", "text", "unverified", "optional"]
)
def test_missing_or_unproven_finding_never_grants_repair(tmp_path, fault):
    from orchestrator.changeset import FileEntry
    from orchestrator.recovery import product_finding

    (tmp_path / "x.py").write_text("return False")
    finding = dict(criterion="c", path="x.py", line=1, text="return False")
    criteria = [dict(id="c", required=fault != "optional", proof="review")]
    contract = dict(criteria=criteria, paths=None)
    acceptance = dict(verdict="rejected", finding=finding, results={"c": "FAILED"})
    code = dict(verdict="passed")
    if fault == "missing":
        acceptance.pop("finding")
    elif fault == "mixed":
        code["verdict"] = "needs_human"
    elif fault == "path":
        finding["path"] = "tests/x.py"
    elif fault == "text":
        finding["text"] = "return True"
    elif fault == "unverified":
        acceptance["results"]["other"] = "NOT_VERIFIED"
    entries = (FileEntry("x.py", "digest", "write"),)
    assert not product_finding(
        dict(reviews=[code, acceptance]), contract, tmp_path, entries, ("tests",)
    )


async def test_no_retry_with_same_invalid_key(monkeypatch):
    from tests.test_harness import _install_fallback, _Opts

    env = {"ANTHROPIC_API_KEY": "invalid"}
    _install_fallback(monkeypatch, ("other", env))
    calls = []

    async def query(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("API Error: 401")
        yield

    with pytest.raises(RuntimeError, match="401"):
        await harness.run_query_with_fallback(
            query, prompt="", options=_Opts(env=env), role="tester"
        )
    assert len(calls) == 1


def test_repair_withdraws_stale_approval_from_replay_and_projection():
    from monitor.projection import Verdicts
    from orchestrator.pipeline_events import gate_approved_hash

    history = [
        make_event("test", "verifier", "factory.gate.passed", {"changesetHash": "old"}),
        make_event("test", "reviewer", "factory.review.rejected", {}),
        make_event("test", "orchestrator", "factory.repair.started", {"attempt": 1}),
    ]
    verdicts = Verdicts()
    for event in history:
        verdicts.consume(event)
    assert verdicts.gate == "pending" and verdicts.review == "missing"
    assert not gate_approved_hash(history)


async def test_origin_prevents_deadline_extension(tmp_path, local_bus, monkeypatch):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "deadline")
    stop = AsyncMock(side_effect=StopRun)
    monkeypatch.setattr(p, "_triage_stage", stop)
    with pytest.raises(StopRun):
        await p.execute()
    saved = PipelineState.load(p.paths.state)
    saved.recovery["started"] -= 1
    saved.save(p.paths.state)
    assert (await p.execute()).exit_code == 1
    stop.assert_awaited_once()


async def test_cancellation_prevents_new_reservation(tmp_path, local_bus, monkeypatch):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "cancel")
    stop = AsyncMock(side_effect=StopRun)
    with monkeypatch.context() as m:
        m.setattr(p, "_triage_stage", stop)
        with pytest.raises(StopRun):
            await p.execute()
    local_bus.append(
        make_event(p.task_id, "orchestrator", "factory.task.cancelled", {})
    )
    monkeypatch.setattr(stages_triage, "_run_process", stop)
    assert "cancelled" in (await p.execute()).reason
    stop.assert_awaited_once()
