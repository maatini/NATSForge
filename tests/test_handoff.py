"""Bounded diagnosis and operator handoff. No external provider or broker."""

from unittest.mock import AsyncMock

import pytest

from events.schema import make_event
from orchestrator import stages_build
from orchestrator.changeset import FileEntry, changeset_hash
from orchestrator.main import _print_result
from tests.test_checkpoint_integrity import local_bus as local_bus
from tests.test_pipeline_resume import _copy_target, _pipeline
from tests.test_pipeline_resume import reviewed as reviewed
from tests.test_pipeline_stages import pipeline as pipeline


async def test_report_survives_ack_loss_without_reapplying(
    reviewed, monkeypatch, capsys
):
    from orchestrator import stages_review

    p, events, apply = reviewed
    publish = stages_review.publish_event

    async def lose_ack(bus, event):
        await publish(bus, event)
        if event["type"] == "factory.task.completed":
            raise TimeoutError("secret token")

    monkeypatch.setattr(stages_review, "publish_event", lose_ack)
    result = await p.execute()
    assert "unconfirmed" in result.handoff and "secret" not in result.handoff
    assert not result.merge_allowed
    report = events[-1]["payload"]["handoff"]
    result = await p.execute()
    assert result.handoff == report and "applied" in report and result.merge_allowed
    _print_result(result, p.repo)
    assert report in capsys.readouterr().out
    apply.assert_called_once()
    assert len([e for e in events if e["type"] == "factory.task.completed"]) == 1


async def test_connection_failure_is_local_only(tmp_path, monkeypatch):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "offline")
    monkeypatch.setattr(
        "orchestrator.pipeline.connect_js", AsyncMock(side_effect=RuntimeError("token"))
    )
    result = await p.execute()
    assert result.exit_code == 1 and "unconfirmed" in result.handoff
    assert "token" not in result.handoff and "token" not in result.reason
    assert not p.paths


async def test_controlled_stop_is_not_a_retryable_exception(
    tmp_path, local_bus, monkeypatch
):
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "blocked")

    async def stop():
        await p._reject("raw secret", role="triage")
        return False

    handle = AsyncMock(side_effect=stop)
    monkeypatch.setattr(p, "_triage_stage", handle)
    first = await p.execute()
    payload = local_bus[-1]["payload"]
    assert not payload["retryable"] and not first.merge_allowed
    assert "triage" in first.handoff and "secret" not in first.handoff
    assert (await p.execute()).handoff == first.handoff == payload["handoff"]
    handle.assert_awaited_once()


@pytest.mark.parametrize("cycle", [True, False])
async def test_stagnation_or_cycle_stops_and_guides_next_attempt(
    pipeline, monkeypatch, cycle
):
    p = pipeline
    p.paths.lock.write_text("{}")
    p.state.effective_max_repairs = 6

    def entries(_):
        i = p.state.builder_attempts
        return (FileEntry("module.py", str(i % 2 if cycle else i), "write"),)

    monkeypatch.setattr(stages_build, "snapshot_changes", entries)
    builders = []

    async def run(cmd, timeout, env, role):
        if role == "builder":
            builders.append(cmd)
            return 0, "", False
        p.js.append(
            make_event(
                p.task_id,
                "verifier",
                "factory.gate.rejected",
                dict(
                    changesetHash=changeset_hash(entries(None)),
                    failureCode="tests",
                    failureDetail={
                        "scope": "f" * 64,
                        "ids": ["tests/test_a.py::test_empty"],
                    },
                    reason=f"secret: /tmp/{len(builders)}",
                    exitCode=1,
                    testCommand=list(p.contract.command),
                ),
            )
        )
        return 1, "", False

    stages_build._run_process.side_effect = run
    assert not await p._build_gate()
    assert len(builders) == 3
    assert ("cycle" if cycle else "stagnation") in p.state.reason
    hint = builders[-1][builders[-1].index("--repair-reason") + 1]
    assert "test_empty" in hint and "module.py" in hint and "secret" not in hint
    assert "different" in hint and "remaining" in hint


def test_invalid_failure_detail_never_becomes_a_hint():
    with pytest.raises(ValueError):
        make_event(
            "task",
            "verifier",
            "factory.gate.rejected",
            dict(
                failureCode="tests",
                failureDetail={"scope": "f" * 64, "ids": ["../../host::bad"]},
            ),
        )


def test_gate_command_collects_only_complete_diagnostics(tmp_path):
    from agents.verifier import run_command
    from orchestrator.target_contract import load_contract

    contract = load_contract(tmp_path)
    path = tmp_path / "test_x.py"
    path.write_text("def test_a(): assert False\ndef test_b(): assert False\n")
    first = run_command(tmp_path, contract.command)
    assert first.exit_code == 1
    assert first.failure_detail["ids"] == ["test_x.py::test_a", "test_x.py::test_b"]
    path.write_text("def test_a(): assert False\ndef test_b(): assert True\n")
    second = run_command(tmp_path, contract.command)
    assert second.failure_detail["scope"] == first.failure_detail["scope"]
    assert second.failure_detail["ids"] == ["test_x.py::test_a"]
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -x\n")
    assert not run_command(tmp_path, contract.command).failure_detail


async def test_deadline_before_reservation_is_final(tmp_path, local_bus, monkeypatch):
    from orchestrator import recovery, stages_triage

    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "expired")
    original = p._open_worktree
    run = AsyncMock()
    monkeypatch.setattr(stages_triage, "_run_process", run)

    async def open_expired():
        path = await original()
        monkeypatch.setattr(
            recovery,
            "time",
            type("Clock", (), {"time": lambda: p.state.recovery["started"] + 100000}),
        )
        return path

    monkeypatch.setattr(p, "_open_worktree", open_expired)
    result = await p.execute()
    assert "deadline" in result.handoff and result.exit_code == 1
    assert (await p.execute()).handoff == result.handoff
    assert [
        row["payload"]["retryable"]
        for row in local_bus
        if row["type"] == "factory.task.completed"
    ] == [False]
    run.assert_not_called()


async def test_abort_during_backoff_never_calls_fallback(monkeypatch):
    import asyncio

    from agents.harness import run_query_with_fallback
    from tests.test_harness import _install_fallback, _Opts

    _install_fallback(monkeypatch, ("secondary", {"ANTHROPIC_API_KEY": "different"}))
    calls = []

    async def query(prompt, options):
        calls.append(options.model)
        raise RuntimeError("API Error: 503")
        yield

    pause = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await run_query_with_fallback(
            query,
            prompt="",
            options=_Opts(model="primary"),
            role="builder",
            sleep=pause,
            jitter=lambda lo, hi: hi,
        )
    pause.assert_awaited_once_with(0.5)
    assert calls == ["primary"]


def test_progress_resets_stagnation_and_replay_still_recognizes_cycle():
    from orchestrator.diagnosis import Finding
    from orchestrator.pipeline_state import PipelineState, StateError
    from orchestrator.recovery import allow_repair, check_recovery, initial, policy

    s = PipelineState(
        task_id="t", order={"recovery": policy(20, 6)}, recovery=initial()
    )
    for i, ids in enumerate((["A", "B"], ["A", "B"], ["A"], ["A"], ["A", "B"])):
        s.builder_attempts = i + 1
        s.repairs = i
        r = s.recovery
        r["counts"] = dict(builder=i + 1, verifier=i + 1)
        finding = Finding("criterion", f"evt{i}", dict(scope="f" * 64, ids=ids))
        entries = (FileEntry("script.py", str(i % 4), "write"),)
        assert allow_repair(
            s,
            budget=6,
            record=r,
            finding=finding,
            entries=entries,
            roots=(),
            hint="check criterion",
        ) == (i < 4)
        if i == 2:
            assert "fewer failures" in s.attempt_repair_reason
        check_recovery(s)
        s = PipelineState.from_dict(s.to_dict())
    assert s.recovery["stop"] == "cycle"
    s.recovery["history"][0]["detail"]["ids"] = ["Z"]
    with pytest.raises(StateError, match="history"):
        check_recovery(s)


async def test_real_verifier_supplies_bounded_hint(nats_url, tmp_path, monkeypatch):
    from tests.test_orchestrator import _events, _run

    monkeypatch.setenv("FAKE_BUILDER_SKIP", "1")
    result = await _run(
        repo=_copy_target(tmp_path),
        worktree_root=tmp_path / "wt",
        nats_url=nats_url,
        verifier="agents.verifier",
    )
    events = await _events(nats_url, result.task_id)
    (failure,) = [e for e in events if e["type"] == "factory.gate.rejected"]
    (repair,) = [e for e in events if e["type"] == "factory.repair.started"]
    name = failure["payload"]["failureDetail"]["ids"][0]
    assert name in repair["payload"]["reason"] and name in result.handoff
    assert failure["eventId"] in result.handoff
    assert result.exit_code == 0 and result.merge_allowed


@pytest.mark.parametrize("bad", ["x" * 8193, "\x1b[31mred", {}, ""])
def test_invalid_handoff_is_rejected(bad):
    with pytest.raises(ValueError, match="handoff"):
        make_event("task", "orchestrator", "factory.task.completed", {"handoff": bad})
