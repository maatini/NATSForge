"""Exercise the real reviewer entry point with two fake SDK conversations."""

import json

import pytest

import agents.review_pair as runner
import agents.reviewer as reviewer
from orchestrator.acceptance import contract_for, contract_hash
from tests.test_planner_reviewer_agents import (
    _gate_event,
    _install,
    _reviewer_args,
    _reviewer_setup,
)


@pytest.mark.parametrize("second", ["passed", "rejected", "needs_human", "malformed"])
async def test_real_entry_point_runs_two_fresh_read_only_queries(
    tmp_path, monkeypatch, second
):
    worktree, digest = _reviewer_setup(tmp_path)
    contract = contract_for(b"Keep input unchanged", "implement")
    acceptance = dict(
        criteria=contract["criteria"], contractHash=contract_hash(contract)
    )
    gate = _gate_event(digest)
    gate["payload"]["acceptance"] = dict(
        contractHash=acceptance["contractHash"], results={}
    )
    code = dict(verdict="passed", reason="PRIVATE_CODE_VERDICT", changesetHash=digest)
    result = dict(
        verdict=second,
        reason="acceptance result",
        changesetHash=digest,
        results={"line-1": "VERIFIED"},
    )
    published, prompts = _install(
        monkeypatch, reviewer, [json.dumps(code), json.dumps(result)], events=[gate]
    )
    monkeypatch.setattr(runner, "replay_task_events", reviewer.replay_task_events)
    monkeypatch.setattr(reviewer, "role_has_key", lambda _: True)
    options = []
    original_options = reviewer.agent_options

    def capture(*args, **kwargs):
        option = original_options(*args, **kwargs)
        options.append(option.kwargs)
        return option

    monkeypatch.setattr(reviewer, "agent_options", capture)
    args = _reviewer_args(worktree)
    args.acceptance = acceptance
    args.max_turns = 9
    args.output_dir = str(tmp_path / "outputs")
    status = await reviewer.run_reviewer(args)
    expected = "unavailable" if second == "malformed" else second
    assert status == (0 if expected == "passed" else 1)
    assert published[-1]["type"] == "factory.review." + expected
    assert len(prompts) == 2 and "PRIVATE_CODE_VERDICT" not in prompts[1]
    assert [o["max_turns"] for o in options] == [4, 5]
    assert options[0]["system_prompt"] != options[1]["system_prompt"]
    for option in options:
        assert option["tools"] == option["allowed_tools"] == ["Read", "Glob", "Grep"]
        assert "Bash" in option["disallowed_tools"]
        assert option["setting_sources"] == []
        assert option["permission_mode"] == "dontAsk"
    reviews = [e for e in published if e["type"].startswith("factory.review.")]
    assert len(reviews) == 1  # no first-review pass can release a run
    if expected != "unavailable":
        assert len(reviews[0]["payload"]["reviewPair"]["reviews"]) == 2


@pytest.mark.parametrize("failure", ["crash", "gate", "base", "budget"])
async def test_second_review_failure_or_gate_drift_never_passes(
    tmp_path, monkeypatch, failure
):
    worktree, digest = _reviewer_setup(tmp_path)
    contract = contract_for(b"Keep input unchanged", "implement")
    acceptance = dict(
        criteria=contract["criteria"], contractHash=contract_hash(contract)
    )
    gate = _gate_event(digest)
    gate["payload"]["acceptance"] = dict(
        contractHash=acceptance["contractHash"], results={}
    )
    events = [gate]
    published, _ = _install(monkeypatch, reviewer, ["unused"], events=events)
    monkeypatch.setattr(runner, "replay_task_events", reviewer.replay_task_events)
    monkeypatch.setattr(reviewer, "role_has_key", lambda _: True)
    calls = []

    async def ask(*args, **kwargs):
        calls.append(kwargs["perspective"])
        if failure == "crash" and len(calls) == 2:
            raise RuntimeError("second reviewer crashed")
        if failure == "gate":
            events.append(dict(gate, type="factory.gate.rejected"))
        if failure == "base":
            monkeypatch.setattr(runner, "base_commit", lambda _: "0" * 40)
        return dict(
            verdict="passed",
            reason="ok",
            changesetHash=digest,
            results={"line-1": "VERIFIED"},
        ), "private"

    monkeypatch.setattr(reviewer, "_ask_review", ask)
    args = _reviewer_args(worktree)
    args.acceptance = acceptance
    args.max_turns = 1 if failure == "budget" else 8
    assert await reviewer.run_reviewer(args) == 1
    assert published[-1]["type"] == "factory.review.unavailable"
    assert not any(e["type"] == "factory.review.passed" for e in published)
    assert len(calls) == {"crash": 2, "gate": 1, "base": 1, "budget": 0}[failure]
