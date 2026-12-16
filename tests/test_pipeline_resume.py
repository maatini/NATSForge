"""Pipeline checkpoints: state roundtrip and resume behaviour.

The resume contract is fail closed:

- a worktree with a ``state.json`` continues at ``state.stage`` (the last
  completed milestone) and skips every milestone before it;
- a worktree whose content no longer matches the checkpoint hash is not
  touched: ``ensure_checkpoint_matches`` raises
  ``RuntimeError("worktree changed since checkpoint")``. ``execute``
  catches it like every other error and reports it as a rejected result
  with reason ``orchestrator error: worktree changed since checkpoint``;
- a worktree without ``state.json`` is never adopted: the internal
  ``FileExistsError`` is also caught by ``execute`` and surfaces as a
  rejected result whose reason names the existing worktree.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from events.schema import SUBJECTS
from orchestrator.apply import ApplyError
from orchestrator.changeset import FileEntry, changeset_hash, snapshot_changes
from orchestrator.classification import classification_to_dict, parse_classification
from orchestrator.nats_client import connect_js, replay_task_events
from orchestrator.pipeline import (
    STAGES,
    Pipeline,
    PipelinePaths,
    PipelineState,
    StateError,
    ensure_checkpoint_matches,
    ensure_strategy_matches,
)
from orchestrator.worktree import create_worktree, ensure_git_repo

ROOT = Path(__file__).resolve().parents[1]
FAKE_BUILDER = ROOT / "tests" / "fakes" / "fake_builder.py"
FAKE_VERIFIER = ROOT / "tests" / "fakes" / "fake_verifier.py"
FAKE_PLANNER = ROOT / "tests" / "fakes" / "fake_planner.py"
FAKE_TESTER = ROOT / "tests" / "fakes" / "fake_tester.py"
FAKE_REVIEWER = ROOT / "tests" / "fakes" / "fake_reviewer.py"
FAKE_TRIAGE = ROOT / "tests" / "fakes" / "fake_triage.py"
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"


def _copy_target(tmp_path: Path) -> Path:
    from monitor.scaffolding import write_sample_target

    dest = write_sample_target(tmp_path / "target")
    leftover = dest / "tests" / "test_utils.py"
    if leftover.is_file():
        leftover.unlink()
    return dest


def _fakes(**overrides) -> dict:
    params = dict(
        planner=str(FAKE_PLANNER),
        tester=str(FAKE_TESTER),
        builder=str(FAKE_BUILDER),
        verifier=str(FAKE_VERIFIER),
        reviewer=str(FAKE_REVIEWER),
        researcher=None,
        triage_agent=str(FAKE_TRIAGE),
        max_repairs=2,
    )
    params.update(overrides)
    return params


async def _run(nats_url: str, tmp_path: Path, task_id: str, **kwargs):
    """Run via Pipeline directly (run_pipeline lacks triage_agent passthrough)."""
    merged = {**_fakes(), **kwargs}
    merged.setdefault("ticket", SAMPLE_TICKET)
    merged.setdefault("worktree_root", tmp_path / "wt")
    merged.setdefault("max_turns", 5)
    merged.setdefault("timeout", 30)
    merged.setdefault("cleanup", False)
    extra = {k: merged.pop(k) for k in ("triage_agent", "research_mode") if k in merged}
    pipeline = Pipeline(nats_url=nats_url, task_id=task_id, **merged, **extra)
    return await pipeline.execute()


def _classification_dict() -> dict:
    cls, errors = parse_classification(
        {
            "workIntent": "implement",
            "artifactType": "existing-change",
            "scope": "small",
            "risk": "low",
            "confidence": "high",
            "needsResearch": False,
            "researchReason": "",
            "rationale": "Small change.",
            "architecture": {
                "shape": "existing-tree",
                "layout": "existing-tree",
                "organization": "none",
                "alternatives": [],
                "rationale": "Keep the tree.",
            },
        }
    )
    assert errors == [] and cls is not None
    return classification_to_dict(cls)


def _pipeline(repo: Path, worktree_root: Path, task_id: str) -> Pipeline:
    return Pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url="nats://127.0.0.1:1",
        worktree_root=worktree_root,
        max_turns=5,
        timeout=5,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
    )


def test_pipeline_rejects_go_marker_repo_without_factory_toml(tmp_path: Path):
    repo = _copy_target(tmp_path)
    (repo / "go.mod").write_text("module example.com/x\n")
    # Deterministic triage: the constructor no longer raises; the
    # reject decision is published as evidence once connected (§4, §6).
    pipeline = _pipeline(repo, tmp_path / "wt", "preflight-reject-1")
    assert pipeline.triage.outcome == "reject"
    assert pipeline.triage.reason_code == "missing_contract"
    assert pipeline.strategy_id == "reject"


def test_pipeline_warns_on_go_ticket_without_factory_toml(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    repo = _copy_target(tmp_path)
    ticket = tmp_path / "go-ticket.md"
    ticket.write_text("# Space Invaders\nImplementierung mit Go + HTMX\n")
    pipeline = Pipeline(
        ticket=ticket,
        repo=repo,
        nats_url="nats://127.0.0.1:1",
        worktree_root=tmp_path / "wt",
        max_turns=5,
        timeout=5,
        cleanup=False,
        task_id="preflight-warn-1",
        **_fakes(),
    )
    # Warnings go through logging since plan Phase 5A; the CLI entry
    # point configures stderr output, tests assert on the records.
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "preflight warning" in message and "Go" in message for message in messages
    )
    assert caplog.records[0].levelname == "WARNING"
    assert caplog.records[0].name == "orchestrator.pipeline"
    # Promoted to a human decision (§4): the run does not start stages,
    # but the frozen contract stays the Python default for evidence.
    assert pipeline.triage.outcome == "needs_human"
    assert pipeline.triage.reason_code == "stack_mismatch_hint"
    assert pipeline.contract.command[1:] == ("-m", "pytest", "-q")


async def _events(nats_url: str, task_id: str) -> list[dict]:
    nc, js = await connect_js(nats_url)
    try:
        return await replay_task_events(js, task_id)
    finally:
        await nc.close()


# -- state unit tests ------------------------------------------------------


def test_state_roundtrip_keeps_every_field():
    state = PipelineState(
        task_id="task-1",
        stage="build_gate",
        changeset_hash="abc",
        gate="passed",
        reason="why",
        review="needs_human",
        review_hash="def",
        review_mode="demo",
        repairs=2,
        builder_attempts=3,
        attempt_repair_reason="retry",
        applied=("utils.py", "tests/test_utils.py"),
        apply_error=None,
        strategy_id="docs",
        strategy_catalog_version=3,
        strategy_hint="docs",
        strategy_source="operator",
        triage_outcome="",
        triage_reason_code="",
        triage_reason="",
        output_artifacts=(),
        classification=_classification_dict(),
        effort_class="lean",
        research_required=True,
        effective_max_turns=12,
        effective_timeout=300,
        effective_max_repairs=1,
    )
    data = state.to_dict()
    assert data["taskId"] == "task-1"
    assert data["applied"] == ["utils.py", "tests/test_utils.py"]
    assert data["strategyCatalogVersion"] == 3
    assert data["classification"]["artifactType"] == "existing-change"
    assert data["classification"]["architecture"]["shape"] == "existing-tree"
    assert data["effortClass"] == "lean"
    assert data["researchRequired"] is True
    assert data["effectiveMaxTurns"] == 12
    assert data["effectiveTimeout"] == 300
    assert data["effectiveMaxRepairs"] == 1
    assert PipelineState.from_dict(data) == state
    # JSON turns tuples into lists; from_dict restores the tuple.
    assert PipelineState.from_dict(json.loads(json.dumps(data))) == state


def test_state_defaults_for_minimal_document():
    state = PipelineState.from_dict({"taskId": "task-2"})
    assert state.stage == STAGES[0] == "created"
    assert state.changeset_hash == ""
    assert state.gate == "rejected"
    assert state.review == "missing"
    assert state.applied == ()
    assert state.attempt_repair_reason is None
    assert state.apply_error is None
    assert state.classification is None
    assert state.effort_class == ""
    assert state.research_required is False
    assert state.effective_max_turns is None
    assert state.effective_timeout is None
    assert state.effective_max_repairs is None


def test_state_save_and_load_are_atomic(tmp_path: Path):
    path = tmp_path / "meta" / "state.json"
    state = PipelineState(task_id="task-3", stage="test", changeset_hash="hash")
    state.save(path)
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith('{\n  "')
    assert json.loads(raw) == state.to_dict()
    assert PipelineState.load(path) == state
    assert [item.name for item in path.parent.iterdir()] == ["state.json"]


def test_state_save_replaces_previous_content(tmp_path: Path):
    path = tmp_path / "state.json"
    PipelineState(task_id="task-4", stage="created").save(path)
    PipelineState(task_id="task-4", stage="review", repairs=1).save(path)
    loaded = PipelineState.load(path)
    assert loaded.stage == "review"
    assert loaded.repairs == 1


def test_state_load_missing_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        PipelineState.load(tmp_path / "does-not-exist.json")


def test_state_load_invalid_json_raises(tmp_path: Path):
    path = tmp_path / "state.json"
    path.write_text("[[[", encoding="utf-8")
    with pytest.raises(StateError, match="invalid pipeline state"):
        PipelineState.load(path)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({}, "no taskId"),
        ({"taskId": 5}, "no taskId"),
        ({"taskId": "t", "stage": "unknown"}, "unknown pipeline stage"),
        ({"taskId": "t", "applied": "utils.py"}, "list of paths"),
        ({"taskId": "t", "repairs": "1"}, "must be an integer"),
        ({"taskId": "t", "reason": 7}, "must be a string"),
        ([], "must be a JSON object"),
    ],
)
def test_state_load_rejects_bad_documents(tmp_path: Path, payload, match: str):
    path = tmp_path / "state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(StateError, match=match):
        PipelineState.load(path)


# -- checkpoint guard unit tests ------------------------------------------


def test_checkpoint_mismatch_raises_runtime_error(tmp_path: Path):
    repo = _copy_target(tmp_path)
    ensure_git_repo(repo)
    state = PipelineState(task_id="task-5", stage="test", changeset_hash="stale")
    with pytest.raises(RuntimeError, match="worktree changed since checkpoint"):
        ensure_checkpoint_matches(state, repo)


@pytest.mark.parametrize("version", [1, 2])
def test_old_catalog_checkpoint_fails_closed_on_catalog_v3(version: int):
    # A pre-v3 checkpoint must not resume under catalog 3: the bump
    # ends those runs deliberately, and they have to be restarted.
    state = PipelineState(
        task_id="task-old",
        stage="plan",
        strategy_id="implement",
        strategy_catalog_version=version,
    )
    with pytest.raises(StateError, match=f"catalog version {version}"):
        ensure_strategy_matches(state, "auto")


def test_refactor_checkpoint_keeps_persisted_baseline_exit_code():
    # The baseline result is persisted before the builder starts, so a
    # resume after a crash never recomputes it on the mutated tree.
    state = PipelineState(
        task_id="task-refactor",
        stage="build_gate",
        strategy_id="refactor",
        strategy_catalog_version=3,
        baseline_exit_code=0,
        classification=_classification_dict(),
    )
    data = state.to_dict()
    assert data["baselineExitCode"] == 0
    assert PipelineState.from_dict(json.loads(json.dumps(data))) == state


def test_state_load_rejects_invalid_classification():
    payload = {
        "taskId": "task-bad-cls",
        "strategyCatalogVersion": 3,
        "classification": {"workIntent": "bogus"},
    }
    with pytest.raises(StateError, match="invalid stored classification"):
        PipelineState.from_dict(payload)


def test_checkpoint_matches_after_new_worktree(tmp_path: Path):
    repo = _copy_target(tmp_path)
    worktree = create_worktree(repo, "task-6", tmp_path / "wt")
    state = PipelineState(task_id="task-6", stage="created", changeset_hash="ignored")
    ensure_checkpoint_matches(state, worktree)  # "created" needs no hash
    state.stage = "test"
    state.changeset_hash = changeset_hash(snapshot_changes(worktree))
    ensure_checkpoint_matches(state, worktree)


async def test_existing_worktree_without_state_raises_file_exists_error(tmp_path: Path):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "task-7"
    worktree = create_worktree(repo, task_id, worktree_root)
    assert worktree.exists()
    assert not (worktree_root / "_meta" / task_id / "state.json").exists()
    with pytest.raises(FileExistsError, match="worktree already exists"):
        await _pipeline(repo, worktree_root, task_id)._open_worktree()


@pytest.fixture
def reviewed(tmp_path, monkeypatch):
    """Reopen the same real checkpoint against a retained in-memory history."""
    p = _pipeline(_copy_target(tmp_path), tmp_path / "wt", "resume-review")
    from dataclasses import replace

    from orchestrator.checkpoint import (
        bind_files,
        fingerprint,
        order_record,
        resolve_roles,
    )
    from orchestrator.nats_client import history_hashes

    p._configure(replace(p.spec, apply=True))
    p.paths = PipelinePaths.for_task(p.worktree_root, p.task_id)
    p.paths.sidecar.mkdir(parents=True)
    p.paths.baseline.write_text("{}")
    worktree = create_worktree(p.repo, p.task_id, p.worktree_root)
    (p.paths.sidecar / "ticket.md").write_bytes(p.ticket_bytes)
    files = (FileEntry("utils.py", "new", "write"),)
    digest = changeset_hash(files)
    p.state = PipelineState(
        task_id=p.task_id, stage="review", changeset_hash=digest,
        gate="passed", review="passed", review_hash=digest,
        reason="test command passed", classification=_classification_dict(),
    )
    from orchestrator.acceptance import contract_for, contract_hash
    from orchestrator.recovery import initial

    p.state.recovery = initial()
    p.state.order = order_record(p, worktree)
    contract = p.state.acceptance = contract_for(p.ticket_bytes, 'implement')
    proof = dict(contractHash=contract_hash(contract), results={})
    reviewed_proof = proof | {'results': {c['id']: 'VERIFIED' for c in contract['criteria']}}
    resolve_roles(p)
    for path in (p.paths.triage, p.paths.architecture, p.paths.plan, p.paths.lock):
        path.write_text("{}")
    bind_files(p.state, p.paths, "ticket.md", "baseline.json", "triage.json",
               "architecture.md", "plan.md", "tester.lock.json")
    events = [
        {"type": "factory.task.created", "payload": {"orderHash": fingerprint(p.state.order)}},
        {"type": "factory.gate.passed", "eventId": "g", "payload": {"changesetHash": digest, "acceptance": proof}},
        {"type": "factory.review.passed", "eventId": "r", "payload": {"changesetHash": digest, "acceptance": reviewed_proof}},
    ]

    from orchestrator.review_pair import PROTOCOL, pair_context, review_part

    context = pair_context(p.task_id, "g", p.state.order["baseCommit"], digest,
                           dict(contractHash=proof["contractHash"], criteria=contract["criteria"]))
    parsed = dict(verdict="passed", reason="checked", changesetHash=digest,
                  results=reviewed_proof["results"])
    events[2]["payload"]["reviewPair"] = dict(
        context, reviews=[review_part(context, role, parsed) for role in ("code", "acceptance")])
    events[0]["payload"]["reviewProtocol"] = PROTOCOL
    for event in events:
        event["taskId"] = p.task_id
    p.state.evidence = history_hashes(events[:1])
    p.state.save(p.paths.state)

    async def publish(js, event):
        js.append(event)

    monkeypatch.setattr(
        "orchestrator.pipeline.connect_js", AsyncMock(return_value=(AsyncMock(), events))
    )
    for module in ("stages_review", "pipeline_setup"):
        monkeypatch.setattr(f"orchestrator.{module}.publish_event", publish)
    for module in ("pipeline_setup", "stages_review"):
        monkeypatch.setattr(
            f"orchestrator.{module}.replay_task_events", AsyncMock(return_value=events)
        )
    for module in ("pipeline", "stages_review", "pipeline_state"):
        monkeypatch.setattr(f"orchestrator.{module}.snapshot_changes", lambda _: files)
    apply = Mock(return_value=["utils.py"])
    monkeypatch.setattr("orchestrator.stages_review.apply_changes", apply)
    return p, events, apply


def _disable_apply(p, events):
    from orchestrator.checkpoint import fingerprint
    from orchestrator.nats_client import history_hashes

    p.state.order["options"]["apply"] = False
    events[0]["payload"]["orderHash"] = fingerprint(p.state.order)
    p.state.evidence = history_hashes(events[:1])
    p.state.save(p.paths.state)


@pytest.mark.parametrize("stage", ["review", "sealed", "done"])
async def test_resume_reuses_seal_once_and_never_reapplies(reviewed, stage):
    p, events, apply = reviewed
    result = await p.execute()
    assert result.exit_code == 0 and result.applied == ("utils.py",)
    assert result.reason == "test command passed"
    # A crash can leave a review checkpoint with a seal and an applied path.
    p.state.stage = stage
    p.state.save(p.paths.state)
    receipt = p.paths.receipt.read_bytes()
    # Re-delivery of the exact evidence does not create a new review round.
    events.extend([dict(events[1]), dict(events[2])])
    assert (await p.execute()).exit_code == 0
    assert (await p.execute()).exit_code == 0
    assert p.paths.receipt.read_bytes() == receipt
    assert sum(e["type"] == "factory.run.sealed" for e in events) == 1
    apply.assert_called_once()


@pytest.mark.parametrize("stage", ["review", "sealed", "done"])
@pytest.mark.parametrize("broken", ["seal", "gate", "review", "receipt", "hash", "no_receipt"])
async def test_resume_refuses_missing_or_inconsistent_seal(reviewed, stage, broken):
    p, events, apply = reviewed
    _disable_apply(p, events)
    assert (await p.execute()).exit_code == 0
    p.apply = True
    p.state.stage = stage
    p.state.save(p.paths.state)
    if broken == "seal":
        events[:] = [e for e in events if e["type"] != "factory.run.sealed"]
    elif broken in ("gate", "review"):
        # A newer event of the same type cannot replace the original ID.
        events[1 if broken == "gate" else 2]["eventId"] = "other"
    elif broken == "receipt":
        data = json.loads(p.paths.receipt.read_text())
        data["reviewEventId"] = "other"
        p.paths.receipt.write_text(json.dumps(data))
    elif broken == "no_receipt":
        p.paths.receipt.unlink()
    else:
        events[2]["payload"]["changesetHash"] = "other"
    original = p.paths.receipt.read_bytes() if p.paths.receipt.exists() else None
    result = await p.execute()
    assert result.exit_code == 1 and not result.merge_allowed
    assert "evidence" in result.reason
    assert (p.paths.receipt.read_bytes() if p.paths.receipt.exists() else None) == original
    assert sum(e["type"] == "factory.run.sealed" for e in events) == int(broken != "seal")
    apply.assert_not_called()


@pytest.mark.parametrize("stage", ["review", "sealed", "done"])
async def test_resume_keeps_recorded_apply_error_after_successful_seal(reviewed, stage):
    p, events, apply = reviewed
    apply.side_effect = ApplyError("target conflict: utils.py")
    first = await p.execute()
    p.state.stage = stage
    p.state.save(p.paths.state)
    second = await p.execute()
    for result in (first, second):
        assert result.exit_code == 1 and result.merge_allowed
        assert result.apply_error == "target conflict: utils.py" and not result.applied
    assert sum(e["type"] == "factory.run.sealed" for e in events) == 1
    apply.assert_called_once()


@pytest.mark.parametrize(
    "event_type",
    ["gate.rejected", "review.rejected", "gate.passed", "review.passed", "review.needs_human"],
)
async def test_resume_rejects_later_conflicting_verdicts(reviewed, event_type):
    p, events, apply = reviewed
    _disable_apply(p, events)
    if event_type == "review.needs_human":
        events[2]["type"] = f"factory.{event_type}"
        events[2]["payload"]["reviewPair"]["reviews"][0]["verdict"] = "needs_human"
        p.state.review = "needs_human"
        p.state.save(p.paths.state)
    await p.execute()
    assert p.state.stage == "done"
    # A new human request needs its own seal, even with an identical hash.
    digest = p.state.review_hash if event_type == "review.needs_human" else "other"
    events.append({
        "type": f"factory.{event_type}", "eventId": "later", "payload": {"changesetHash": digest}
    })
    result = await p.execute()
    assert result.exit_code == 1 and not result.merge_allowed and not result.pending
    assert "evidence" in result.reason
    apply.assert_not_called()


@pytest.mark.parametrize("published", [False, True])
async def test_interruption_during_seal_publication(reviewed, monkeypatch, published):
    p, events, apply = reviewed

    class Interrupted(BaseException):
        pass

    async def interrupt(js, event):
        assert event["type"] == "factory.run.sealed"
        if published:
            js.append(event)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr("orchestrator.stages_review.publish_event", interrupt)
        with pytest.raises(Interrupted):
            await p.execute()
    assert PipelineState.load(p.paths.state).stage == "review"
    original = p.paths.receipt.read_bytes()
    apply.assert_not_called()
    result = await p.execute()
    assert result.exit_code == (0 if published else 1)
    assert (await p.execute()).exit_code == result.exit_code
    assert sum(e["type"] == "factory.run.sealed" for e in events) == int(published)
    assert p.paths.receipt.read_bytes() == original
    assert apply.call_count == int(published)


# -- integration: resume --------------------------------------------------


async def test_resume_from_test_stage_skips_plan_for_unchanged_worktree(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "resume-task"
    first = Pipeline(ticket=SAMPLE_TICKET, repo=repo, worktree_root=worktree_root,
                     nats_url=nats_url, task_id=task_id, max_turns=5, timeout=30, **_fakes())
    first._build_gate = AsyncMock(side_effect=StopRun)
    with pytest.raises(StopRun):
        await first.execute()
    state_path = first.paths.state
    state = PipelineState.load(state_path)
    assert state.stage == "test" and state.strategy_catalog_version == 3
    assert state.classification["workIntent"] == "implement"

    second = await _run(
        nats_url, tmp_path, task_id, repo=repo, worktree_root=worktree_root
    )
    assert second.exit_code == 0
    assert second.gate == "passed"
    assert second.review == "passed"
    assert second.apply_error is None
    # The worktree is untouched and stays usable.
    assert (second.worktree / "utils.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert {item.path for item in snapshot_changes(second.worktree)} >= {
        "utils.py",
        "tests/test_utils.py",
    }

    events = await _events(nats_url, task_id)
    types = [event["type"] for event in events]
    assert types.count(SUBJECTS["factory.plan.published"]) == 1
    assert types.count(SUBJECTS["factory.task.created"]) == 1
    # Triage ran exactly once across both legs: the resume does not
    # re-classify a checkpoint that is already past the triage stage.
    triage_starts = [
        e
        for e in events
        if e["type"] == SUBJECTS["factory.agent.started"]
        and e.get("payload", {}).get("role") == "triage"
    ]
    assert len(triage_starts) == 1
    assert types.count(SUBJECTS["factory.triage.decided"]) == 1
    # A genuine interruption must not generate a spurious completion.
    assert types.count(SUBJECTS["factory.review.passed"]) == 1
    assert types.count(SUBJECTS["factory.task.completed"]) == 1
    resumed_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert PipelineState.from_dict(resumed_state).stage == "done"
    assert resumed_state["gate"] == "passed"
    assert resumed_state["review"] == "passed"


async def test_resume_refuses_worktree_changed_after_checkpoint(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "tampered-task"
    first = await _run(
        nats_url, tmp_path, task_id, repo=repo, worktree_root=worktree_root
    )
    assert first.exit_code == 0
    (first.worktree / "utils.py").write_text("def add(a, b):\n    return a - b\n")

    second = await _run(
        nats_url, tmp_path, task_id, repo=repo, worktree_root=worktree_root
    )
    # The checkpoint guard raises RuntimeError; execute's existing catch-all
    # reports it as a rejected run instead of resuming on unknown content.
    assert second.exit_code == 1
    assert second.gate == "rejected"
    assert "worktree changed since checkpoint" in second.reason

    events = await _events(nats_url, task_id)
    types = [event["type"] for event in events]
    assert types.count(SUBJECTS["factory.plan.published"]) == 1
    rejected = [event for event in events if event["type"] == SUBJECTS["factory.gate.rejected"]]
    assert not rejected  # A failed resume cannot rewrite the original verdict.


async def test_existing_worktree_without_state_rejects_run(
    nats_url: str, tmp_path: Path, monkeypatch
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "orphan-task"
    create_worktree(repo, task_id, worktree_root)

    def _no_second_worktree(*_args, **_kwargs):
        raise AssertionError("create_worktree must not run for an existing worktree")

    monkeypatch.setattr("orchestrator.pipeline_setup.create_worktree", _no_second_worktree)
    result = await _run(nats_url, tmp_path, task_id, repo=repo, worktree_root=worktree_root)
    assert result.exit_code == 1
    assert result.gate == "rejected"
    assert "worktree already exists" in result.reason
    events = await _events(nats_url, task_id)
    assert SUBJECTS["factory.task.created"] not in [event["type"] for event in events]


class StopRun(BaseException):
    """Simulate abrupt termination without the orchestrator's error handler."""


@pytest.mark.parametrize("change", ["ticket", "omitted", "identical", "budget", "apply", "plan"])
async def test_resume_binds_order_before_builder(tmp_path, nats_url, monkeypatch, change):
    from agents import builder
    from orchestrator import stages_build

    ticket = tmp_path / "order.md"
    ticket.write_bytes(SAMPLE_TICKET.read_bytes())
    options = dict(ticket=ticket, repo=_copy_target(tmp_path), task_id="bound-order",
                   worktree_root=tmp_path / "wt", nats_url=nats_url, **_fakes())
    first = Pipeline(**options, max_turns=80, timeout=41, review_mode="demo")
    monkeypatch.setattr(first, "_build_gate", AsyncMock(side_effect=StopRun))
    with pytest.raises(StopRun):
        await first.execute()
    checkpoint = first.paths.state.read_bytes()
    events = await _events(nats_url, first.task_id)
    if change == "ticket":
        ticket.write_text("Multiply instead")
    elif change == "plan":
        first.paths.plan.write_text("Different plan")
    elif change == "identical":
        options.update(max_turns=80, timeout=41, review_mode="demo")
    elif change == "budget":
        options.update(max_turns=12)
    elif change == "apply":
        options.update(apply=True)
    capture = AsyncMock(wraps=stages_build._run_process)
    monkeypatch.setattr(stages_build, "_run_process", capture)
    success = change in {"identical", "omitted"}
    result = await Pipeline(**options, cleanup=not success).execute()
    if success:
        assert result.exit_code == 0, result.reason
        command, timeout, env, role = capture.await_args_list[0].args
        args = builder.parse_args(command[2:])
        assert role == "builder" and args.max_turns == 80 and timeout == 41
        assert env["FACTORY_REVIEW_MODE"] == "demo"
        assert Path(args.ticket) != ticket
        assert Path(args.ticket).read_bytes() == ticket.read_bytes()
    else:
        capture.assert_not_awaited()
        assert result.exit_code == 1 and "new task ID" in result.reason
        assert ("max_turns" if change == "budget" else change) in result.reason
        assert first.paths.state.read_bytes() == checkpoint
        assert await _events(nats_url, first.task_id) == events


@pytest.mark.parametrize("strategy", ["research-only", "test-only"])
@pytest.mark.parametrize("change", ["missing", "content", "mode", "redirect", "intact"])
async def test_resume_rechecks_delivered_output(nats_url, tmp_path, strategy, change):
    from tests.test_triage import FAKE_RESEARCHER

    opts = dict(repo=_copy_target(tmp_path), strategy=strategy, researcher=str(FAKE_RESEARCHER))
    first = await _run(nats_url, tmp_path, "delivery", **opts)
    assert first.exit_code == 0, first.reason
    paths = PipelinePaths.for_task(tmp_path / "wt", "delivery")
    original = paths.state.read_bytes()
    events = await _events(nats_url, "delivery")
    path = paths.plan if strategy == "research-only" else first.worktree / "tests/test_utils.py"
    if change == "missing":
        path.unlink()
    elif change == "content":
        path.write_text("changed")
    elif change == "mode":
        path.chmod(0)
    elif change == "redirect":
        other = path.rename(tmp_path / "elsewhere")
        path.symlink_to(other)
    again = await _run(nats_url, tmp_path, "delivery", **opts)
    assert again.exit_code == int(change != "intact"), again.reason
    if change != "intact":
        assert path.name in again.reason and not again.output_artifacts
    else:
        assert again.output_artifacts == first.output_artifacts
    assert paths.state.read_bytes() == original
    assert await _events(nats_url, "delivery") == events


@pytest.mark.parametrize("stored", [True, False])
async def test_completion_recovery_preserves_event_and_never_reapplies(reviewed, monkeypatch, stored):
    p, events, apply = reviewed
    captured = []
    p.cleanup = True

    async def fail_once(js, event):
        if event["type"] == "factory.task.completed":
            captured.append(event)
            if stored:
                js.append(event)
            raise TimeoutError("no acknowledgement")
        js.append(event)

    with monkeypatch.context() as patch:
        patch.setattr("orchestrator.stages_review.publish_event", fail_once)
        result = await p.execute()
    assert result.exit_code == 1 and not result.cleaned_up and not result.merge_allowed
    state = PipelineState.load(p.paths.state)
    assert "delivery unconfirmed" in result.reason and "same task ID" in result.reason
    assert [state.completion] == captured and not state.delivered
    p.cleanup = False
    assert (await p.execute()).exit_code == 0
    assert PipelineState.load(p.paths.state).delivered
    assert (await p.execute()).exit_code == 0
    assert [e for e in events if e["type"] == "factory.task.completed"] == captured
    apply.assert_called_once()


@pytest.mark.parametrize("damage", ["origin", "middle", "conflict", "lost", "legacy", "options"])
async def test_resume_retains_checkpoint_on_incomplete_evidence(reviewed, damage):
    p, events, apply = reviewed
    assert (await p.execute()).exit_code == 0
    if damage == "origin":
        events.pop(0)
    elif damage == "middle":
        events.pop(1)
    elif damage == "conflict":
        events.append({**events[-1], "payload": {"reason": "another result"}})
    elif damage == "lost":
        events.pop()
    elif damage == "legacy":
        PipelineState(p.task_id).save(p.paths.state)
    else:
        raw = json.loads(p.paths.state.read_text())
        raw["order"]["options"]["max_turns"] = 1
        p.paths.state.write_text(json.dumps(raw))
    history = list(events)
    state = p.paths.state.read_bytes()
    p.cleanup = True
    result = await p.execute()
    assert result.exit_code == 1 and not result.cleaned_up and not result.merge_allowed
    assert "new task ID" in result.reason
    assert events == history and p.paths.state.read_bytes() == state
    apply.assert_called_once()


@pytest.mark.parametrize("receipt_missing", [True, False])
async def test_uncertain_apply_never_copies_again(reviewed, receipt_missing):
    p, events, apply = reviewed
    apply.side_effect = StopRun
    with pytest.raises(StopRun):
        await p.execute()
    assert PipelineState.load(p.paths.state).applying
    if receipt_missing:
        p.paths.receipt.unlink()
    before = p.paths.state.read_bytes()
    p.cleanup = True
    result = await p.execute()
    assert result.exit_code == 1
    assert ("receipt" if receipt_missing else "uncertain apply") in result.reason
    assert not result.cleaned_up and p.paths.state.read_bytes() == before
    assert events[-1]["type"] == "factory.run.sealed"
    apply.assert_called_once()


@pytest.mark.parametrize(
    "bad", ["legacy", "absent", "edited", "mechanical", "review", "old_attempt"]
)
async def test_resume_rejects_modified_acceptance(reviewed, bad):
    p, events, apply = reviewed
    if bad == "legacy":
        p.state.order["docsScope"] = "*"
    elif bad == "absent":
        p.state.acceptance.clear()
    elif bad == "edited":
        p.state.acceptance["criteria"][0]["statement"] = "unrelated"
    elif bad == "old_attempt":
        events.insert(2, {"type": "factory.repair.started", "payload": {}})
    else:
        events[1 if bad == "mechanical" else 2]["payload"]["acceptance"][
            "contractHash"
        ] = "0" * 64
    p.state.save(p.paths.state)
    result = await p.execute()
    assert not result.merge_allowed and result.exit_code != 0
    assert not p.paths.receipt.exists()
    apply.assert_not_called()


@pytest.mark.parametrize('damage', ['missing_pair', 'missing_part', 'old_round', 'base',
                                    'contract', 'criteria', 'results', 'legacy_order'])
async def test_resume_cannot_downgrade_split_review(reviewed, damage):
    p, events, apply = reviewed
    pair = events[2]['payload']['reviewPair']
    if damage == 'missing_pair':
        del events[2]['payload']['reviewPair']
    elif damage == 'missing_part':
        pair['reviews'].pop()
    elif damage == 'old_round':
        pair['roundId'] = 'another-round'
    elif damage == 'base':
        pair['baseCommit'] = '0' * 40
    elif damage == 'contract':
        pair['contractHash'] = '0' * 64
    elif damage == 'criteria':
        pair['criteria'][0]['required'] = False
    elif damage == 'results':
        pair['reviews'][1]['results'] = {}
    else:
        del p.state.order['reviewProtocol']
        p.state.save(p.paths.state)
    result = await p.execute()
    assert result.exit_code == 1 and not result.merge_allowed
    assert not p.paths.receipt.exists()
    apply.assert_not_called()
