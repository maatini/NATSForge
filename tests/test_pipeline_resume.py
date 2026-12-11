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
import shutil
from pathlib import Path

import pytest

from events.schema import SUBJECTS
from orchestrator.changeset import changeset_hash, snapshot_changes
from orchestrator.main import run_pipeline
from orchestrator.nats_client import connect_js, replay_task_events
from orchestrator.pipeline import (
    STAGES,
    Pipeline,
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
SAMPLE_TICKET = ROOT / "examples" / "sample_ticket.md"
SAMPLE_TARGET = ROOT / "examples" / "target"


def _copy_target(tmp_path: Path) -> Path:
    dest = tmp_path / "target"
    shutil.copytree(
        SAMPLE_TARGET,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (dest / "utils.py").write_text(
        '"""Sample target module. The sample ticket asks the builder to add add(a, b)."""\n'
    )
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
        max_repairs=2,
    )
    params.update(overrides)
    return params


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
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    captured = capsys.readouterr()
    assert "preflight warning" in captured.err
    assert "Go" in captured.err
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
        strategy_catalog_version=1,
        strategy_hint="docs",
        strategy_source="operator",
        triage_outcome="",
        triage_reason_code="",
        triage_reason="",
        output_artifacts=(),
    )
    data = state.to_dict()
    assert data["taskId"] == "task-1"
    assert data["applied"] == ["utils.py", "tests/test_utils.py"]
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


def test_v1_checkpoint_fails_closed_on_catalog_v2():
    # A pre-v2 checkpoint must not resume under catalog 2: the bump
    # ends those runs deliberately, and they have to be restarted.
    state = PipelineState(
        task_id="task-v1",
        stage="plan",
        strategy_id="implement",
        strategy_catalog_version=1,
    )
    with pytest.raises(StateError, match="catalog version 1"):
        ensure_strategy_matches(state, "auto")


def test_refactor_checkpoint_keeps_persisted_baseline_exit_code():
    # The baseline result is persisted before the builder starts, so a
    # resume after a crash never recomputes it on the mutated tree.
    state = PipelineState(
        task_id="task-refactor",
        stage="build_gate",
        strategy_id="refactor",
        strategy_catalog_version=2,
        baseline_exit_code=0,
    )
    data = state.to_dict()
    assert data["baselineExitCode"] == 0
    assert PipelineState.from_dict(json.loads(json.dumps(data))) == state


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


# -- integration: resume --------------------------------------------------


async def test_resume_from_test_stage_skips_plan_for_unchanged_worktree(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "resume-task"
    first = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
    )
    assert first.exit_code == 0
    state_path = worktree_root / "_meta" / task_id / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["stage"] == "done"
    # Rewind the checkpoint to the "test" milestone: plan and tester already
    # ran and the worktree still matches the recorded changeset hash.
    state["stage"] = "test"
    state_path.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n", encoding="utf-8")

    second = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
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
    # The tester milestone was skipped, the builder/gate/review ran again.
    assert types.count(SUBJECTS["factory.review.passed"]) == 2
    assert types.count(SUBJECTS["factory.task.completed"]) == 2
    resumed_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert resumed_state["stage"] == "done"
    assert resumed_state["gate"] == "passed"
    assert resumed_state["review"] == "passed"


async def test_resume_refuses_worktree_changed_after_checkpoint(
    nats_url: str, tmp_path: Path
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "tampered-task"
    first = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
    )
    assert first.exit_code == 0
    (first.worktree / "utils.py").write_text("def add(a, b):\n    return a - b\n")

    second = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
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
    assert "worktree changed since checkpoint" in rejected[-1]["payload"]["reason"]


async def test_existing_worktree_without_state_rejects_run(
    nats_url: str, tmp_path: Path, monkeypatch
):
    repo = _copy_target(tmp_path)
    worktree_root = tmp_path / "wt"
    task_id = "orphan-task"
    create_worktree(repo, task_id, worktree_root)

    def _no_second_worktree(*_args, **_kwargs):
        raise AssertionError("create_worktree must not run for an existing worktree")

    monkeypatch.setattr("orchestrator.pipeline.create_worktree", _no_second_worktree)
    result = await run_pipeline(
        ticket=SAMPLE_TICKET,
        repo=repo,
        nats_url=nats_url,
        worktree_root=worktree_root,
        max_turns=5,
        timeout=30,
        cleanup=False,
        task_id=task_id,
        **_fakes(),
    )
    assert result.exit_code == 1
    assert result.gate == "rejected"
    assert "worktree already exists" in result.reason
    events = await _events(nats_url, task_id)
    assert SUBJECTS["factory.task.created"] not in [event["type"] for event in events]
