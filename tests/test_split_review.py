"""Two independent reviews must survive replay and receipt validation together."""

import copy
from itertools import product

import pytest

from events.schema import make_event
from orchestrator.review_pair import (
    PROTOCOL,
    aggregate_pair,
    pair_context,
    review_part,
)


@pytest.fixture
def pair():
    context = pair_context(
        "task",
        "gate",
        "a" * 40,
        "b" * 64,
        {
            "contractHash": "c" * 64,
            "criteria": [
                {"id": "required", "required": True},
                {"id": "optional", "required": False},
            ],
        },
    )
    parsed = dict(
        verdict="passed",
        reason="checked",
        changesetHash="b" * 64,
        results={"required": "VERIFIED", "optional": "VERIFIED"},
    )
    return dict(
        context,
        reviews=[review_part(context, role, parsed) for role in ("code", "acceptance")],
    )


def test_verdict_matrix_and_missing_result_priority(pair):
    priority = ["unavailable", "rejected", "needs_human", "passed"]
    for left, right in product(priority, repeat=2):
        candidate = copy.deepcopy(pair)
        for part, verdict in zip(candidate["reviews"], (left, right), strict=True):
            part["verdict"] = verdict
        assert aggregate_pair(candidate) == min((left, right), key=priority.index)
    pair["reviews"].pop()
    assert aggregate_pair(pair) == "unavailable"


@pytest.mark.parametrize(
    "field",
    [
        "taskId",
        "gateEventId",
        "baseCommit",
        "changesetHash",
        "contractHash",
        "roundId",
    ],
)
def test_each_binding_is_mandatory(pair, field):
    pair[field] = "d" * len(pair[field])
    assert aggregate_pair(pair) == "unavailable"


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "swapped",
        "extra",
        "wrong_hash",
        "missing_results",
        "missing_rejected_results",
        "optional",
        "failed",
        "unverified",
    ],
)
def test_pair_is_closed_and_checks_all_criteria(pair, change):
    expected = "unavailable"
    if change == "missing":
        pair["reviews"] = []
    elif change == "duplicate":
        pair["reviews"][1] = pair["reviews"][0]
    elif change == "swapped":
        pair["reviews"][0]["perspective"] = "acceptance"
    elif change == "extra":
        pair["unexpected"] = True
    elif change == "wrong_hash":
        pair["reviews"][0]["changesetHash"] = "0" * 64
    elif change in ("missing_results", "missing_rejected_results"):
        pair["reviews"][1]["results"] = {}
        if change == "missing_rejected_results":
            pair["reviews"][1]["verdict"] = "rejected"
    else:
        key = "optional" if change == "optional" else "required"
        pair["reviews"][1]["results"][key] = (
            "NOT_VERIFIED" if change == "unverified" else "FAILED"
        )
        expected = {
            "optional": "passed",
            "failed": "rejected",
            "unverified": "needs_human",
        }[change]
    assert aggregate_pair(pair) == expected


def test_schema_accepts_only_closed_pair_evidence(pair):
    make_event(
        "task",
        "reviewer",
        "factory.review.passed",
        {
            "changesetHash": "b" * 64,
            "reviewPair": pair,
        },
    )
    pair["reviews"][0]["unknown"] = "no"
    with pytest.raises(ValueError, match="review pair"):
        make_event("task", "reviewer", "factory.review.passed", {"reviewPair": pair})


def test_pair_protocol_is_not_a_new_role():
    from orchestrator.models import LLM_ROLES

    assert PROTOCOL == "split-v1"
    assert "code" not in LLM_ROLES and "acceptance" not in LLM_ROLES


def _receipt(pair):
    from events.review_pair import part_binding
    from orchestrator.apply import Receipt
    from orchestrator.changeset import changeset_hash

    pair = copy.deepcopy(pair)
    pair["changesetHash"] = changeset_hash(())
    for part in pair["reviews"]:
        part["changesetHash"] = pair["changesetHash"]
        part["binding"] = part_binding(pair, part["perspective"])
    return Receipt(
        "task",
        pair["changesetHash"],
        (),
        {},
        "gate",
        "review",
        "passed",
        "/target",
        pair["changesetHash"],
        review_protocol=PROTOCOL,
        review_pair=pair,
    )


def test_receipt_roundtrip_requires_both_reviews_even_with_human_approval(pair):
    from dataclasses import replace

    from orchestrator.apply import ApplyError, Receipt, _require_verdict

    receipt = _receipt(pair)
    restored = Receipt.from_dict(receipt.to_dict())
    assert restored == receipt
    _require_verdict(restored, None)
    for invalid in (None, {}, dict(receipt.review_pair, reviews=[])):
        with pytest.raises(ApplyError, match="split review"):
            _require_verdict(replace(restored, review_pair=invalid), None)
    with pytest.raises(ApplyError, match="split review"):
        _require_verdict(replace(restored, gate_event_id="another"), None)


def _events(pair):
    from orchestrator.sealing import seal_payload

    receipt = _receipt(pair)
    return receipt, [
        make_event(
            "task", "orchestrator", "factory.task.created", {"reviewProtocol": PROTOCOL}
        ),
        make_event(
            "task",
            "verifier",
            "factory.gate.passed",
            {
                "changesetHash": receipt.changeset_hash,
                "acceptance": {
                    "contractHash": receipt.review_pair["contractHash"],
                    "results": {},
                },
            },
            event_id="gate",
        ),
        make_event(
            "task",
            "reviewer",
            "factory.review.passed",
            {
                "changesetHash": receipt.changeset_hash,
                "reviewPair": receipt.review_pair,
                "acceptance": {
                    "contractHash": receipt.review_pair["contractHash"],
                    "results": receipt.review_pair["reviews"][1]["results"],
                },
            },
            event_id="review",
        ),
        make_event("task", "orchestrator", "factory.run.sealed", seal_payload(receipt)),
    ]


def test_replay_checks_embedded_proof_and_rejects_late_duplicate(pair):
    from orchestrator.evidence import verified_seal

    receipt, events = _events(pair)
    assert verified_seal(events)
    for edit in ("part", "proof", "seal", "late", "gate", "repair", "gate_acceptance"):
        broken = copy.deepcopy(events)
        if edit == "part":
            broken[2]["payload"]["reviewPair"]["reviews"].pop()
        elif edit == "proof":
            del broken[2]["payload"]["reviewPair"]
        elif edit == "seal":
            broken[-1]["payload"]["reviewProofHash"] = "0" * 64
        elif edit == "late":
            broken.append(dict(broken[2], eventId="late"))
        elif edit == "gate":
            broken.append(dict(broken[1], eventId="new-gate"))
        elif edit == "gate_acceptance":
            broken[1]["payload"]["acceptance"] = None
        else:
            broken.append(
                make_event("task", "orchestrator", "factory.repair.started", {})
            )
        assert verified_seal(broken) is None, edit


async def test_two_calls_are_isolated_budgeted_and_detect_mutation(
    tmp_path, monkeypatch
):
    import agents.review_pair as runner
    from orchestrator.acceptance import contract_for, contract_hash

    contract = contract_for(b"Keep input unchanged", "implement")
    acceptance = dict(
        contractHash=contract_hash(contract), criteria=contract["criteria"]
    )
    digest = "b" * 64
    gate = make_event(
        "task", "verifier", "factory.gate.passed", {"changesetHash": digest}
    )
    monkeypatch.setattr(runner, "base_commit", lambda _: "a" * 40)
    monkeypatch.setattr(runner, "snapshot_changes", lambda _: ())
    monkeypatch.setattr(runner, "changeset_hash", lambda _: digest)

    async def replay(*_):
        return [gate]

    monkeypatch.setattr(runner, "replay_task_events", replay)
    calls = []

    async def ask(js, task, worktree, diff, events, turns, expected, **kwargs):
        assert events == [gate]
        assert kwargs["acceptance"] == acceptance
        calls.append((kwargs["perspective"], turns))
        events.append({"type": "private-result"})
        kwargs["acceptance"]["criteria"].clear()
        return dict(
            verdict="passed",
            reason="ok",
            changesetHash=expected,
            results={"line-1": "VERIFIED"},
        ), "private transcript"

    args = (None, "task", tmp_path, "diff", gate, digest, acceptance, 9, "", None)
    verdict, _, extra, _ = await runner.conduct_pair(*args, ask)
    assert verdict == "passed" and aggregate_pair(extra["reviewPair"]) == "passed"
    assert calls == [("code", 4), ("acceptance", 5)]

    async def mutate(*args, **kwargs):
        result = await ask(*args, **kwargs)
        monkeypatch.setattr(runner, "changeset_hash", lambda _: "0" * 64)
        return result

    with pytest.raises(ValueError, match="changed during"):
        await runner.conduct_pair(*args, mutate)


def test_standalone_apply_checks_the_reviewed_base_before_copy(tmp_path, pair):
    from dataclasses import replace

    from agents.review_pair import base_commit
    from events.review_pair import part_binding
    from orchestrator.apply import ApplyError, verify_worktree
    from orchestrator.worktree import ensure_git_repo

    ensure_git_repo(tmp_path)
    receipt = _receipt(pair)
    proof = copy.deepcopy(receipt.review_pair)
    proof["baseCommit"] = base_commit(tmp_path)
    for part in proof["reviews"]:
        part["binding"] = part_binding(proof, part["perspective"])
    receipt = replace(receipt, review_pair=proof)
    assert verify_worktree(tmp_path, receipt) == ()
    receipt = replace(receipt, review_pair=dict(proof, baseCommit="0" * 40))
    with pytest.raises(ApplyError, match="baseline"):
        verify_worktree(tmp_path, receipt)


def test_human_approval_never_replaces_missing_second_review(pair):
    from dataclasses import replace

    from orchestrator.apply import ApplyError, HumanApproval, _require_verdict

    receipt = _receipt(pair)
    proof = copy.deepcopy(receipt.review_pair)
    proof["reviews"][0]["verdict"] = "needs_human"
    receipt = replace(receipt, review_verdict="needs_human", review_pair=proof)
    approval = HumanApproval(
        "approved", "human", receipt.changeset_hash, receipt.review_event_id
    )
    _require_verdict(receipt, approval)
    proof["reviews"].pop()
    with pytest.raises(ApplyError, match="split review"):
        _require_verdict(receipt, approval)


def test_standalone_cli_applies_only_a_complete_split_receipt(tmp_path):
    from dataclasses import replace

    from agents.review_pair import base_commit
    from orchestrator.apply import main, write_receipt
    from tests.test_apply import _receipt as legacy_receipt
    from tests.test_apply import _worktree_with_changes

    worktree, baseline = _worktree_with_changes(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    receipt = legacy_receipt(worktree, target, baseline)
    acceptance = dict(contractHash="c" * 64, criteria=[dict(id="AC", required=True)])
    context = pair_context(
        receipt.task_id,
        receipt.gate_event_id,
        base_commit(worktree),
        receipt.changeset_hash,
        acceptance,
    )
    parsed = dict(
        verdict="passed",
        reason="ok",
        changesetHash=receipt.changeset_hash,
        results={"AC": "VERIFIED"},
    )
    proof = dict(
        context,
        reviews=[review_part(context, role, parsed) for role in ("code", "acceptance")],
    )
    receipt = replace(receipt, review_protocol=PROTOCOL, review_pair=proof)
    path = tmp_path / "receipt.json"
    args = ["--worktree", str(worktree), "--repo", str(target), "--receipt", str(path)]
    write_receipt(
        path, replace(receipt, review_pair=dict(proof, reviews=proof["reviews"][:1]))
    )
    assert main(args) == 1
    assert not list(target.iterdir())
    write_receipt(path, receipt)
    assert main(args) == 0
    assert (target / "mod.txt").read_text() == "new\n"
